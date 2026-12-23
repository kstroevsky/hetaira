from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .archive_search import _utf16_offset_map
from .models import (
    AnalysisRun,
    Annotation,
    AnnotationReview,
    Conversation,
    Corpus,
    CorpusSnapshot,
    ImportRun,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageRevision,
    SourceArtifact,
)
from .schemas import (
    MessageAttachmentSummaryRead,
    RevisionLookupResponse,
    ScopedSourceLinkReviewRead,
    ScopedSourceProposedLinkRead,
    ScopedSourceProvenanceRead,
    ScopedSourceResponse,
    ScopedSourceSpanRead,
    ScopedSourceTurnRead,
)
from .text import initials
from .workspace import load_attachment_summaries, sender_display_name

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
SPAN_HASH_ALGORITHM = "sha256-utf8-stored-revision-v1"


class SourceRevisionMismatchError(ValueError):
    """Requested revision does not match the revision pinned in the requested snapshot."""


def _sender_identity_status(message: Message, participant: Participant | None) -> str:
    if participant is not None:
        return "resolved"
    if message.message_type == "service":
        return "service"
    return "unresolved"


def _normalization_description(platform: str) -> str:
    if platform == "telegram_html":
        return "NFC + LF + trimmed non-empty HTML text lines"
    return "NFC + LF line endings"


def _turn_read(
    message: Message,
    revision: MessageRevision,
    participant: Participant | None,
    attachments: list[MessageAttachmentSummaryRead] | None = None,
) -> ScopedSourceTurnRead:
    name = sender_display_name(message, participant)
    return ScopedSourceTurnRead(
        message_id=message.id,
        external_id=message.external_id,
        revision_id=revision.id,
        revision_number=revision.revision_number,
        revision_kind=revision.revision_kind,
        conversation_id=message.conversation_id,
        sender_id=participant.id if participant is not None else None,
        sender_name=name,
        sender_initials=initials(name),
        sender_identity_status=_sender_identity_status(message, participant),
        sent_at=message.sent_at,
        text=revision.text,
        text_hash=revision.text_hash,
        reply_to_external_id=message.reply_to_external_id,
        attachments=list(attachments or []),
    )


