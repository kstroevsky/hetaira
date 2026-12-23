from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .models import (
    AnalysisRun,
    Annotation,
    AttachmentRef,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DerivationEdge,
    Finding,
    MeasurementResult,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    SnapshotMessageFact,
    SnapshotMessageRevision,
    Span,
    Utterance,
)
from .read_epochs import read_corpus_epochs
from .schemas import (
    AnnotationRead,
    BootstrapResponse,
    CorpusRead,
    CorpusSnapshotRead,
    EvidenceStage,
    MessageAttachmentSummaryRead,
    MessageListItem,
    MicroscopeResponse,
    MicroscopeSection,
    RunRead,
    WorkspaceResponse,
)
from .slicing import CorpusSliceService
from .snapshot_facts import ensure_snapshot_facts, has_snapshot_facts_table
from .text import initials

SECTION_TITLES = {
    "dialogue_act": "Диалоговые акты",
    "proposition": "Пропозиции",
    "stance": "Позиция",
    "epistemic_state": "Эпистемика",
    "grounding": "Общее знание",
    "argumentation": "Аргументация",
    "linguistic_features": "Морфосинтаксис",
    "entity_mention": "Упоминания сущностей",
    "coreference_candidates": "Кандидаты кореференции",
    "linguistic_parser_output": "Локальный синтаксис и SRL",
}


def sender_display_name(message: Message, participant: Participant | None) -> str:
    if participant is not None:
        return participant.display_name
    source_name = (message.raw_metadata or {}).get("source_sender_name")
    if isinstance(source_name, str) and source_name.strip():
        return source_name
    return "Система" if message.message_type == "service" else "Неизвестный отправитель"


def _attachment_label(
    media_type: str | None,
    path: str | None,
    source_metadata: dict[str, Any] | None,
) -> tuple[str, bool]:
    meta = source_metadata if isinstance(source_metadata, dict) else {}
    raw_path = (path or "").strip()
    lower_path = raw_path.lower()
    lower_mt = (media_type or "").lower()
    included_flag = meta.get("included")
    included = True
    if (
        included_flag is False
        or "file not included" in lower_path
        or meta.get("status") == "missing"
    ):
        included = False

    if "sticker" in lower_path or "sticker" in lower_mt or meta.get("sticker_emoji"):
        kind_label = "Стикер"
    elif "voice" in lower_path or lower_mt.startswith("audio/"):
        kind_label = "Голосовое / аудио"
    elif "round_video" in lower_path or "video" in lower_path or lower_mt.startswith("video/"):
        kind_label = "Видео"
    elif (
        "photo" in lower_path
        or lower_mt.startswith("image/")
        or ("width" in meta and "height" in meta)
    ):
        kind_label = "Фото"
    elif lower_path.startswith("files/") or meta.get("title"):
        kind_label = str(meta.get("title") or "Файл")
    else:
        kind_label = "Вложение"

    label = kind_label if included else f"{kind_label} · файл не включён в экспорт"
    return label, included


def load_attachment_summaries(
    session: Session,
    message_ids: list[str],
) -> dict[str, list[MessageAttachmentSummaryRead]]:
    unique_ids = list(dict.fromkeys(mid for mid in message_ids if mid))
    if not unique_ids:
        return {}
    rows = session.execute(
        select(
            AttachmentRef.message_id,
            AttachmentRef.media_type,
            AttachmentRef.path,
            AttachmentRef.caption,
            AttachmentRef.source_metadata,
        ).where(AttachmentRef.message_id.in_(unique_ids))
    ).all()
    grouped: dict[str, list[MessageAttachmentSummaryRead]] = {}
    seen_per_msg: dict[str, set[tuple[str, bool]]] = {}
    for msg_id, media_type, path, caption, source_metadata in rows:
        label, included = _attachment_label(media_type, path, source_metadata)
        dedup = seen_per_msg.setdefault(msg_id, set())
        if (label, included) in dedup:
            continue
        dedup.add((label, included))
        grouped.setdefault(msg_id, []).append(
            MessageAttachmentSummaryRead(
                media_type=media_type,
                label=label,
                included=included,
                caption=caption,
            )
        )
    return grouped


