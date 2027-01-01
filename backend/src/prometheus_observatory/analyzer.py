from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, insert, select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .codebooks import release_identity
from .config import get_settings
from .measurements import MeasurementContext, foundational_registry
from .models import (
    AnalysisRun,
    AnalysisTask,
    Annotation,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    EpistemicObservation,
    Finding,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    SnapshotMessageRevision,
    Span,
    StanceObservation,
    Utterance,
    new_id,
)
from .ontology import CausalStatus, EpistemicLevel, RunStatus
from .selectors import resolve_corpus_snapshot
from .snapshot_scan import SnapshotCursor, after_snapshot_cursor
from .text import sentence_spans, text_hash

STREAM_BATCH = 250
INSERT_BATCH = 1000

PATTERNS: dict[str, re.Pattern[str]] = {
    "QUESTION": re.compile(r"\?|\b(почему|зачем|когда|где|кто|что именно|как)\b", re.I),
    "PROPOSE": re.compile(r"\b(давайте|давай|предлагаю|можем|нужно|стоит)\b", re.I),
    "AGREE": re.compile(
        r"(?<!не )\b(согласен|согласна|согласны)\b|\b(верно|точно|поддерживаю)\b",
        re.I,
    ),
    "DISAGREE": re.compile(r"\b(не согласен|не согласна|возражаю|неверно|нет,|но это не)\b", re.I),
    "COMMIT": re.compile(r"\b(сделаю|возьму|обещаю|отпишусь|проверю|исправлю)\b", re.I),
    "ACKNOWLEDGE": re.compile(r"^(ок|понял[аи]?|ясно|вижу|принято)[.! ]*$", re.I),
    "UNCERTAIN": re.compile(
        r"\b(не уверен|не уверена|возможно|кажется|наверное|может быть|похоже)\b", re.I
    ),
    "CLARIFICATION_REQUESTED": re.compile(
        r"\b(уточни|уточните|что значит|не понял|не поняла|правильно ли)\b", re.I
    ),
    "REPAIRED": re.compile(
        r"\b(точнее|я имел в виду|я имела в виду|поправлюсь|не так выразил)\b", re.I
    ),
    "ARGUMENT": re.compile(r"\b(потому что|так как|поэтому|следовательно|из-за того)\b", re.I),
}


@dataclass(frozen=True, slots=True)
class _ScanRow:
    message_id: str
    conversation_id: str
    external_id: str
    sender_id: str | None
    resolved_timestamp: datetime
    reply_to_external_id: str | None
    revision_id: str
    text: str


@dataclass(frozen=True, slots=True)
class _UtteranceRow:
    id: str
    revision_id: str
    start_codepoint: int
    end_codepoint: int
    exact_text: str
    exact_text_hash: str
    language: str


@dataclass(frozen=True, slots=True)
class _SpanRow:
    id: str
    revision_id: str
    start_codepoint: int
    end_codepoint: int
    exact_text: str
    exact_text_hash: str


@dataclass(frozen=True, slots=True)
class _PropositionRow:
    id: str
    annotation_id: str
    utterance_id: str
    span_id: str
    normalized_text: str
    proposition_type: str
    language: str