class SourceReaderService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def lookup_revisions(
        self, corpus_id: str, snapshot_id: str, revision_ids: list[str]
    ) -> RevisionLookupResponse:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None or snapshot.corpus_id != corpus_id:
            raise LookupError("snapshot not found in corpus")
        rows = self.session.execute(
            self._scoped_turn_query(corpus_id, snapshot.id)
            .where(SnapshotMessageRevision.revision_id.in_(sorted(set(revision_ids))))
            .order_by(Message.sent_at, Message.id)
        ).all()
        return RevisionLookupResponse(
            snapshot_id=snapshot.id,
            items=[_turn_read(message, revision, person) for message, revision, person, _ in rows],
        )

    def read_scoped_source(
        self,
        corpus_id: str,
        snapshot_id: str,
        message_id: str,
        *,
        revision_id: str | None = None,
        conversation_id: str | None = None,
        start_codepoint: int | None = None,
        end_codepoint: int | None = None,
        span_hash: str | None = None,
        context_before: int = 3,
        context_after: int = 3,
    ) -> ScopedSourceResponse:
        if not 0 <= context_before <= 20:
            raise ValueError("context_before must be between 0 and 20")
        if not 0 <= context_after <= 20:
            raise ValueError("context_after must be between 0 and 20")
        if (start_codepoint is None) != (end_codepoint is None):
            raise ValueError("both start_codepoint and end_codepoint must be provided together")
        if span_hash is not None and start_codepoint is None:
            raise ValueError("span_hash requires start_codepoint and end_codepoint")
        if span_hash is not None and not _SHA256_HEX_RE.fullmatch(span_hash):
            raise ValueError("span_hash must be a lowercase 64-character SHA-256 hex digest")

        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("snapshot does not belong to corpus")

        anchor_row = self.session.execute(
            self._scoped_turn_query(corpus_id, snapshot.id).where(Message.id == message_id)
        ).one_or_none()
        if anchor_row is None:
            raise LookupError("message is not present in the requested corpus snapshot")
        message, revision, participant, conversation = anchor_row

        if conversation_id is not None and message.conversation_id != conversation_id:
            raise ValueError("message does not belong to the requested conversation")

        if revision_id is not None and revision.id != revision_id:
            requested_rev = self.session.get(MessageRevision, revision_id)
            if requested_rev is not None and requested_rev.message_id == message.id:
                raise SourceRevisionMismatchError(
                    f"requested revision {revision_id} does not match snapshot "
                    f"{snapshot.id} revision {revision.id}; refusing to fall forward"
                )
            raise ValueError("requested revision does not belong to the requested message")

        selected_span: ScopedSourceSpanRead | None = None
        if start_codepoint is not None and end_codepoint is not None:
            text_len = len(revision.text)
            if not (0 <= start_codepoint < end_codepoint <= text_len):
                raise ValueError(
                    f"span [{start_codepoint}, {end_codepoint}) is out of bounds for "
                    f"revision length {text_len}"
                )
            exact_text = revision.text[start_codepoint:end_codepoint]
            computed_hash = hashlib.sha256(exact_text.encode("utf-8")).hexdigest()
            if span_hash is not None and span_hash != computed_hash:
                raise ValueError("span_hash does not match exact stored revision slice")
            utf16_offsets = _utf16_offset_map(revision.text)
            selected_span = ScopedSourceSpanRead(
                start_codepoint=start_codepoint,
                end_codepoint=end_codepoint,
                start_utf16=utf16_offsets[start_codepoint],
                end_utf16=utf16_offsets[end_codepoint],
                exact_text=exact_text,
                exact_text_hash=computed_hash,
                hash_algorithm=SPAN_HASH_ALGORITHM,
                # Only true when caller actually supplied a matching SHA-256 span_hash.
                verified=span_hash is not None,
            )

        before_raw: list[tuple[Message, MessageRevision, Participant | None]] = []
        if context_before > 0:
            before_rows = self.session.execute(
                self._scoped_turn_query(corpus_id, snapshot.id)
                .where(
                    Message.conversation_id == message.conversation_id,
                    or_(
                        Message.sent_at < message.sent_at,
                        and_(Message.sent_at == message.sent_at, Message.id < message.id),
                    ),
                )
                .order_by(Message.sent_at.desc(), Message.id.desc())
                .limit(context_before)
            ).all()
            before_raw = [(m, r, p) for m, r, p, _c in reversed(before_rows)]

        after_raw: list[tuple[Message, MessageRevision, Participant | None]] = []
        if context_after > 0:
            after_rows = self.session.execute(
                self._scoped_turn_query(corpus_id, snapshot.id)
                .where(
                    Message.conversation_id == message.conversation_id,
                    or_(
                        Message.sent_at > message.sent_at,
                        and_(Message.sent_at == message.sent_at, Message.id > message.id),
                    ),
                )
                .order_by(Message.sent_at.asc(), Message.id.asc())
                .limit(context_after)
            ).all()
            after_raw = [(m, r, p) for m, r, p, _c in after_rows]

        reply_raw: tuple[Message, MessageRevision, Participant | None] | None = None
        if message.reply_to_external_id is None:
            reply_target_status = "not_applicable"
        else:
            reply_row = self.session.execute(
                self._scoped_turn_query(corpus_id, snapshot.id).where(
                    Message.conversation_id == message.conversation_id,
                    Message.external_id == message.reply_to_external_id,
                )
            ).one_or_none()
            if reply_row is not None:
                reply_target_status = "resolved_in_snapshot"
                reply_raw = (reply_row[0], reply_row[1], reply_row[2])
            else:
                reply_target_status = "missing_in_snapshot"

        turn_msg_ids = (
            [message.id]
            + [m.id for m, _r, _p in before_raw]
            + [m.id for m, _r, _p in after_raw]
            + ([reply_raw[0].id] if reply_raw is not None else [])
        )
        attachments_by_msg = load_attachment_summaries(self.session, turn_msg_ids)
        neighbors_before = [
            _turn_read(m, r, p, attachments_by_msg.get(m.id)) for m, r, p in before_raw
        ]
        neighbors_after = [
            _turn_read(m, r, p, attachments_by_msg.get(m.id)) for m, r, p in after_raw
        ]
        reply_target: ScopedSourceTurnRead | None = (
            _turn_read(
                reply_raw[0],
                reply_raw[1],
                reply_raw[2],
                attachments_by_msg.get(reply_raw[0].id),
            )
            if reply_raw is not None
            else None
        )

        latest_snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        newer_revision = self.session.scalar(
            select(MessageRevision.id)
            .where(
                MessageRevision.message_id == message.id,
                MessageRevision.revision_number > revision.revision_number,
            )
            .limit(1)
        )
        artifact = self._conversation_source_artifact(snapshot, message.conversation_id)
        provenance = ScopedSourceProvenanceRead(
            fidelity_level="stored_normalized_revision",
            normalization_applied=_normalization_description(conversation.platform),
            raw_export_verified=False,
            edited_at=revision.edited_at,
            source_artifact_id=artifact.id if artifact else None,
            source_artifact_name=artifact.original_name if artifact else None,
            source_artifact_sha256=artifact.sha256 if artifact else None,
            source_artifact_media_type=artifact.media_type if artifact else None,
        )

        proposed_links = self._proposed_links(
            corpus_id, snapshot.id, message.conversation_id, message.id, revision.id
        )

        return ScopedSourceResponse(
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            snapshot_manifest_hash=snapshot.manifest_hash,
            is_latest_snapshot=(
                latest_snapshot is not None and latest_snapshot.id == snapshot.id
            ),
            latest_snapshot_id=latest_snapshot.id if latest_snapshot else snapshot.id,
            newer_revision_exists=newer_revision is not None,
            conversation_id=conversation.id,
            conversation_title=conversation.title,
            conversation_platform=conversation.platform,
            anchor=_turn_read(message, revision, participant, attachments_by_msg.get(message.id)),
            selected_span=selected_span,
            reply_target_status=reply_target_status,
            reply_target_external_id=message.reply_to_external_id,
            reply_target=reply_target,
            neighbors_before=neighbors_before,
            neighbors_after=neighbors_after,
            provenance=provenance,
            proposed_links=proposed_links,
        )

    def _conversation_source_artifact(
        self,
        snapshot: CorpusSnapshot,
        conversation_id: str,
    ) -> SourceArtifact | None:
        """Walk snapshot ancestry to find the SourceArtifact for this conversation's import."""
        visited: set[str] = set()
        current: CorpusSnapshot | None = snapshot
        while current is not None and current.id not in visited:
            visited.add(current.id)
            import_run = self.session.scalar(
                select(ImportRun)
                .where(
                    ImportRun.snapshot_id == current.id,
                    ImportRun.conversation_id == conversation_id,
                    ImportRun.status == "completed",
                )
                .order_by(ImportRun.created_at.desc(), ImportRun.id.desc())
                .limit(1)
            )
            if import_run is not None:
                artifact = self.session.scalar(
                    select(SourceArtifact)
                    .where(
                        SourceArtifact.snapshot_id == current.id,
                        SourceArtifact.sha256 == import_run.source_hash,
                    )
                    .order_by(SourceArtifact.created_at.asc(), SourceArtifact.id.asc())
                    .limit(1)
                )
                if artifact is not None:
                    return artifact
                fallback = self.session.scalar(
                    select(SourceArtifact)
                    .where(SourceArtifact.snapshot_id == current.id)
                    .order_by(SourceArtifact.created_at.asc(), SourceArtifact.id.asc())
                    .limit(1)
                )
                if fallback is not None:
                    return fallback
            current = (
                self.session.get(CorpusSnapshot, current.parent_snapshot_id)
                if current.parent_snapshot_id
                else None
            )
        return None

    def _scoped_turn_query(self, corpus_id: str, snapshot_id: str):
        return (
            select(Message, MessageRevision, Participant, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == corpus_id,
                ),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        )

    def _proposed_links(
        self,
        corpus_id: str,
        snapshot_id: str,
        conversation_id: str,
        message_id: str,
        revision_id: str,
    ) -> list[ScopedSourceProposedLinkRead]:
        rows = self.session.execute(
            select(ResponseRelation, Message, MessageRevision, Participant)
            .join(AnalysisRun, AnalysisRun.id == ResponseRelation.run_id)
            .join(Message, Message.id == ResponseRelation.target_message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    SnapshotMessageRevision.message_id == Message.id,
                ),
            )
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == corpus_id,
                ),
            )
            .where(
                ResponseRelation.snapshot_id == snapshot_id,
                ResponseRelation.source_message_id == message_id,
                ResponseRelation.source_revision_id == revision_id,
                ResponseRelation.target_revision_id == MessageRevision.id,
                ResponseRelation.explicit.is_(False),
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.status == "completed",
                Conversation.corpus_id == corpus_id,
                Message.conversation_id == conversation_id,
                MessageRevision.message_id == Message.id,
            )
            .order_by(ResponseRelation.rank.asc(), ResponseRelation.id.asc())
        ).all()

        # Validate every referenced Annotation strictly within the same snapshot, run, message,
        # response-link kind, and target identity, and detect candidate-set annotations even when
        # result_limit=1 persisted only one ResponseRelation row.
        source_rev = self.session.get(MessageRevision, revision_id)
        source_text_hash = source_rev.text_hash if source_rev is not None else None
        allowed_link_kinds = {"responds_to_candidates", "response_candidate"}
        allowed_object_types = {"message", "message_pair", "message_pair_ranking"}

        def _evidence_contradicts_target(
            ev: Any,
            expected_message_id: str,
            expected_revision_id: str,
            expected_text_hash: str | None,
        ) -> bool:
            if not isinstance(ev, dict):
                return True
            if str(ev.get("object_type")) != "message":
                return True
            if str(ev.get("object_id")) != expected_message_id:
                return True
            if str(ev.get("revision_id")) != expected_revision_id:
                return True
            return bool(
                expected_text_hash is not None
                and str(ev.get("exact_text_hash")) != expected_text_hash
            )

        validated_annotations: dict[str, Annotation] = {}
        annotation_is_candidate_set: dict[str, bool] = {}
        annotation_usage: Counter[str] = Counter()
        candidate_ann_ids = list(
            dict.fromkeys(
                relation.annotation_id
                for relation, _target_msg, _target_rev, _target_participant in rows
                if relation.annotation_id
            )
        )
        annotations_by_id: dict[str, Annotation] = {}
        if candidate_ann_ids:
            for idx in range(0, len(candidate_ann_ids), 500):
                chunk = candidate_ann_ids[idx : idx + 500]
                for ann in self.session.scalars(
                    select(Annotation).where(Annotation.id.in_(chunk))
                ).all():
                    annotations_by_id[ann.id] = ann

        for relation, _target_msg, target_rev, _target_participant in rows:
            if not relation.annotation_id:
                continue
            annotation = annotations_by_id.get(relation.annotation_id)
            if (
                annotation is None
                or annotation.snapshot_id != snapshot_id
                or annotation.run_id != relation.run_id
                or annotation.object_id != message_id
                or annotation.object_type not in allowed_object_types
                or annotation.superseded_by is not None
                or annotation.kind not in allowed_link_kinds
            ):
                continue
            ann_prov = annotation.provenance if isinstance(annotation.provenance, dict) else {}
            if (
                ann_prov.get("corpus_snapshot_id") is not None
                and str(ann_prov["corpus_snapshot_id"]) != snapshot_id
            ):
                continue
            ann_val = annotation.value if isinstance(annotation.value, dict) else {}
            if (
                ann_val.get("source_message_id") is not None
                and str(ann_val["source_message_id"]) != message_id
            ):
                continue
            if (
                ann_val.get("source_revision_id") is not None
                and str(ann_val["source_revision_id"]) != revision_id
            ):
                continue
            if (
                ann_val.get("relation_type") is not None
                and str(ann_val["relation_type"]) != relation.relation_type
            ):
                continue
            if (
                ann_val.get("method") is not None
                and str(ann_val["method"]) != relation.scoring_method
            ):
                continue
            if "target_evidence" in ann_val and _evidence_contradicts_target(
                ann_val["target_evidence"],
                relation.target_message_id,
                relation.target_revision_id,
                target_rev.text_hash,
            ):
                continue

            evidence_contradiction = False
            for ev in annotation.evidence or []:
                if not isinstance(ev, dict):
                    continue
                ev_type = ev.get("object_type")
                ev_id = str(ev["object_id"]) if ev.get("object_id") is not None else None
                ev_rev = str(ev["revision_id"]) if ev.get("revision_id") is not None else None
                ev_hash = (
                    str(ev["exact_text_hash"]) if ev.get("exact_text_hash") is not None else None
                )
                if (
                    ev_type == "message"
                    and ev_id == message_id
                    and (
                        (ev_rev and ev_rev != revision_id)
                        or (
                            source_text_hash is not None
                            and ev_hash
                            and ev_hash != source_text_hash
                        )
                    )
                ):
                    evidence_contradiction = True
                    break
                if (
                    ev_type == "message"
                    and ev_id == relation.target_message_id
                    and (
                        (ev_rev and ev_rev != relation.target_revision_id)
                        or (ev_hash and ev_hash != target_rev.text_hash)
                    )
                ):
                    evidence_contradiction = True
                    break
            if evidence_contradiction:
                continue

            val_tid = (
                str(ann_val["target_message_id"])
                if ann_val.get("target_message_id") is not None
                else None
            )
            val_rev = (
                str(ann_val["target_revision_id"])
                if ann_val.get("target_revision_id") is not None
                else None
            )
            if val_tid is not None:
                if val_tid != relation.target_message_id:
                    continue
                if val_rev is not None and val_rev != relation.target_revision_id:
                    continue
            elif val_rev is not None and val_rev != relation.target_revision_id:
                continue

            matched_target = val_tid == relation.target_message_id
            alt_contradiction = False
            alt_targets: set[str] = set()
            for alt in annotation.alternatives or []:
                if isinstance(alt, dict):
                    alt_val = alt.get("value")
                    if isinstance(alt_val, dict) and alt_val.get("target_message_id") is not None:
                        tid = str(alt_val["target_message_id"])
                        alt_targets.add(tid)
                        if tid == relation.target_message_id:
                            alt_rev = (
                                str(alt_val["target_revision_id"])
                                if alt_val.get("target_revision_id") is not None
                                else None
                            )
                            if alt_rev is not None and alt_rev != relation.target_revision_id:
                                alt_contradiction = True
                                break
                            if (
                                "target_evidence" in alt_val
                                and _evidence_contradicts_target(
                                    alt_val["target_evidence"],
                                    relation.target_message_id,
                                    relation.target_revision_id,
                                    target_rev.text_hash,
                                )
                            ):
                                alt_contradiction = True
                                break
                            matched_target = True
            if alt_contradiction or not matched_target:
                continue

            universe_raw = ann_val.get("candidate_universe_size")
            universe_size = (
                universe_raw
                if isinstance(universe_raw, int) and not isinstance(universe_raw, bool)
                else 0
            )
            annotation_is_candidate_set[annotation.id] = bool(
                len(alt_targets) > 1
                or len(annotation.alternatives or []) > 1
                or universe_size > 1
            )
            validated_annotations[relation.id] = annotation
            annotation_usage[annotation.id] += 1

        # Also count any other ResponseRelations in this snapshot sharing the same annotation_id.
        shared_counts: dict[str, int] = {}
        used_ann_ids = list(annotation_usage.keys())
        if used_ann_ids:
            for idx in range(0, len(used_ann_ids), 500):
                chunk = used_ann_ids[idx : idx + 500]
                count_rows = self.session.execute(
                    select(ResponseRelation.annotation_id, func.count())
                    .where(
                        ResponseRelation.snapshot_id == snapshot_id,
                        ResponseRelation.annotation_id.in_(chunk),
                    )
                    .group_by(ResponseRelation.annotation_id)
                ).all()
                for ann_id, cnt in count_rows:
                    if ann_id is not None:
                        shared_counts[ann_id] = int(cnt)

        reviews_by_ann_id: dict[str, list[AnnotationReview]] = {}
        if used_ann_ids:
            for idx in range(0, len(used_ann_ids), 500):
                chunk = used_ann_ids[idx : idx + 500]
                all_reviews = self.session.scalars(
                    select(AnnotationReview)
                    .where(AnnotationReview.annotation_id.in_(chunk))
                    .order_by(AnnotationReview.reviewed_at.asc(), AnnotationReview.id.asc())
                ).all()
                for rev_row in all_reviews:
                    reviews_by_ann_id.setdefault(rev_row.annotation_id, []).append(rev_row)

        links: list[ScopedSourceProposedLinkRead] = []
        for relation, target_msg, target_rev, target_participant in rows:
            annotation = validated_annotations.get(relation.id)
            reviews: list[ScopedSourceLinkReviewRead] = []
            if annotation is not None:
                review_rows = reviews_by_ann_id.get(annotation.id, [])
                reviews = [
                    ScopedSourceLinkReviewRead(
                        id=rev.id,
                        decision=rev.decision,
                        reviewer=rev.reviewer,
                        reviewed_at=rev.reviewed_at,
                    )
                    for rev in review_rows
                ]
                is_shared = (
                    shared_counts.get(annotation.id, 1) > 1
                    or annotation_is_candidate_set.get(annotation.id, False)
                )
                review_scope = "shared_candidate_set" if is_shared else "single_link"
                reviewable = not is_shared
            else:
                review_scope = "none"
                reviewable = False

            effective_status = (
                reviews[-1].decision
                if reviews
                else (annotation.status if annotation is not None else relation.status)
            )
            links.append(
                ScopedSourceProposedLinkRead(
                    relation_id=relation.id,
                    annotation_id=annotation.id if annotation is not None else None,
                    relation_type=relation.relation_type,
                    scoring_method=relation.scoring_method,
                    confidence=relation.confidence,
                    status=effective_status,
                    review_scope=review_scope,
                    reviewable=reviewable,
                    target=_turn_read(target_msg, target_rev, target_participant),
                    reviews=reviews,
                )
            )
        return links


def read_scoped_source_payload(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    **kwargs: Any,
) -> ScopedSourceResponse:
    return SourceReaderService(session).read_scoped_source(
        corpus_id, snapshot_id, message_id, **kwargs
    )