class WorkspaceService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def messages(
        self,
        corpus_id: str,
        snapshot_id: str | None = None,
        *,
        limit: int = 200,
    ) -> list[MessageListItem]:
        snapshot = self._snapshot(corpus_id, snapshot_id)
        clamped_limit = min(max(limit, 1), 500)
        rows: list[Any]
        use_facts = ensure_snapshot_facts(
            self.session,
            corpus_id,
            snapshot,
            allow_backfill=False,
        )
        if use_facts:
            top_pairs = self.session.execute(
                select(SnapshotMessageFact.message_id, SnapshotMessageFact.revision_id)
                .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
                .where(
                    SnapshotMessageFact.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                )
                .order_by(
                    SnapshotMessageFact.sent_at.asc(),
                    SnapshotMessageFact.message_id.asc(),
                )
                .limit(clamped_limit)
            ).all()
            if not top_pairs:
                return []
            rev_by_msg = {mid: rid for mid, rid in top_pairs}
            order_pos = {mid: idx for idx, (mid, _rid) in enumerate(top_pairs)}
            fetched = self.session.execute(
                select(Message, MessageRevision, Participant)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.message_id == Message.id)
                .outerjoin(
                    Participant,
                    and_(
                        Participant.id == Message.sender_id,
                        Participant.corpus_id == corpus_id,
                    ),
                )
                .where(
                    Conversation.corpus_id == corpus_id,
                    Message.id.in_(list(rev_by_msg.keys())),
                    MessageRevision.id.in_(list(rev_by_msg.values())),
                )
            ).all()
            rows = [
                row for row in fetched if rev_by_msg.get(row[0].id) == row[1].id
            ]
            rows.sort(key=lambda row: order_pos[row[0].id])
        else:
            rows = list(
                self.session.execute(
                    select(Message, MessageRevision, Participant)
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                    .join(
                        MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id
                    )
                    .outerjoin(
                        Participant,
                        and_(
                            Participant.id == Message.sender_id,
                            Participant.corpus_id == corpus_id,
                        ),
                    )
                    .where(
                        SnapshotMessageRevision.snapshot_id == snapshot.id,
                        Conversation.corpus_id == corpus_id,
                        MessageRevision.message_id == Message.id,
                    )
                    .order_by(Message.sent_at.asc(), Message.id.asc())
                    .limit(clamped_limit)
                ).all()
            )
        # Group by conversation_id so SQLite uses `ix_messages_conv_reply_to_ext` instead of
        # falling back to a full-snapshot scan on `tuple_(conv_id, reply_to_ext).in_(...)`.
        ext_ids_by_conv: dict[str, list[str]] = {}
        seen_conv_ext: set[tuple[str, str]] = set()
        for message, _revision, _participant in rows:
            pair = (message.conversation_id, message.external_id)
            if pair in seen_conv_ext:
                continue
            seen_conv_ext.add(pair)
            ext_ids_by_conv.setdefault(message.conversation_id, []).append(message.external_id)
        reply_counts: Counter[tuple[str, str]] = Counter()
        for conv_id, ext_ids in ext_ids_by_conv.items():
            for start in range(0, len(ext_ids), 400):
                ext_chunk = ext_ids[start : start + 400]
                for reply_to, count in self.session.execute(
                    select(Message.reply_to_external_id, func.count())
                    .join(
                        SnapshotMessageRevision,
                        and_(
                            SnapshotMessageRevision.snapshot_id == snapshot.id,
                            SnapshotMessageRevision.message_id == Message.id,
                        ),
                    )
                    .where(
                        Message.conversation_id == conv_id,
                        Message.reply_to_external_id.in_(ext_chunk),
                    )
                    .group_by(Message.reply_to_external_id)
                ):
                    if reply_to is not None:
                        reply_counts[(conv_id, reply_to)] += int(count)
        attachment_map = load_attachment_summaries(
            self.session, [message.id for message, _revision, _participant in rows]
        )
        return [
            MessageListItem(
                id=message.id,
                external_id=message.external_id,
                sender_id=participant.id if participant is not None else None,
                sender_name=sender_display_name(message, participant),
                sender_initials=initials(sender_display_name(message, participant)),
                sent_at=message.sent_at,
                text=revision.text,
                reply_count=reply_counts[(message.conversation_id, message.external_id)],
                attachments=attachment_map.get(message.id, []),
            )
            for message, revision, participant in rows
        ]

    def microscope(
        self,
        message_id: str,
        *,
        corpus_id: str | None = None,
        snapshot_id: str | None = None,
        revision_id: str | None = None,
    ) -> MicroscopeResponse:
        if (corpus_id is None) != (snapshot_id is None):
            raise ValueError("corpus_id and snapshot_id must be provided together")
        if corpus_id is not None and snapshot_id is not None:
            corpus = self.session.get(Corpus, corpus_id)
            if corpus is None:
                raise LookupError("corpus not found")
            snapshot = self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot is None:
                raise LookupError("snapshot not found")
            if snapshot.corpus_id != corpus_id:
                raise ValueError("snapshot does not belong to corpus")
            membership = self.session.scalar(
                select(SnapshotMessageRevision).where(
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                    SnapshotMessageRevision.message_id == message_id,
                )
            )
            if membership is None:
                raise LookupError("message is not present in the requested snapshot")
            row = self.session.execute(
                select(Message, MessageRevision, Participant)
                .select_from(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.id == membership.revision_id)
                .outerjoin(
                    Participant,
                    and_(
                        Participant.id == Message.sender_id,
                        Participant.corpus_id == corpus_id,
                    ),
                )
                .where(
                    Message.id == message_id,
                    Conversation.corpus_id == corpus_id,
                    MessageRevision.message_id == Message.id,
                )
            ).one_or_none()
            if row is None:
                raise LookupError("message is not present in the requested corpus snapshot")
            message, revision, participant = row
            if revision_id is not None and revision.id != revision_id:
                from .source_reader import SourceRevisionMismatchError

                requested = self.session.get(MessageRevision, revision_id)
                if requested is not None and requested.message_id == message.id:
                    raise SourceRevisionMismatchError(
                        f"requested revision {revision_id} does not match snapshot "
                        f"{snapshot.id} revision {revision.id}; refusing to fall forward"
                    )
                raise ValueError("requested revision does not belong to message")
        else:
            membership = self.session.scalar(
                select(SnapshotMessageRevision)
                .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(
                    SnapshotMessageRevision.message_id == message_id,
                    CorpusSnapshot.corpus_id == Conversation.corpus_id,
                    MessageRevision.message_id == Message.id,
                )
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
            if membership is None:
                raise LookupError("message is not present in any snapshot")
            row = self.session.execute(
                select(Message, MessageRevision, Participant)
                .select_from(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.id == membership.revision_id)
                .outerjoin(
                    Participant,
                    and_(
                        Participant.id == Message.sender_id,
                        Participant.corpus_id == Conversation.corpus_id,
                    ),
                )
                .where(
                    Message.id == message_id,
                    MessageRevision.message_id == Message.id,
                )
            ).one_or_none()
            if row is None:
                raise LookupError("message not found")
            message, revision, participant = row
        span_ids = list(
            self.session.scalars(select(Span.id).where(Span.revision_id == revision.id))
        )
        utterance_ids = list(
            self.session.scalars(select(Utterance.id).where(Utterance.revision_id == revision.id))
        )
        proposition_ids = list(
            self.session.scalars(
                select(PropositionMention.id).where(
                    PropositionMention.utterance_id.in_(utterance_ids)
                )
            )
        )
        annotations = list(
            self.session.scalars(
                select(Annotation)
                .where(
                    Annotation.snapshot_id == membership.snapshot_id,
                    Annotation.superseded_by.is_(None),
                    Annotation.object_id.in_(
                        span_ids + utterance_ids + proposition_ids + [message.id]
                    ),
                )
                .order_by(Annotation.created_at)
            )
        )
        grouped: dict[str, list[AnnotationRead]] = {key: [] for key in SECTION_TITLES}
        for annotation in annotations:
            if annotation.kind in grouped:
                grouped[annotation.kind].append(AnnotationRead.model_validate(annotation))
        sections = [
            MicroscopeSection(key=key, title=title, annotations=grouped[key])
            for key, title in SECTION_TITLES.items()
        ]
        connected = self._connected_derivations(
            membership.snapshot_id, message.id, revision.id, span_ids
        )
        measurement_ids = sorted(connected.get("measurement", set()))
        measurement_rows: list[MeasurementResult] = []
        for start in range(0, len(measurement_ids), 400):
            chunk = measurement_ids[start : start + 400]
            measurement_rows.extend(
                self.session.scalars(
                    select(MeasurementResult).where(MeasurementResult.id.in_(chunk))
                ).all()
            )
        finding_ids = sorted(connected.get("finding", set()))
        findings: list[Finding] = []
        for start in range(0, len(finding_ids), 400):
            chunk = finding_ids[start : start + 400]
            findings.extend(
                self.session.scalars(select(Finding).where(Finding.id.in_(chunk))).all()
            )
        evidence_chain = [
            EvidenceStage(
                level="L0",
                title="Источник",
                items=[
                    {
                        "message_id": message.id,
                        "external_id": message.external_id,
                        "timestamp": message.sent_at.isoformat(),
                        "text_hash": revision.text_hash,
                    }
                ],
            ),
            EvidenceStage(
                level="L1",
                title="Наблюдение",
                items=[
                    {
                        "kind": annotation.kind,
                        "value": annotation.value,
                        "status": annotation.status,
                        "confidence": annotation.raw_confidence,
                    }
                    for annotation in annotations
                ],
            ),
        ]
        if measurement_rows:
            evidence_chain.append(
                EvidenceStage(
                    level="L2",
                    title="Измерение",
                    items=[
                        {
                            "definition_id": result.definition_id,
                            "estimate": result.result.get("estimate"),
                            "sample_size": result.result.get("sample_size"),
                        }
                        for result in measurement_rows[:3]
                    ],
                )
            )
        if findings:
            evidence_chain.append(
                EvidenceStage(
                    level="L3",
                    title="Интерпретация",
                    items=[
                        {
                            "claim": finding.claim,
                            "causal_status": finding.causal_status,
                            "warning": (finding.alternative_explanations or [None])[0],
                        }
                        for finding in findings[:2]
                    ],
                )
            )
        resolved_corpus_id = corpus_id
        if resolved_corpus_id is None:
            conv = self.session.get(Conversation, message.conversation_id)
            resolved_corpus_id = conv.corpus_id if conv is not None else ""
        supporting, counterexamples = self._comparison_cases(
            resolved_corpus_id, membership.snapshot_id, annotations
        )
        msg_attachments = load_attachment_summaries(self.session, [message.id]).get(message.id, [])
        return MicroscopeResponse(
            message=MessageListItem(
                id=message.id,
                external_id=message.external_id,
                sender_id=participant.id if participant is not None else None,
                sender_name=sender_display_name(message, participant),
                sender_initials=initials(sender_display_name(message, participant)),
                sent_at=message.sent_at,
                text=revision.text,
                attachments=msg_attachments,
            ),
            snapshot_id=membership.snapshot_id,
            revision_id=revision.id,
            text_hash=revision.text_hash,
            sections=sections,
            evidence_chain=evidence_chain,
            supporting_cases=supporting,
            counterexamples=counterexamples,
        )

    def bootstrap(self, corpus_id: str | None = None) -> BootstrapResponse:
        """Fast lightweight shell bootstrap without loading 200 messages or microscope."""
        corpora_dicts = CorpusSliceService(self.session).list_corpora_with_stats()
        corpora = [CorpusRead(**item) for item in corpora_dicts]
        if not corpora:
            return BootstrapResponse(status="empty_corpora", corpora=[])

        selected_corpus: CorpusRead | None = None
        if corpus_id:
            selected_corpus = next((c for c in corpora if c.id == corpus_id), None)
            if selected_corpus is None:
                return BootstrapResponse(status="corpus_not_found", corpora=corpora)
        else:
            selected_corpus = (
                next(
                    (
                        c
                        for c in corpora
                        if c.is_validated_language and c.source_type == "telegram_html"
                    ),
                    None,
                )
                or next(
                    (c for c in corpora if c.is_validated_language and c.language == "ru"),
                    None,
                )
                or next((c for c in corpora if c.language == "ru"), None)
                or corpora[0]
            )

        snap_rows = list(
            self.session.scalars(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == selected_corpus.id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        snapshots = [
            CorpusSnapshotRead(
                id=row.id,
                corpus_id=row.corpus_id,
                parent_snapshot_id=row.parent_snapshot_id,
                manifest_hash=row.manifest_hash,
                message_count=row.message_count,
                label=row.label,
                is_latest=(idx == 0),
                created_at=row.created_at,
            )
            for idx, row in enumerate(snap_rows)
        ]
        if not snap_rows:
            return BootstrapResponse(
                status="corpus_empty",
                corpora=corpora,
                corpus=selected_corpus,
                snapshots=[],
            )

        latest_snap = snap_rows[0]
        first_msg_ids: list[str] = []
        if has_snapshot_facts_table(self.session):
            first_msg_ids = list(
                self.session.scalars(
                    select(SnapshotMessageFact.message_id)
                    .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
                    .where(
                        SnapshotMessageFact.snapshot_id == latest_snap.id,
                        Conversation.corpus_id == selected_corpus.id,
                    )
                    .order_by(
                        SnapshotMessageFact.sent_at.asc(),
                        SnapshotMessageFact.message_id.asc(),
                    )
                    .limit(5)
                )
            )
        if not first_msg_ids:
            first_msg_ids = list(
                self.session.scalars(
                    select(Message.id)
                    .select_from(SnapshotMessageRevision)
                    .join(Message, Message.id == SnapshotMessageRevision.message_id)
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .join(
                        MessageRevision,
                        MessageRevision.id == SnapshotMessageRevision.revision_id,
                    )
                    .where(
                        SnapshotMessageRevision.snapshot_id == latest_snap.id,
                        Conversation.corpus_id == selected_corpus.id,
                        MessageRevision.message_id == Message.id,
                    )
                    .order_by(Message.sent_at.asc(), Message.id.asc())
                    .limit(5)
                )
            )
        if not first_msg_ids:
            return BootstrapResponse(
                status="corpus_empty",
                corpora=corpora,
                corpus=selected_corpus,
                snapshots=snapshots,
            )

        selected_message_id = first_msg_ids[min(4, len(first_msg_ids) - 1)]
        run = self.session.scalar(
            select(AnalysisRun)
            .where(AnalysisRun.snapshot_id.in_(self._snapshot_ids(selected_corpus.id)))
            .order_by(AnalysisRun.created_at.desc())
            .limit(1)
        )
        participant_count = int(
            self.session.scalar(
                select(func.count())
                .select_from(Participant)
                .where(Participant.corpus_id == selected_corpus.id)
            )
            or 0
        )
        epochs = read_corpus_epochs(self.session, selected_corpus.id)
        epoch_dict = (
            {
                "base_seq": epochs.base_seq,
                "discourse_seq": epochs.discourse_seq,
                "claims_seq": epochs.claims_seq,
                "facets_seq": epochs.facets_seq,
            }
            if epochs is not None
            else {}
        )
        return BootstrapResponse(
            status="ready",
            corpora=corpora,
            corpus=selected_corpus,
            snapshots=snapshots,
            selected_message_id=selected_message_id,
            run=RunRead.model_validate(run) if run else None,
            overview={
                "message_count": latest_snap.message_count,
                "loaded_message_count": 0,
                "participant_count": participant_count,
                "validated_language": selected_corpus.is_validated_language,
                "epistemic_levels": ["L0", "L1", "L2", "L3", "L4"],
                "snapshot_id": latest_snap.id,
                "snapshot_manifest_hash": latest_snap.manifest_hash,
            },
            read_epochs=epoch_dict,
        )

    def workspace(self, corpus_id: str | None = None) -> WorkspaceResponse:
        corpus = (
            self.session.get(Corpus, corpus_id)
            if corpus_id
            else self.session.scalar(
                select(Corpus).where(Corpus.language == "ru").order_by(Corpus.created_at)
            )
        )
        if corpus is None:
            raise LookupError("no corpus available")
        snapshot = self._snapshot(corpus.id, None)
        messages = self.messages(corpus.id, snapshot.id)
        if not messages:
            raise LookupError("corpus has no messages")
        selected = messages[min(4, len(messages) - 1)]
        selected.selected = True
        run = self.session.scalar(
            select(AnalysisRun)
            .where(AnalysisRun.snapshot_id.in_(self._snapshot_ids(corpus.id)))
            .order_by(AnalysisRun.created_at.desc())
        )
        participant_count = self.session.scalar(
            select(func.count()).select_from(Participant).where(Participant.corpus_id == corpus.id)
        )
        return WorkspaceResponse(
            corpus=CorpusRead.model_validate(corpus),
            messages=messages,
            selected_message_id=selected.id,
            microscope=self.microscope(
                selected.id,
                corpus_id=corpus.id,
                snapshot_id=snapshot.id,
            ),
            run=RunRead.model_validate(run) if run else None,
            overview={
                "message_count": snapshot.message_count,
                "loaded_message_count": len(messages),
                "participant_count": participant_count or 0,
                "validated_language": corpus.is_validated_language,
                "epistemic_levels": ["L0", "L1", "L2", "L3", "L4"],
                "snapshot_id": snapshot.id,
                "snapshot_manifest_hash": snapshot.manifest_hash,
            },
        )

    def _comparison_cases(
        self, corpus_id: str, snapshot_id: str, annotations: list[Annotation]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        key_labels = {
            annotation.value.get("label")
            for annotation in annotations
            if annotation.kind in {"dialogue_act", "epistemic_state"}
        }
        if not key_labels or not corpus_id:
            return [], []

        supporting: list[dict[str, Any]] = []
        counter: list[dict[str, Any]] = []
        batch_size = 500
        # Two-phase keyset scan (non-null raw_confidence DESC, id ASC; then NULL raw_confidence,
        # id ASC) eliminates quadratic OFFSET re-sorting while preserving identical ordering across
        # SQLite and PostgreSQL.
        for null_phase in (False, True):
            last_conf: float | None = None
            last_id: str | None = None
            while len(supporting) < 3 or len(counter) < 3:
                stmt = select(
                    Annotation.id,
                    Annotation.value,
                    Annotation.evidence,
                    Annotation.raw_confidence,
                    Annotation.alternatives,
                ).where(
                    Annotation.snapshot_id == snapshot_id,
                    Annotation.superseded_by.is_(None),
                    Annotation.kind.in_(["dialogue_act", "epistemic_state"]),
                )
                if not null_phase:
                    stmt = stmt.where(Annotation.raw_confidence.is_not(None))
                    if last_conf is not None and last_id is not None:
                        stmt = stmt.where(
                            or_(
                                Annotation.raw_confidence < last_conf,
                                and_(
                                    Annotation.raw_confidence == last_conf,
                                    Annotation.id > last_id,
                                ),
                            )
                        )
                    stmt = stmt.order_by(Annotation.raw_confidence.desc(), Annotation.id.asc())
                else:
                    stmt = stmt.where(Annotation.raw_confidence.is_(None))
                    if last_id is not None:
                        stmt = stmt.where(Annotation.id > last_id)
                    stmt = stmt.order_by(Annotation.id.asc())

                batch = self.session.execute(stmt.limit(batch_size)).all()
                if not batch:
                    break
                last_id = batch[-1][0]
                last_conf = batch[-1][3]

                candidates: list[tuple[str, Any, str, Any, bool, bool]] = []
                span_ids: list[str] = []
                need_support = len(supporting) < 3
                need_counter = len(counter) < 3
                for ann_id, value, evidence_list, raw_confidence, alternatives in batch:
                    evidence = evidence_list[0] if evidence_list else None
                    if not evidence:
                        continue
                    span_id = evidence.get("object_id")
                    if not span_id:
                        continue
                    label = value.get("label") if isinstance(value, dict) else None
                    is_support = need_support and label in key_labels
                    is_counter = need_counter and any(
                        isinstance(alt, dict) and alt.get("hard_negative")
                        for alt in (alternatives or ())
                    )
                    if not is_support and not is_counter:
                        continue
                    candidates.append(
                        (ann_id, label, str(span_id), raw_confidence, is_support, is_counter)
                    )
                    span_ids.append(str(span_id))

                if not candidates:
                    if len(batch) < batch_size:
                        break
                    continue

                unique_span_ids = list(dict.fromkeys(span_ids))
                valid_spans: dict[str, str] = {}
                for idx in range(0, len(unique_span_ids), 500):
                    chunk = unique_span_ids[idx : idx + 500]
                    span_rows = self.session.execute(
                        select(Span.id, Span.exact_text)
                        .join(MessageRevision, MessageRevision.id == Span.revision_id)
                        .join(Message, Message.id == MessageRevision.message_id)
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .join(
                            SnapshotMessageRevision,
                            and_(
                                SnapshotMessageRevision.snapshot_id == snapshot_id,
                                SnapshotMessageRevision.message_id == Message.id,
                                SnapshotMessageRevision.revision_id == MessageRevision.id,
                            ),
                        )
                        .where(
                            Span.id.in_(chunk),
                            Conversation.corpus_id == corpus_id,
                            MessageRevision.message_id == Message.id,
                        )
                    ).all()
                    for sid, exact_text in span_rows:
                        valid_spans[sid] = exact_text

                for ann_id, label, span_id, raw_confidence, is_support, is_counter in candidates:
                    span_text = valid_spans.get(span_id)
                    if span_text is None:
                        continue
                    item = {
                        "annotation_id": ann_id,
                        "label": label,
                        "text": span_text,
                        "confidence": raw_confidence,
                    }
                    if is_support and len(supporting) < 3:
                        supporting.append(item)
                    if is_counter and len(counter) < 3:
                        counter.append(item)
                    if len(supporting) >= 3 and len(counter) >= 3:
                        return supporting, counter

                if len(batch) < batch_size:
                    break

        return supporting, counter

    def _snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus_id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None or snapshot.corpus_id != corpus_id:
            raise LookupError("snapshot not found for corpus")
        return snapshot

    def _connected_derivations(
        self, snapshot_id: str, message_id: str, revision_id: str, span_ids: list[str]
    ) -> dict[str, set[str]]:
        run_ids = select(AnalysisRun.id).where(AnalysisRun.snapshot_id == snapshot_id)
        connected: dict[str, set[str]] = {
            "message": {message_id},
            "revision": {revision_id},
            "span": set(span_ids),
        }
        frontier = {(kind, item_id) for kind, ids in connected.items() for item_id in ids}
        while frontier:
            by_type: dict[str, list[str]] = {}
            for source_type, source_id in frontier:
                by_type.setdefault(source_type, []).append(source_id)
            next_frontier: set[tuple[str, str]] = set()
            for source_type, source_ids in by_type.items():
                for idx in range(0, len(source_ids), 500):
                    chunk = source_ids[idx : idx + 500]
                    edges = self.session.execute(
                        select(DerivationEdge.target_type, DerivationEdge.target_id).where(
                            DerivationEdge.run_id.in_(run_ids),
                            DerivationEdge.source_type == source_type,
                            DerivationEdge.source_id.in_(chunk),
                        )
                    ).all()
                    for target_type, target_id in edges:
                        known = connected.setdefault(target_type, set())
                        if target_id not in known:
                            known.add(target_id)
                            next_frontier.add((target_type, target_id))
            frontier = next_frontier
        return connected

    def _conversation_ids(self, corpus_id: str):
        from .models import Conversation

        return select(Conversation.id).where(Conversation.corpus_id == corpus_id)

    def _snapshot_ids(self, corpus_id: str):
        return select(CorpusSnapshot.id).where(CorpusSnapshot.corpus_id == corpus_id)

    def _corpus_for_message(self, message: Message) -> str:
        from .models import Conversation

        corpus_id = self.session.scalar(
            select(Conversation.corpus_id).where(Conversation.id == message.conversation_id)
        )
        if corpus_id is None:
            raise LookupError("message conversation is missing")
        return corpus_id