def _chunks(values: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _bulk_insert(session: Session, model: type[Any], rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    stamped = datetime.now(UTC)
    prepared: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item.setdefault("id", new_id())
        item.setdefault("created_at", stamped)
        prepared.append(item)
    for chunk in _chunks(prepared, INSERT_BATCH):
        session.execute(insert(model), list(chunk))


class DeterministicAnalyzer:
    codebook_version = "foundational-conversation-ru@0.1.0"
    model_name = "rules-ru-v1"

    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()

    def analyze(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        force: bool = False,
    ) -> AnalysisRun:
        corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        codebook_release, codebook_hash = release_identity(
            self.session, "foundational-conversation-ru", "0.1.0"
        )
        self.codebook_version = codebook_release
        self.codebook_hash = codebook_hash
        dependencies = {
            "snapshot_id": snapshot.id,
            "snapshot_manifest": snapshot.manifest_hash,
            "codebook_artifact": codebook_hash,
            "pipeline": self.settings.pipeline_version,
            "ontology": self.settings.ontology_version,
            "model_runtime": f"deterministic:{self.model_name}",
            "measurement_definitions": "participation-share@1,reply-reciprocity@1",
        }
        if force:
            dependencies["recalculation_nonce"] = new_id()
        idempotency_key = hashlib.sha256(
            "\n".join(f"{key}={value}" for key, value in sorted(dependencies.items())).encode()
        ).hexdigest()
        existing_completed = (
            None
            if force
            else next(
                (
                    candidate
                    for candidate in self.session.scalars(
                        select(AnalysisRun)
                        .where(
                            AnalysisRun.snapshot_id == snapshot.id,
                            AnalysisRun.run_type == "deterministic-foundation",
                            AnalysisRun.status == RunStatus.COMPLETED,
                        )
                        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                    )
                    if candidate.configuration.get("fingerprint") == idempotency_key
                ),
                None,
            )
        )
        if existing_completed is not None:
            return existing_completed
        existing_task = (
            None
            if force
            else self.session.scalar(
                select(AnalysisTask).where(AnalysisTask.idempotency_key == idempotency_key)
            )
        )
        if existing_task is not None:
            existing_run = self.session.get(AnalysisRun, existing_task.run_id)
            if existing_run is not None and existing_run.status == RunStatus.COMPLETED:
                return existing_run
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "deterministic-foundation"
        )
        run = AnalysisRun(
            snapshot_id=snapshot.id,
            run_type="deterministic-foundation",
            status=RunStatus.RUNNING,
            progress=0,
            configuration={
                "language": corpus.language,
                "codebook": self.codebook_version,
                "ontology_version": self.settings.ontology_version,
                "snapshot_id": snapshot.id,
                "fingerprint": idempotency_key,
                "resource_preflight": resource_preflight,
            },
            started_at=datetime.now(UTC),
        )
        self.session.add(run)
        self.session.flush()
        task = AnalysisTask(
            run_id=run.id,
            task_key="foundational_annotations",
            status=RunStatus.RUNNING,
            progress=0,
            idempotency_key=(
                f"{idempotency_key}:retry:{run.id}"
                if existing_task is not None
                else idempotency_key
            ),
        )
        self.session.add(task)
        self.session.flush()
        self.session.add_all(
            DependencyFingerprint(
                task_id=task.id,
                dependency_type=dependency_type,
                dependency_key=dependency_type,
                fingerprint=hashlib.sha256(value.encode()).hexdigest(),
            )
            for dependency_type, value in dependencies.items()
        )
        total = max(self._snapshot_message_count(corpus_id, snapshot.id), 1)
        proposition_by_message: dict[str, list[_PropositionRow]] = defaultdict(list)
        scan_rows: list[_ScanRow] = []
        first_span_by_revision: dict[str, _SpanRow] = {}
        processed = 0
        cursor: SnapshotCursor | None = None
        while True:
            page = self._scan_page(corpus_id, snapshot.id, cursor)
            if not page:
                break
            revision_texts = {row.revision_id: row.text for row in page}
            utterances_by_revision = self._utterances_for_revisions(
                revision_texts, corpus.language
            )
            spans_by_key = self._spans_for_utterances(utterances_by_revision)
            annotation_rows: list[dict[str, Any]] = []
            proposition_rows: list[dict[str, Any]] = []
            epistemic_rows: list[dict[str, Any]] = []
            for row in page:
                processed += 1
                scan_rows.append(row)
                utterances = utterances_by_revision[row.revision_id]
                for utterance in utterances:
                    span = spans_by_key[
                        (
                            utterance.revision_id,
                            utterance.start_codepoint,
                            utterance.end_codepoint,
                        )
                    ]
                    current_first = first_span_by_revision.get(row.revision_id)
                    if current_first is None or (
                        span.start_codepoint,
                        span.end_codepoint,
                        span.id,
                    ) < (
                        current_first.start_codepoint,
                        current_first.end_codepoint,
                        current_first.id,
                    ):
                        first_span_by_revision[row.revision_id] = span
                    acts = self._dialogue_acts(utterance.exact_text)
                    for act in acts:
                        annotation_rows.append(
                            self._annotation_row(
                                snapshot.id,
                                run.id,
                                "span",
                                span.id,
                                "dialogue_act",
                                {"label": act, "holder_id": row.sender_id},
                                span,
                                confidence=0.92 if act != "ASSERT" else 0.72,
                            )
                        )
                    grounding = self._grounding(utterance.exact_text)
                    if grounding:
                        annotation_rows.append(
                            self._annotation_row(
                                snapshot.id,
                                run.id,
                                "span",
                                span.id,
                                "grounding",
                                {"label": grounding, "holder_id": row.sender_id},
                                span,
                                confidence=0.84,
                            )
                        )
                    if PATTERNS["ARGUMENT"].search(utterance.exact_text):
                        annotation_rows.append(
                            self._annotation_row(
                                snapshot.id,
                                run.id,
                                "span",
                                span.id,
                                "argumentation",
                                {"label": "REASON_GIVING", "holder_id": row.sender_id},
                                span,
                                confidence=0.80,
                            )
                        )
                    if self._is_proposition(utterance.exact_text, acts):
                        annotation = self._annotation_row(
                            snapshot.id,
                            run.id,
                            "utterance",
                            utterance.id,
                            "proposition",
                            {
                                "text": utterance.exact_text.rstrip(".!?…"),
                                "type": "proposal" if "PROPOSE" in acts else "claim",
                                "holder_id": row.sender_id,
                            },
                            span,
                            confidence=0.82,
                        )
                        annotation_rows.append(annotation)
                        proposition = _PropositionRow(
                            id=new_id(),
                            annotation_id=annotation["id"],
                            utterance_id=utterance.id,
                            span_id=span.id,
                            normalized_text=utterance.exact_text.rstrip(".!?…").strip(),
                            proposition_type="proposal" if "PROPOSE" in acts else "claim",
                            language=corpus.language,
                        )
                        proposition_rows.append(
                            {
                                "id": proposition.id,
                                "annotation_id": proposition.annotation_id,
                                "utterance_id": proposition.utterance_id,
                                "span_id": proposition.span_id,
                                "normalized_text": proposition.normalized_text,
                                "proposition_type": proposition.proposition_type,
                                "language": proposition.language,
                            }
                        )
                        proposition_by_message[row.message_id].append(proposition)
                        if row.sender_id:
                            epistemic_annotation, observation = self._epistemic_rows(
                                snapshot.id,
                                run.id,
                                row.sender_id,
                                proposition,
                                span,
                                utterance.exact_text,
                            )
                            annotation_rows.append(epistemic_annotation)
                            epistemic_rows.append(observation)
                task.progress = processed / total
                if processed % STREAM_BATCH == 0:
                    task.checkpoint = {
                        "processed": processed,
                        "last_message_id": row.message_id,
                    }
            _bulk_insert(self.session, Annotation, annotation_rows)
            _bulk_insert(self.session, PropositionMention, proposition_rows)
            _bulk_insert(self.session, EpistemicObservation, epistemic_rows)
            last = page[-1]
            cursor = SnapshotCursor.from_values(
                conversation_id=last.conversation_id,
                resolved_timestamp=last.resolved_timestamp,
                message_id=last.message_id,
            )
            self.session.flush()
        self._stance_observations(
            snapshot.id,
            run.id,
            scan_rows,
            proposition_by_message,
            first_span_by_revision,
        )
        self._connect_annotations(run.id)
        self._measure(corpus, snapshot, run)
        task.status = RunStatus.COMPLETED
        task.progress = 1
        run.status = RunStatus.COMPLETED
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        self.session.commit()
        return run

    def _snapshot_message_count(self, corpus_id: str, snapshot_id: str) -> int:
        return int(
            self.session.scalar(
                select(func.count(Message.id))
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .join(
                    MessageRevision,
                    and_(
                        MessageRevision.id == SnapshotMessageRevision.revision_id,
                        MessageRevision.message_id == Message.id,
                    ),
                )
                .where(
                    Conversation.corpus_id == corpus_id,
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                )
            )
            or 0
        )

    def _scan_page(
        self,
        corpus_id: str,
        snapshot_id: str,
        cursor: SnapshotCursor | None,
    ) -> list[_ScanRow]:
        statement = (
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.sender_id,
                Message.resolved_timestamp,
                Message.reply_to_external_id,
                MessageRevision.id,
                MessageRevision.text,
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(
                MessageRevision,
                and_(
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                    MessageRevision.message_id == Message.id,
                ),
            )
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == corpus_id,
                ),
            )
            .where(
                Conversation.corpus_id == corpus_id,
                SnapshotMessageRevision.snapshot_id == snapshot_id,
            )
            .order_by(
                Message.conversation_id,
                Message.resolved_timestamp,
                Message.id,
            )
            .limit(STREAM_BATCH)
        )
        if cursor is not None:
            statement = statement.where(after_snapshot_cursor(cursor))
        return [
            _ScanRow(
                message_id=message_id,
                conversation_id=conversation_id,
                external_id=external_id,
                sender_id=sender_id,
                resolved_timestamp=resolved_timestamp,
                reply_to_external_id=reply_to_external_id,
                revision_id=revision_id,
                text=text,
            )
            for (
                message_id,
                conversation_id,
                external_id,
                sender_id,
                resolved_timestamp,
                reply_to_external_id,
                revision_id,
                text,
            ) in self.session.execute(statement)
        ]

    def _utterances_for_revisions(
        self, revision_texts: dict[str, str], language: str
    ) -> dict[str, list[_UtteranceRow]]:
        revision_ids = list(revision_texts)
        existing: dict[str, list[_UtteranceRow]] = defaultdict(list)
        if revision_ids:
            for chunk in _chunks(revision_ids, INSERT_BATCH):
                for row in self.session.execute(
                    select(
                        Utterance.id,
                        Utterance.revision_id,
                        Utterance.start_codepoint,
                        Utterance.end_codepoint,
                        Utterance.exact_text,
                        Utterance.exact_text_hash,
                        Utterance.language,
                    )
                    .where(Utterance.revision_id.in_(list(chunk)))
                    .order_by(
                        Utterance.revision_id,
                        Utterance.start_codepoint,
                        Utterance.end_codepoint,
                        Utterance.id,
                    )
                ):
                    existing[row.revision_id].append(
                        _UtteranceRow(
                            id=row.id,
                            revision_id=row.revision_id,
                            start_codepoint=row.start_codepoint,
                            end_codepoint=row.end_codepoint,
                            exact_text=row.exact_text,
                            exact_text_hash=row.exact_text_hash,
                            language=row.language,
                        )
                    )
        created: list[dict[str, Any]] = []
        output: dict[str, list[_UtteranceRow]] = {}
        for revision_id, text in revision_texts.items():
            reused = existing.get(revision_id)
            if reused:
                output[revision_id] = reused
                continue
            rows: list[_UtteranceRow] = []
            for start, end, exact in sentence_spans(text):
                utterance = _UtteranceRow(
                    id=new_id(),
                    revision_id=revision_id,
                    start_codepoint=start,
                    end_codepoint=end,
                    exact_text=exact,
                    exact_text_hash=text_hash(exact),
                    language=language,
                )
                rows.append(utterance)
                created.append(
                    {
                        "id": utterance.id,
                        "revision_id": utterance.revision_id,
                        "start_codepoint": utterance.start_codepoint,
                        "end_codepoint": utterance.end_codepoint,
                        "exact_text": utterance.exact_text,
                        "exact_text_hash": utterance.exact_text_hash,
                        "language": utterance.language,
                    }
                )
            output[revision_id] = rows
        _bulk_insert(self.session, Utterance, created)
        if created:
            self.session.flush()
        return output

    def _spans_for_utterances(
        self, utterances_by_revision: dict[str, list[_UtteranceRow]]
    ) -> dict[tuple[str, int, int], _SpanRow]:
        revision_ids = list(utterances_by_revision)
        existing: dict[tuple[str, int, int], _SpanRow] = {}
        if revision_ids:
            for chunk in _chunks(revision_ids, INSERT_BATCH):
                for row in self.session.execute(
                    select(
                        Span.id,
                        Span.revision_id,
                        Span.start_codepoint,
                        Span.end_codepoint,
                        Span.exact_text,
                        Span.exact_text_hash,
                    ).where(Span.revision_id.in_(list(chunk)))
                ):
                    existing[(row.revision_id, row.start_codepoint, row.end_codepoint)] = (
                        _SpanRow(
                            id=row.id,
                            revision_id=row.revision_id,
                            start_codepoint=row.start_codepoint,
                            end_codepoint=row.end_codepoint,
                            exact_text=row.exact_text,
                            exact_text_hash=row.exact_text_hash,
                        )
                    )
        created: list[dict[str, Any]] = []
        output = dict(existing)
        for utterances in utterances_by_revision.values():
            for utterance in utterances:
                key = (
                    utterance.revision_id,
                    utterance.start_codepoint,
                    utterance.end_codepoint,
                )
                if key in output:
                    continue
                span = _SpanRow(
                    id=new_id(),
                    revision_id=utterance.revision_id,
                    start_codepoint=utterance.start_codepoint,
                    end_codepoint=utterance.end_codepoint,
                    exact_text=utterance.exact_text,
                    exact_text_hash=utterance.exact_text_hash,
                )
                output[key] = span
                created.append(
                    {
                        "id": span.id,
                        "revision_id": span.revision_id,
                        "start_codepoint": span.start_codepoint,
                        "end_codepoint": span.end_codepoint,
                        "exact_text": span.exact_text,
                        "exact_text_hash": span.exact_text_hash,
                    }
                )
        _bulk_insert(self.session, Span, created)
        if created:
            self.session.flush()
        return output

    def _dialogue_acts(self, text: str) -> list[str]:
        labels = [
            label
            for label in ("QUESTION", "PROPOSE", "AGREE", "DISAGREE", "COMMIT", "ACKNOWLEDGE")
            if PATTERNS[label].search(text)
        ]
        return labels or ["ASSERT"]

    def _grounding(self, text: str) -> str | None:
        if PATTERNS["CLARIFICATION_REQUESTED"].search(text):
            return "CLARIFICATION_REQUESTED"
        if PATTERNS["REPAIRED"].search(text):
            return "REPAIRED"
        if PATTERNS["ACKNOWLEDGE"].search(text):
            return "ACKNOWLEDGED"
        return None

    @staticmethod
    def _is_proposition(text: str, acts: list[str]) -> bool:
        return len(text.split()) >= 3 and acts != ["ACKNOWLEDGE"] and "QUESTION" not in acts

    def _annotation_row(
        self,
        snapshot_id: str,
        run_id: str,
        object_type: str,
        object_id: str,
        kind: str,
        value: dict[str, Any],
        span: _SpanRow,
        confidence: float,
        *,
        status: str = "provisional",
        alternatives: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        evidence = [
            {
                "object_type": "span",
                "object_id": span.id,
                "revision_id": span.revision_id,
                "start_codepoint": span.start_codepoint,
                "end_codepoint": span.end_codepoint,
                "exact_text_hash": span.exact_text_hash,
            }
        ]
        return {
            "id": new_id(),
            "snapshot_id": snapshot_id,
            "run_id": run_id,
            "object_type": object_type,
            "object_id": object_id,
            "kind": kind,
            "value": value,
            "evidence": evidence,
            "status": status,
            "raw_confidence": confidence,
            "calibrated_confidence": None,
            "alternatives": alternatives or [],
            "provenance": {
                "corpus_snapshot_id": snapshot_id,
                "ontology_version": self.settings.ontology_version,
                "codebook_version": self.codebook_version,
                "codebook_artifact_hash": self.codebook_hash,
                "pipeline_version": self.settings.pipeline_version,
                "model_provider": "deterministic",
                "model": self.model_name,
                "analysis_run_id": run_id,
                "created_at": datetime.now(UTC).isoformat(),
            },
        }

    def _epistemic_rows(
        self,
        snapshot_id: str,
        run_id: str,
        holder_id: str,
        proposition: _PropositionRow,
        span: _SpanRow,
        text: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        label = "UNCERTAIN" if PATTERNS["UNCERTAIN"].search(text) else "COMMITTED"
        commitment = 0.45 if label == "UNCERTAIN" else 0.78
        annotation = self._annotation_row(
            snapshot_id,
            run_id,
            "proposition",
            proposition.id,
            "epistemic_state",
            {
                "label": label,
                "holder_id": holder_id,
                "proposition_id": proposition.id,
                "polarity": "accept",
                "commitment": commitment,
                "certainty": commitment,
                "evidential_basis": "unspecified",
            },
            span,
            confidence=0.86,
        )
        observation = {
            "id": new_id(),
            "annotation_id": annotation["id"],
            "holder_id": holder_id,
            "proposition_id": proposition.id,
            "polarity": "accept",
            "commitment": commitment,
            "certainty": commitment,
            "evidential_basis": "unspecified",
        }
        return annotation, observation

    def _stance_observations(
        self,
        snapshot_id: str,
        run_id: str,
        rows: list[_ScanRow],
        proposition_by_message: dict[str, list[_PropositionRow]],
        first_span_by_revision: dict[str, _SpanRow],
    ) -> None:
        external_lookup = {(row.conversation_id, row.external_id): row for row in rows}
        annotation_rows: list[dict[str, Any]] = []
        stance_rows: list[dict[str, Any]] = []
        for row in rows:
            if not row.sender_id or not row.reply_to_external_id:
                continue
            target_message = external_lookup.get(
                (row.conversation_id, row.reply_to_external_id)
            )
            if not target_message or not proposition_by_message.get(target_message.message_id):
                continue
            position = None
            strength = 0.0
            if PATTERNS["AGREE"].search(row.text):
                position, strength = "support", 0.8
            elif PATTERNS["DISAGREE"].search(row.text):
                position, strength = "oppose", -0.8
            if position is None:
                continue
            span = first_span_by_revision.get(row.revision_id)
            if span is None:
                continue
            candidates = proposition_by_message[target_message.message_id]
            if len(candidates) != 1:
                annotation_rows.append(
                    self._unresolved_stance_row(
                        snapshot_id, run_id, row, span, position, strength, candidates
                    )
                )
                continue
            target = candidates[0]
            annotation = self._annotation_row(
                snapshot_id,
                run_id,
                "message",
                row.message_id,
                "stance",
                {
                    "position": position,
                    "holder_id": row.sender_id,
                    "target_type": "proposition",
                    "target_id": target.id,
                    "strength": strength,
                },
                span,
                confidence=0.84,
            )
            annotation_rows.append(annotation)
            stance_rows.append(
                {
                    "id": new_id(),
                    "annotation_id": annotation["id"],
                    "holder_id": row.sender_id,
                    "target_type": "proposition",
                    "target_id": target.id,
                    "position": position,
                    "strength": strength,
                    "certainty": 0.8,
                    "target_weight": 1.0,
                    "resolution_status": "RESOLVED",
                }
            )
        _bulk_insert(self.session, Annotation, annotation_rows)
        _bulk_insert(self.session, StanceObservation, stance_rows)

    def _unresolved_stance_row(
        self,
        snapshot_id: str,
        run_id: str,
        row: _ScanRow,
        span: _SpanRow,
        position: str,
        strength: float,
        candidates: list[_PropositionRow],
    ) -> dict[str, Any]:
        annotation = self._annotation_row(
            snapshot_id,
            run_id,
            "message",
            row.message_id,
            "stance",
            {
                "position": position,
                "holder_id": row.sender_id,
                "resolution_status": "ABSTAIN",
                "candidate_target_ids": [candidate.id for candidate in candidates],
                "strength": strength,
            },
            span,
            confidence=0.45,
            status="disputed",
            alternatives=[
                {"target_id": candidate.id, "weight": 1 / len(candidates)}
                for candidate in candidates
            ],
        )
        return annotation

    def _connect_annotations(self, run_id: str) -> None:
        existing = {
            (
                source_type,
                source_id,
                target_type,
                target_id,
                relation,
            )
            for source_type, source_id, target_type, target_id, relation in self.session.execute(
                select(
                    DerivationEdge.source_type,
                    DerivationEdge.source_id,
                    DerivationEdge.target_type,
                    DerivationEdge.target_id,
                    DerivationEdge.relation,
                ).where(DerivationEdge.run_id == run_id)
            )
        }
        pending: list[dict[str, Any]] = []
        annotations = self.session.execute(
            select(Annotation.id, Annotation.evidence)
            .where(Annotation.run_id == run_id)
            .execution_options(yield_per=STREAM_BATCH)
        )
        for annotation_id, evidence_items in annotations:
            for evidence in evidence_items or []:
                source_id = evidence.get("object_id")
                source_type = evidence.get("object_type")
                if not source_id or not source_type:
                    continue
                key = (source_type, source_id, "annotation", annotation_id, "DERIVED_FROM")
                if key in existing:
                    continue
                existing.add(key)
                pending.append(
                    {
                        "id": new_id(),
                        "source_type": source_type,
                        "source_id": source_id,
                        "target_type": "annotation",
                        "target_id": annotation_id,
                        "relation": "DERIVED_FROM",
                        "run_id": run_id,
                    }
                )
        _bulk_insert(self.session, DerivationEdge, pending)

    def _measure(
        self,
        corpus: Corpus,
        snapshot: CorpusSnapshot,
        run: AnalysisRun,
    ) -> None:
        registry = foundational_registry()
        context = MeasurementContext(
            session=self.session,
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=run.id,
        )
        participation_result = registry.execute("participation-share@1", context)
        registry.execute("reply-reciprocity@1", context)
        shares = participation_result.result.get("estimate", {})
        top = max(shares.items(), key=lambda item: item[1], default=(None, 0))
        if top[0]:
            participant = self.session.get(Participant, top[0])
            finding = Finding(
                run_id=run.id,
                claim=(
                    f"{participant.display_name if participant else 'Участник'} "
                    f"написал(а) наибольшую долю сообщений: {top[1]:.0%}."
                ),
                epistemic_level=EpistemicLevel.MEASUREMENT,
                causal_status=CausalStatus.DESCRIPTIVE,
                supporting_evidence=[],
                counterevidence=[],
                alternative_explanations=["Доля сообщений не является мерой влияния или власти."],
                sensitivity_results=[],
                dependency_dag_root=participation_result.id,
                provenance={"snapshot_id": snapshot.id, "run_id": run.id},
            )
            self.session.add(finding)
            self.session.flush()
            _bulk_insert(
                self.session,
                DerivationEdge,
                [
                    {
                        "id": new_id(),
                        "source_type": "measurement",
                        "source_id": participation_result.id,
                        "target_type": "finding",
                        "target_id": finding.id,
                        "relation": "SUPPORTS_FINDING",
                        "run_id": run.id,
                    }
                ],
            )
        return


def select_conversation_ids(corpus_id: str):
    from .models import Conversation

    return select(Conversation.id).where(Conversation.corpus_id == corpus_id)
