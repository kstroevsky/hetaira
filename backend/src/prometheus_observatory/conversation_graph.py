from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .availability import NOT_APPLICABLE, feature_available_at, revision_availability, utc
from .codebooks import release_identity
from .config import get_settings
from .execution_provenance import ExecutionProvenanceService
from .feature_dependencies import FeatureDependencyRegistry
from .measurement_uncertainty import (
    probability_status,
    response_candidate_uncertainty_input,
    sampling_eligibility,
    source_native_reply_uncertainty_input,
)
from .model_gateway import (
    EvidenceItem,
    LocalOpenAICompatibleEmbeddingAdapter,
    ModelPolicy,
    ModelRouter,
    TaskCapabilityRegistry,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    Annotation,
    AnnotationReview,
    AnnotationSet,
    AnnotationUnit,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    DiscourseRelation,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageFeature,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageRevision,
    Span,
    new_id,
)
from .ontology import PrivacyPolicy
from .payload_storage import ImmutablePayloadStorage
from .selectors import resolve_completed_dependency_run, resolve_corpus_snapshot
from .snapshot_scan import (
    SnapshotCursor,
    after_snapshot_cursor,
    restore_snapshot_scan,
    snapshot_scan_checkpoint,
)
from .streaming_engine import (
    BudgetWatchdog,
    bulk_insert_chunks,
    conversation_sequence_map,
    delete_uncheckpointed_run_tail,
    iter_snapshot_scalar_batches,
    load_revision_texts,
)
from .text import normalize_text
from .validity import provisional_validity_report
from .workspace import sender_display_name

ANALYSIS_VERSION = "conversation-graph-rules-ru@0.8.0"
LEXICAL_METHOD = "lexical-cosine-ru@0.1.0"
ENCODER_METHOD = "multilingual-e5-cosine@0.1.0"
ENCODER_FEATURE_PRODUCER_VERSION = "multilingual-e5-query-embedding-f32@0.2.0"
CANDIDATE_POLICY_VERSION = "strict-prior-reply-candidates@0.3.0"
CANDIDATE_FEATURE_POLICY_VERSION = "reply-candidate-features@0.2.0"
_SQL_IN_CHUNK = 5_000
TOKEN_PATTERN = re.compile(r"[\w-]+", re.UNICODE)
SECOND_PERSON_PATTERN = re.compile(
    r"\b(?:ты|тебя|тебе|тобой|вы|вас|вам|вами|твой|твоя|твоё|твое|твои|"
    r"ваш|ваша|ваше|ваши|твоего|твоей|твоим|вашего|вашей|вашим)\b",
    re.I,
)
QUOTE_PATTERNS = (
    re.compile(r"(?m)^\s*>\s*(.+)$"),
    re.compile(r"«([^»]+)»"),
    re.compile(r'"([^"\n]+)"'),
)
DISCOURSE_PATTERNS: dict[str, re.Pattern[str]] = {
    "ACKNOWLEDGES": re.compile(r"\b(понял[аи]?|ясно|спасибо|ок(?:ей)?|принято)\b", re.I),
    "CORRECTS": re.compile(r"\b(нет[, :]|не так|поправ(?:ка|лю)|точнее говоря)\b", re.I),
    "CONTRASTS": re.compile(r"\b(но|однако|зато|впрочем)\b", re.I),
    "CLARIFIES": re.compile(r"\b(точнее|то есть|имею в виду|уточн(?:ю|ение))\b", re.I),
    "ACCEPTS": re.compile(r"\b(соглас(?:ен|на|ны)|принимаю|давайте|давай|поддерживаю)\b", re.I),
    "REJECTS": re.compile(r"\b(не соглас(?:ен|на|ны)|не подходит|отклон(?:яю|яем)|против)\b", re.I),
}


def _json_result_bytes(payload: Any) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":")).encode()
    )


@dataclass(frozen=True, slots=True)
class MessageRow:
    message_id: str
    revision_id: str
    conversation_id: str
    external_id: str
    reply_to_external_id: str | None
    sender_id: str | None
    sent_at: datetime
    text: str
    text_hash: str
    sequence_index: int | None = None

    def checkpoint(self) -> dict[str, Any]:
        return self.compact_checkpoint()

    def compact_checkpoint(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "revision_id": self.revision_id,
            "conversation_id": self.conversation_id,
            "external_id": self.external_id,
            "reply_to_external_id": self.reply_to_external_id,
            "sender_id": self.sender_id,
            "sent_at": self.sent_at.isoformat(),
            "text_hash": self.text_hash,
            "sequence_index": self.sequence_index,
        }

    @classmethod
    def from_checkpoint(cls, value: dict[str, Any]) -> MessageRow:
        sent_at = datetime.fromisoformat(value["sent_at"])
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=UTC)
        return cls(
            message_id=value["message_id"],
            revision_id=value["revision_id"],
            conversation_id=value["conversation_id"],
            external_id=value["external_id"],
            reply_to_external_id=value.get("reply_to_external_id"),
            sender_id=value.get("sender_id"),
            sent_at=sent_at,
            text=str(value.get("text") or ""),
            text_hash=value["text_hash"],
            sequence_index=(
                int(value["sequence_index"])
                if value.get("sequence_index") is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    row: MessageRow
    score: float
    source_native: bool
    features: dict[str, Any] | None = None


class ConversationGraphService:
    """Corpus-wide provisional response and discourse graph analysis."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        linguistic_run_id: str | None = None,
        foundation_run_id: str | None = None,
        include_encoder: bool = True,
        candidate_limit: int | None = None,
        result_limit: int | None = None,
        execute: bool = True,
        mode: str = "full",
        force: bool = False,
    ) -> AnalysisRun:
        if mode not in {"full", "explicit_streaming"}:
            raise ValueError(f"Unsupported conversation graph mode '{mode}'")
        _corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        if mode == "explicit_streaming":
            return self._create_explicit_streaming(
                corpus_id,
                snapshot,
                execute=execute,
                force=force,
            )
        candidate_limit = candidate_limit or self.settings.conversation_graph_candidate_limit
        result_limit = result_limit or self.settings.conversation_graph_result_limit
        if not 1 <= result_limit <= candidate_limit <= 200:
            raise ValueError(
                "result_limit must be positive and no greater than candidate_limit <= 200"
            )
        linguistic_dependency = resolve_completed_dependency_run(
            self.session,
            snapshot_id=snapshot.id,
            run_type="linguistic-analysis",
            run_id=linguistic_run_id,
            allow_missing=True,
            require_unambiguous=True,
        )
        dialogue_act_dependency = resolve_completed_dependency_run(
            self.session,
            snapshot_id=snapshot.id,
            run_type="deterministic-foundation",
            run_id=foundation_run_id,
            allow_missing=True,
            require_unambiguous=True,
        )
        codebook_release, codebook_hash = release_identity(
            self.session, "conversation-graph-ru", "0.2.0"
        )
        configuration = {
            "analysis_version": ANALYSIS_VERSION,
            "codebook_release": codebook_release,
            "codebook_artifact_hash": codebook_hash,
            "candidate_limit": candidate_limit,
            "result_limit": result_limit,
            "gap_hours": self.settings.default_session_gap_hours,
            "candidate_policy": {
                "version": CANDIDATE_POLICY_VERSION,
                "history_cutoff": "strictly_before_source_timestamp",
                "window": "same_conversation_gap_hours_then_recent_candidate_limit",
                "source_native_out_of_window_target": "retain",
                "candidate_universe": "persist_before_ranking",
                "result_limit_applies_after_ranking": True,
                "ranking": LEXICAL_METHOD,
                "proposal_eligibility": {
                    "source_native_reply_target_takes_precedence": True,
                    "inferred_rank": 1,
                    "minimum_lexical_similarity": 0.15,
                    "score_semantics": "operational_threshold_not_probability",
                },
            },
            "candidate_feature_policy": {
                "version": CANDIDATE_FEATURE_POLICY_VERSION,
                "role": "challenger_features_only",
                "ranking_effect": "none",
                "historical_cutoff": "strictly_before_source_timestamp",
                "linguistic_run_id": (
                    linguistic_dependency.id if linguistic_dependency is not None else None
                ),
                "dialogue_act_run_id": (
                    dialogue_act_dependency.id if dialogue_act_dependency is not None else None
                ),
                "topic_context_dependency": {
                    "status": "unavailable",
                    "reason": "pinned_per_message_topic_feature_contract_not_defined",
                },
            },
            "batch_size": self.settings.conversation_graph_batch_size,
            "include_encoder": include_encoder,
            "encoder": {
                "provider": "local-openai-compatible-embeddings",
                "base_url": self.settings.local_embedding_base_url,
                "model": self.settings.local_embedding_model,
                "model_revision": self.settings.local_embedding_revision,
                "input_prefix": "query: ",
                "max_tokens": 512,
                "pooling": "mean",
                "normalized": True,
            },
            "score_semantics": "uncalibrated_similarity",
            "accepted_edges": False,
        }
        fingerprint = hashlib.sha256(
            json.dumps(
                {"snapshot_id": snapshot.id, **configuration},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        existing = next(
            (
                candidate
                for candidate in self.session.scalars(
                    select(AnalysisRun).where(
                        AnalysisRun.snapshot_id == snapshot.id,
                        AnalysisRun.run_type == "conversation-graph",
                    )
                )
                if candidate.configuration.get("fingerprint") == fingerprint
            ),
            None,
        )
        if existing is not None and not force:
            if execute and existing.status in {"pending", "failed", "cancelled"}:
                return self.resume(existing.id)
            return existing
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "conversation-graph",
            batch_size=self.settings.conversation_graph_batch_size,
            window_size=candidate_limit,
            include_encoder=include_encoder,
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="conversation-graph",
            status="pending",
            progress=0,
            configuration={
                **configuration,
                "fingerprint": fingerprint,
                "resource_preflight": resource_preflight,
            },
        )
        self.session.add(run)
        self.session.flush()
        for index, task_key in enumerate(
            ("candidate_generation", "lexical_scoring", "discourse_proposals", "encoder_challenger")
        ):
            task = AnalysisTask(
                id=new_id(),
                run_id=run.id,
                task_key=task_key,
                status="pending",
                progress=0,
                idempotency_key=f"{run.id}:{task_key}",
                checkpoint=(
                    snapshot_scan_checkpoint(snapshot, cursor=None, processed=0)
                    if index
                    else {
                        **snapshot_scan_checkpoint(snapshot, cursor=None, processed=0),
                        "history": [],
                        "pending_history": [],
                    }
                ),
            )
            self.session.add(task)
            self.session.flush()
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="conversation_graph_configuration",
                    dependency_key=task_key,
                    fingerprint=fingerprint,
                )
            )
            for dependency_type, dependency_run in (
                ("candidate_linguistic_run", linguistic_dependency),
                ("candidate_dialogue_act_run", dialogue_act_dependency),
            ):
                if dependency_run is None:
                    continue
                self.session.add(
                    DependencyFingerprint(
                        id=new_id(),
                        task_id=task.id,
                        dependency_type=dependency_type,
                        dependency_key=dependency_run.id,
                        fingerprint=hashlib.sha256(dependency_run.id.encode()).hexdigest(),
                    )
                )
        self.session.commit()
        return self.execute(run.id) if execute else run

    def _create_explicit_streaming(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        *,
        execute: bool = True,
        force: bool = False,
    ) -> AnalysisRun:
        """Keyset-paginated streaming discourse pass over explicit reply pairs in a snapshot.

        Scales cleanly to 100k+ messages in bounded memory and unlocks pair/participant
        expressed agreement & disagreement without materializing O(N * candidate_limit)
        candidate universes.
        """
        codebook_release, codebook_hash = release_identity(
            self.session, "conversation-graph-ru", "0.2.0"
        )
        batch_size = 2000
        configuration: dict[str, Any] = {
            "analysis_version": ANALYSIS_VERSION,
            "mode": "explicit_streaming",
            "codebook_release": codebook_release,
            "codebook_artifact_hash": codebook_hash,
            "batch_size": batch_size,
            "include_encoder": False,
            "accepted_edges": False,
            "score_semantics": "uncalibrated_similarity",
        }
        if force:
            configuration["recalculation_nonce"] = new_id()
        fingerprint = hashlib.sha256(
            json.dumps(
                {"snapshot_id": snapshot.id, **configuration},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if not force:
            existing = next(
                (
                    candidate
                    for candidate in self.session.scalars(
                        select(AnalysisRun).where(
                            AnalysisRun.snapshot_id == snapshot.id,
                            AnalysisRun.run_type == "conversation-graph",
                        )
                    )
                    if candidate.configuration.get("fingerprint") == fingerprint
                ),
                None,
            )
            if existing is not None:
                if execute and existing.status in {"pending", "failed", "cancelled", "running"}:
                    return self.resume(existing.id)
                return existing

        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "conversation-graph",
            batch_size=batch_size,
            window_size=1,
            include_encoder=False,
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="conversation-graph",
            status="running" if execute else "pending",
            progress=0,
            started_at=datetime.now(UTC) if execute else None,
            configuration={
                **configuration,
                "fingerprint": fingerprint,
                "resource_preflight": resource_preflight,
            },
        )
        self.session.add(run)
        self.session.flush()
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="explicit_discourse_stream",
            status="running" if execute else "pending",
            progress=0,
            idempotency_key=f"{run.id}:explicit_discourse_stream",
            checkpoint={
                "pairs_scanned": 0,
                "relations_created": 0,
                "cursor": None,
                "relation_type_counts": {},
            },
        )
        self.session.add(task)
        self.session.flush()
        self.session.add(
            DependencyFingerprint(
                id=new_id(),
                task_id=task.id,
                dependency_type="conversation_graph_configuration",
                dependency_key="explicit_discourse_stream",
                fingerprint=fingerprint,
            )
        )
        self.session.commit()
        if not execute:
            return run
        return self.execute(run.id)

    def _run_explicit_streaming(self, run: AnalysisRun) -> None:
        snapshot = self._snapshot(run.snapshot_id)
        corpus_id = snapshot.corpus_id
        batch_size = int(run.configuration["batch_size"])
        task = self._tasks(run.id)["explicit_discourse_stream"]
        checkpoint = dict(task.checkpoint or {})
        last_sent_at = (
            datetime.fromisoformat(checkpoint["cursor"]["sent_at"])
            if checkpoint.get("cursor")
            else None
        )
        last_msg_id = checkpoint["cursor"]["message_id"] if checkpoint.get("cursor") else None
        if last_sent_at is not None and last_sent_at.tzinfo is None:
            last_sent_at = last_sent_at.replace(tzinfo=UTC)
        pairs_scanned = int(checkpoint.get("pairs_scanned", 0))
        relations_created = int(checkpoint.get("relations_created", 0))
        relation_type_counts: Counter[str] = Counter(checkpoint.get("relation_type_counts", {}))
        provenance_payload = self._provenance(run, ANALYSIS_VERSION)
        watchdog = self._budget_watchdog(run)
        if last_sent_at is not None and last_msg_id is not None:
            tail_ids = self._explicit_streaming_tail_source_ids(
                snapshot.id, corpus_id, last_sent_at, last_msg_id
            )
            if tail_ids:
                delete_uncheckpointed_run_tail(
                    self.session, run.id, source_message_ids=tail_ids
                )
                self.session.flush()

        src_msg = aliased(Message)
        tgt_msg = aliased(Message)
        src_rev = aliased(MessageRevision)
        tgt_rev = aliased(MessageRevision)
        src_smr = aliased(SnapshotMessageRevision)
        tgt_smr = aliased(SnapshotMessageRevision)

        while True:
            if self._is_cancelled(run.id):
                return
            stmt = (
                select(
                    src_msg.id,
                    src_rev.id,
                    src_msg.conversation_id,
                    src_msg.external_id,
                    src_msg.reply_to_external_id,
                    src_msg.sender_id,
                    src_msg.sent_at,
                    src_rev.text,
                    src_rev.text_hash,
                    tgt_msg.id,
                    tgt_rev.id,
                    tgt_msg.external_id,
                    tgt_msg.reply_to_external_id,
                    tgt_msg.sender_id,
                    tgt_msg.sent_at,
                    tgt_rev.text,
                    tgt_rev.text_hash,
                )
                .select_from(src_smr)
                .join(src_msg, src_msg.id == src_smr.message_id)
                .join(Conversation, Conversation.id == src_msg.conversation_id)
                .join(
                    src_rev,
                    and_(
                        src_rev.id == src_smr.revision_id,
                        src_rev.message_id == src_msg.id,
                    ),
                )
                .join(
                    tgt_msg,
                    and_(
                        tgt_msg.conversation_id == src_msg.conversation_id,
                        tgt_msg.external_id == src_msg.reply_to_external_id,
                        tgt_msg.id != src_msg.id,
                    ),
                )
                .join(
                    tgt_smr,
                    and_(
                        tgt_smr.snapshot_id == snapshot.id,
                        tgt_smr.message_id == tgt_msg.id,
                    ),
                )
                .join(
                    tgt_rev,
                    and_(
                        tgt_rev.id == tgt_smr.revision_id,
                        tgt_rev.message_id == tgt_msg.id,
                    ),
                )
                .where(
                    src_smr.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                    src_msg.reply_to_external_id.is_not(None),
                )
            )
            if last_sent_at is not None and last_msg_id is not None:
                stmt = stmt.where(
                    or_(
                        src_msg.sent_at > last_sent_at,
                        and_(src_msg.sent_at == last_sent_at, src_msg.id > last_msg_id),
                    )
                )
            stmt = stmt.order_by(src_msg.sent_at.asc(), src_msg.id.asc()).limit(batch_size)
            batch = self.session.execute(stmt).all()
            if not batch:
                break

            annotation_rows: list[dict[str, Any]] = []
            relation_rows: list[dict[str, Any]] = []
            created_at = datetime.now(UTC)
            for row in batch:
                (
                    s_id,
                    s_rev_id,
                    conv_id,
                    s_ext,
                    s_reply_ext,
                    s_sender,
                    s_sent,
                    s_text,
                    s_hash,
                    t_id,
                    t_rev_id,
                    t_ext,
                    t_reply_ext,
                    t_sender,
                    t_sent,
                    t_text,
                    t_hash,
                ) = row
                s_sent = utc(s_sent) or s_sent
                t_sent = utc(t_sent) or t_sent
                last_sent_at = s_sent
                last_msg_id = s_id
                pairs_scanned += 1
                s_text = normalize_text(s_text or "")
                t_text = normalize_text(t_text or "")
                if not s_text.strip() or not t_text.strip():
                    continue
                src_row = MessageRow(
                    message_id=s_id,
                    revision_id=s_rev_id,
                    conversation_id=conv_id,
                    external_id=s_ext,
                    reply_to_external_id=s_reply_ext,
                    sender_id=s_sender,
                    sent_at=s_sent,
                    text=s_text,
                    text_hash=s_hash,
                )
                tgt_row = MessageRow(
                    message_id=t_id,
                    revision_id=t_rev_id,
                    conversation_id=conv_id,
                    external_id=t_ext,
                    reply_to_external_id=t_reply_ext,
                    sender_id=t_sender,
                    sent_at=t_sent,
                    text=t_text,
                    text_hash=t_hash,
                )
                score = self._sparse_cosine(
                    self._term_counts(s_text), self._term_counts(t_text)
                )
                proposals = self._discourse_proposals(src_row, tgt_row, score)
                for proposal in proposals:
                    rel_type = proposal["relation_type"]
                    ann_id = new_id()
                    annotation_rows.append(
                        {
                            "id": ann_id,
                            "snapshot_id": snapshot.id,
                            "run_id": run.id,
                            "object_type": "message_pair",
                            "object_id": s_id,
                            "kind": "discourse_relation",
                            "value": {
                                "relation_type": rel_type,
                                "source_message_id": s_id,
                                "target_message_id": t_id,
                                "method": ANALYSIS_VERSION,
                                "mode": "explicit_streaming",
                                "accepted_edge": False,
                                "eligibility_reasons": ["source_native_explicit_reply"],
                                "structural_basis": proposal["structural_basis"],
                                "context_evidence": [
                                    self._row_evidence(src_row),
                                    self._row_evidence(tgt_row),
                                ],
                            },
                            "evidence": proposal["evidence"],
                            "status": "provisional",
                            "raw_confidence": None,
                            "calibrated_confidence": None,
                            "alternatives": [],
                            "provenance": provenance_payload,
                            "created_at": created_at,
                        }
                    )
                    relation_rows.append(
                        {
                            "id": new_id(),
                            "snapshot_id": snapshot.id,
                            "run_id": run.id,
                            "source_message_id": s_id,
                            "target_message_id": t_id,
                            "source_revision_id": s_rev_id,
                            "target_revision_id": t_rev_id,
                            "relation_type": rel_type,
                            "annotation_id": ann_id,
                            "scoring_method": ANALYSIS_VERSION,
                            "raw_score": score,
                            "status": "provisional",
                            "created_at": created_at,
                        }
                    )
                    relation_type_counts[rel_type] += 1
                    relations_created += 1

            if annotation_rows:
                bulk_insert_chunks(self.session, Annotation, annotation_rows)
                self.session.flush()
                bulk_insert_chunks(self.session, DiscourseRelation, relation_rows)
                watchdog.add_result_bytes(
                    _json_result_bytes(annotation_rows) + _json_result_bytes(relation_rows)
                )
            budget = watchdog.check()
            task.checkpoint = {
                "pairs_scanned": pairs_scanned,
                "relations_created": relations_created,
                "relation_type_counts": dict(relation_type_counts),
                "cursor": {
                    "sent_at": last_sent_at.isoformat() if last_sent_at is not None else None,
                    "message_id": last_msg_id,
                },
                "budget": budget,
            }
            self.session.commit()
            if len(batch) < batch_size:
                break

        run = self._run(run.id)
        task = self._tasks(run.id)["explicit_discourse_stream"]
        if run.status == "cancelled":
            return
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {
            "pairs_scanned": pairs_scanned,
            "relations_created": relations_created,
            "relation_type_counts": dict(relation_type_counts),
            "cursor": {
                "sent_at": last_sent_at.isoformat() if last_sent_at is not None else None,
                "message_id": last_msg_id,
            },
        }
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        run.configuration = {
            **run.configuration,
            "explicit_pairs_scanned": pairs_scanned,
            "discourse_relations_created": relations_created,
            "relation_type_counts": dict(relation_type_counts),
        }
        self.session.commit()

    def execute(self, run_id: str) -> AnalysisRun:
        run = self._run(run_id)
        if run.status == "completed":
            return run
        if run.status == "cancelled":
            return run
        run.status = "running"
        run.started_at = run.started_at or datetime.now(UTC)
        run.error = None
        self.session.commit()
        try:
            if run.configuration.get("mode") == "explicit_streaming":
                self._run_explicit_streaming(run)
                return self._run(run.id)
            self._run_baseline(run)
            if self._is_cancelled(run.id):
                return self._run(run.id)
            try:
                self._run_encoder(run)
            except Exception as encoder_error:
                self.session.rollback()
                run = self._run(run.id)
                encoder_task = self._tasks(run.id)["encoder_challenger"]
                encoder_task.status = "failed"
                encoder_task.error = str(encoder_error)
                run.configuration = {
                    **run.configuration,
                    "encoder_warning": str(encoder_error),
                }
                self.session.commit()
            run = self._run(run.id)
            if run.status != "cancelled":
                run.status = "completed"
                run.progress = 1
                run.completed_at = datetime.now(UTC)
                self.session.commit()
            return run
        except Exception as error:
            self.session.rollback()
            run = self._run(run_id)
            run.status = "failed"
            run.error = str(error)
            self.session.commit()
            raise

    def cancel(self, run_id: str) -> AnalysisRun:
        run = self._run(run_id)
        if run.status != "completed":
            run.status = "cancelled"
            run.completed_at = datetime.now(UTC)
            self.session.commit()
        return run

    def resume(self, run_id: str) -> AnalysisRun:
        run = self._run(run_id)
        if run.status == "completed":
            return run
        expected = run.configuration.get("fingerprint")
        fingerprints = list(
            self.session.scalars(
                select(DependencyFingerprint.fingerprint)
                .join(AnalysisTask, AnalysisTask.id == DependencyFingerprint.task_id)
                .where(
                    AnalysisTask.run_id == run.id,
                    DependencyFingerprint.dependency_type == "conversation_graph_configuration",
                )
            )
        )
        if not fingerprints or any(item != expected for item in fingerprints):
            raise ValueError("analysis dependency fingerprint changed; create a new run")
        run.status = "pending"
        run.completed_at = None
        self.session.commit()
        return self.execute(run.id)

    def run_payload(self, run_id: str) -> dict[str, Any]:
        run = self._run(run_id)
        tasks = list(
            self.session.scalars(
                select(AnalysisTask)
                .where(AnalysisTask.run_id == run.id)
                .order_by(AnalysisTask.created_at, AnalysisTask.task_key)
            )
        )
        return {
            "id": run.id,
            "snapshot_id": run.snapshot_id,
            "run_type": run.run_type,
            "status": run.status,
            "progress": run.progress,
            "configuration": run.configuration,
            "started_at": run.started_at,
            "completed_at": run.completed_at,
            "error": run.error,
            "execution_provenance": ExecutionProvenanceService(
                self.session
            ).producing_execution(run.id),
            "tasks": [
                {
                    "id": task.id,
                    "task_key": task.task_key,
                    "status": task.status,
                    "progress": task.progress,
                    "checkpoint": task.checkpoint,
                    "error": task.error,
                }
                for task in tasks
            ],
        }

    def graph(
        self,
        corpus_id: str,
        *,
        run_id: str | None = None,
        message_id: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        run = self._graph_run(corpus_id, run_id)
        limit = min(max(limit, 1), 250)
        response_query = select(ResponseRelation).where(ResponseRelation.run_id == run.id)
        discourse_query = select(DiscourseRelation).where(DiscourseRelation.run_id == run.id)
        if message_id:
            response_query = response_query.where(
                or_(
                    ResponseRelation.source_message_id == message_id,
                    ResponseRelation.target_message_id == message_id,
                )
            )
            discourse_query = discourse_query.where(
                or_(
                    DiscourseRelation.source_message_id == message_id,
                    DiscourseRelation.target_message_id == message_id,
                )
            )
        responses = list(
            self.session.scalars(
                response_query.order_by(
                    ResponseRelation.source_message_id,
                    ResponseRelation.scoring_method,
                    ResponseRelation.rank,
                )
                .offset(offset)
                .limit(limit)
            )
        )
        discourse = list(
            self.session.scalars(
                discourse_query.order_by(
                    DiscourseRelation.source_message_id,
                    DiscourseRelation.relation_type,
                )
                .offset(offset)
                .limit(limit)
            )
        )
        explicit = self._explicit_edges(run.snapshot_id, message_id, offset, limit)
        message_ids = {edge.source_message_id for edge in [*responses, *discourse]} | {
            edge.target_message_id for edge in [*responses, *discourse]
        }
        message_ids |= {edge["source_message_id"] for edge in explicit}
        message_ids |= {edge["target_message_id"] for edge in explicit}
        messages = self._message_payloads(run.snapshot_id, message_ids)
        message_by_id = {message["id"]: message for message in messages}
        reviews = self._review_map(
            [edge.annotation_id for edge in responses if edge.annotation_id]
            + [edge.annotation_id for edge in discourse]
        )
        candidate_features = self._response_candidate_feature_map(run.id, responses)
        response_annotations = {
            annotation.id: annotation
            for annotation in self.session.scalars(
                select(Annotation).where(
                    Annotation.id.in_(
                        [edge.annotation_id for edge in responses if edge.annotation_id]
                    )
                )
            )
        }
        run_data = self.run_payload(run.id)
        optional_failures = [
            task["error"] or task["status"]
            for task in run_data["tasks"]
            if task["task_key"] == "encoder_challenger" and task["status"] == "failed"
        ]
        return {
            "run": run_data,
            "validity_report": provisional_validity_report(
                run_id=run.id,
                execution_status=run.status,
                sample_size=len(responses),
                unavailable_reasons=optional_failures,
            ),
            "messages": messages,
            "explicit_replies": [
                {
                    **edge,
                    "measurement_uncertainty": (
                        native_input := source_native_reply_uncertainty_input(
                            source_message_id=edge["source_message_id"],
                            target_message_id=edge["target_message_id"],
                            source_revision_id=message_by_id[edge["source_message_id"]][
                                "revision_id"
                            ],
                            target_revision_id=message_by_id[edge["target_message_id"]][
                                "revision_id"
                            ],
                            analysis_run_id=run.id,
                        )
                    ).model_dump(mode="json"),
                    "probability_status": probability_status(native_input),
                    "sampling_eligibility": sampling_eligibility(native_input),
                }
                for edge in explicit
            ],
            "response_candidates": [
                {
                    "id": edge.id,
                    "annotation_id": edge.annotation_id,
                    "source_message_id": edge.source_message_id,
                    "target_message_id": edge.target_message_id,
                    "source_revision_id": edge.source_revision_id,
                    "target_revision_id": edge.target_revision_id,
                    "method": edge.scoring_method,
                    "rank": edge.rank,
                    "raw_score": edge.confidence,
                    "score_semantics": "uncalibrated_similarity",
                    "candidate_features": candidate_features.get(
                        (edge.source_message_id, edge.target_message_id)
                    ),
                    "status": edge.status,
                    "review": reviews.get(edge.annotation_id),
                    "proposal_eligible": self._proposal_eligibility(
                        message_by_id[edge.source_message_id]["reply_to_external_id"],
                        message_by_id[edge.target_message_id]["external_id"],
                        edge.rank or 0,
                        edge.confidence,
                    )[0],
                    "eligibility_reasons": self._proposal_eligibility(
                        message_by_id[edge.source_message_id]["reply_to_external_id"],
                        message_by_id[edge.target_message_id]["external_id"],
                        edge.rank or 0,
                        edge.confidence,
                    )[1],
                    "measurement_uncertainty": (
                        uncertainty_input := response_candidate_uncertainty_input(
                            edge,
                            response_annotations.get(edge.annotation_id or ""),
                            reviews.get(edge.annotation_id),
                        )
                    ).model_dump(mode="json"),
                    "probability_status": probability_status(uncertainty_input),
                    "sampling_eligibility": sampling_eligibility(uncertainty_input),
                }
                for edge in responses
            ],
            "discourse_relations": [
                {
                    "id": edge.id,
                    "annotation_id": edge.annotation_id,
                    "source_message_id": edge.source_message_id,
                    "target_message_id": edge.target_message_id,
                    "source_revision_id": edge.source_revision_id,
                    "target_revision_id": edge.target_revision_id,
                    "relation_type": edge.relation_type,
                    "method": edge.scoring_method,
                    "raw_score": edge.raw_score,
                    "status": edge.status,
                    "review": reviews.get(edge.annotation_id),
                }
                for edge in discourse
            ],
            "page": {"offset": offset, "limit": limit},
            "guardrail": (
                "All inferred links are provisional proposals. Raw similarity is not a "
                "probability, and an absent proposal is not a negative judgment."
            ),
        }

    def search_conversation_messages(
        self,
        corpus_id: str,
        conversation_id: str,
        *,
        query: str = "",
        limit: int = 100,
        before_message_id: str | None = None,
    ) -> list[dict[str, Any]]:
        snapshot = self._latest_snapshot(corpus_id)
        statement = (
            select(Message, MessageRevision, Participant)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .outerjoin(Participant, Participant.id == Message.sender_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Message.conversation_id == conversation_id,
            )
            .order_by(Message.resolved_timestamp, Message.id)
        )
        if query.strip():
            statement = statement.where(MessageRevision.text.ilike(f"%{query.strip()}%"))
        if before_message_id:
            anchor = self.session.get(Message, before_message_id)
            if anchor is None or anchor.conversation_id != conversation_id:
                raise LookupError("anchor message not found in conversation")
            statement = statement.where(Message.resolved_timestamp < anchor.resolved_timestamp)
        return [
            {
                "message_id": message.id,
                "revision_id": revision.id,
                "external_id": message.external_id,
                "sender_id": message.sender_id,
                "sender_name": sender_display_name(message, participant),
                "sent_at": message.sent_at,
                "text": revision.text,
                "text_hash": revision.text_hash,
            }
            for message, revision, participant in self.session.execute(
                statement.limit(min(max(limit, 1), 500))
            )
        ]

    def evaluate_reference(
        self,
        annotation_set_id: str,
        run_id: str,
        *,
        split: str = "development",
    ) -> dict[str, Any]:
        if split not in {"train", "development", "test"}:
            raise ValueError("reference split must be train, development, or test")
        annotation_set = self.session.get(AnnotationSet, annotation_set_id)
        if annotation_set is None:
            raise LookupError("annotation set not found")
        if annotation_set.sampling_spec.get("judgment_protocol") != "single_final_reference_v1":
            raise ValueError("annotation set is not a conversation graph reference")
        if annotation_set.status != "frozen":
            raise ValueError("conversation graph reference must be frozen before evaluation")
        if annotation_set.sampling_spec.get("split_policy_required") and (
            annotation_set.sampling_spec.get("split_policy_state") != "frozen"
        ):
            raise ValueError("conversation graph reference requires a frozen split policy")
        run = self._run(run_id)
        if run.snapshot_id != annotation_set.snapshot_id:
            raise ValueError("analysis run and reference set must use the same snapshot")
        reference_units = list(
            self.session.scalars(
                select(AnnotationUnit).where(
                    AnnotationUnit.annotation_set_id == annotation_set.id,
                    AnnotationUnit.object_type == "message",
                    AnnotationUnit.split == split,
                )
            )
        )
        if not reference_units:
            raise ValueError(f"conversation graph reference has no {split} units")
        reference_unit_ids = {unit.id for unit in reference_units}
        reference_source_ids = {unit.object_id for unit in reference_units}
        judgments = list(
            self.session.scalars(
                select(GoldTaskJudgment).where(
                    GoldTaskJudgment.annotation_set_id == annotation_set.id,
                    GoldTaskJudgment.slot == "FINAL",
                    GoldTaskJudgment.unit_id.in_(reference_unit_ids),
                )
            )
        )
        links = (
            list(
                self.session.scalars(
                    select(GoldJudgmentAnnotation).where(
                        GoldJudgmentAnnotation.judgment_id.in_([item.id for item in judgments])
                    )
                )
            )
            if judgments
            else []
        )
        annotation_by_id = (
            {
                annotation.id: annotation
                for annotation in self.session.scalars(
                    select(Annotation).where(
                        Annotation.id.in_([link.annotation_id for link in links])
                    )
                )
            }
            if links
            else {}
        )
        judgment_by_id = {judgment.id: judgment for judgment in judgments}
        gold_reply: set[tuple[str, str]] = set()
        gold_discourse: set[tuple[str, str, str]] = set()
        for link in links:
            judgment = judgment_by_id[link.judgment_id]
            annotation = annotation_by_id.get(link.annotation_id)
            if annotation is None:
                continue
            if judgment.task == "reply_target":
                targets = annotation.value.get("target_message_ids") or [
                    annotation.value.get("target_message_id")
                ]
                gold_reply.update(
                    (annotation.object_id, target_id) for target_id in targets if target_id
                )
            elif judgment.task == "discourse_relation":
                gold_discourse.add(
                    (
                        annotation.value["source_message_id"],
                        annotation.value["target_message_id"],
                        annotation.value["relation_type"],
                    )
                )
        rankings = self._reference_rankings(run.id, reference_source_ids)
        lexical_ranks = rankings[LEXICAL_METHOD]
        encoder_ranks = rankings[ENCODER_METHOD]
        candidate_policy = run.configuration.get("candidate_policy") or {}
        if candidate_policy.get("candidate_universe") == "persist_before_ranking":
            candidate_pairs = set(lexical_ranks)
            out_of_window_gold = self._out_of_window_native_gold(gold_reply, run)
            candidate_generation = self._candidate_generation_metrics(
                gold_reply,
                candidate_pairs,
                len(reference_units),
                out_of_window_gold,
            )
        else:
            candidate_generation = {
                "availability_status": "UNAVAILABLE",
                "reason": "candidate_universe_was_not_persisted_before_ranking",
                "reference_targets": len(gold_reply),
                "recall": None,
                "precision": None,
                "coverage": None,
                "out_of_window_native_targets": None,
                "out_of_window_native_hits": None,
                "out_of_window_native_misses": None,
            }
        predicted_discourse = {
            (row.source_message_id, row.target_message_id, row.relation_type)
            for row in self.session.scalars(
                select(DiscourseRelation).where(
                    DiscourseRelation.run_id == run.id,
                    DiscourseRelation.source_message_id.in_(reference_source_ids),
                )
            )
        } if reference_source_ids else set()
        statuses = Counter((judgment.task, judgment.status) for judgment in judgments)
        unknown_judgment_ids: list[str] = []
        reference_times: list[datetime] = []
        for judgment in judgments:
            submitted_at = utc(judgment.submitted_at)
            if submitted_at is None:
                unknown_judgment_ids.append(judgment.id)
                continue
            created_at = utc(judgment.created_at)
            reference_times.append(max(submitted_at, created_at or submitted_at))
        reference_times.extend(
            value
            for value in (
                *(utc(link.created_at) for link in links),
                *(utc(annotation.created_at) for annotation in annotation_by_id.values()),
            )
            if value is not None
        )
        return {
            "schema": "hetaira.conversation-graph-evaluation.v2",
            "annotation_set_id": annotation_set.id,
            "run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "reference_population": {
                "split": split,
                "units": len(reference_units),
                "split_policy_ids": annotation_set.sampling_spec.get(
                    "split_unit_policy_ids", []
                ),
                "split_policy_hashes": annotation_set.sampling_spec.get(
                    "split_unit_policy_hashes", []
                ),
                "split_limitation": annotation_set.sampling_spec.get("split_limitation"),
            },
            "candidate_policy": candidate_policy,
            "candidate_feature_policy": run.configuration.get("candidate_feature_policy"),
            "candidate_generation": candidate_generation,
            "reply_ranking": {
                LEXICAL_METHOD: self._ranking_metrics(
                    gold_reply, lexical_ranks, len(reference_units)
                ),
                ENCODER_METHOD: self._ranking_metrics(
                    gold_reply, encoder_ranks, len(reference_units)
                ),
                "top1_disagreement": self._top1_disagreement(
                    lexical_ranks, encoder_ranks
                ),
            },
            "discourse": self._set_metrics(gold_discourse, predicted_discourse),
            "reference_judgments": {
                "units": len(reference_units),
                "evaluated_source_messages": len(reference_source_ids),
                "reply_target_absent": statuses[("reply_target", "ABSENT")],
                "reply_target_abstain": statuses[("reply_target", "ABSTAIN")],
                "discourse_absent": statuses[("discourse_relation", "ABSENT")],
                "discourse_abstain": statuses[("discourse_relation", "ABSTAIN")],
            },
            "calibration": {
                "ece": None,
                "brier": None,
                "reason": "no calibrated probabilistic task model",
            },
            "reference_availability": {
                "availability_status": "KNOWN" if not unknown_judgment_ids else "UNKNOWN",
                "max_input_available_at": (
                    max(reference_times).isoformat()
                    if reference_times and not unknown_judgment_ids
                    else None
                ),
                "unknown_judgment_ids": unknown_judgment_ids,
                "computed_at": datetime.now(UTC).isoformat(),
                "predictive_eligible": False,
                "reason": "human_reference_is_evaluation_evidence_not_historical_model_input",
            },
            "status": "single_human_provisional",
        }

    def _reference_rankings(
        self,
        run_id: str,
        source_ids: set[str],
    ) -> dict[str, dict[tuple[str, str], int]]:
        rankings: dict[str, dict[tuple[str, str], int]] = {
            LEXICAL_METHOD: {},
            ENCODER_METHOD: {},
        }
        if not source_ids:
            return rankings
        annotations = self.session.scalars(
            select(Annotation).where(
                Annotation.run_id == run_id,
                Annotation.kind == "responds_to_candidates",
                Annotation.object_id.in_(source_ids),
            )
        )
        for annotation in annotations:
            method = annotation.value.get("method")
            if method not in rankings:
                continue
            source_id = str(annotation.value.get("source_message_id") or annotation.object_id)
            for alternative in annotation.alternatives:
                value = alternative.get("value", {})
                target_id = value.get("target_message_id")
                rank = value.get("rank")
                if not target_id or not rank:
                    continue
                rankings[method][(source_id, str(target_id))] = int(rank)
        return rankings

    def _out_of_window_native_gold(
        self,
        gold: set[tuple[str, str]],
        run: AnalysisRun,
    ) -> set[tuple[str, str]]:
        if not gold:
            return set()
        message_ids = {message_id for pair in gold for message_id in pair}
        messages = {
            message.id: message
            for message in self.session.scalars(
                select(Message).where(Message.id.in_(message_ids))
            )
        }
        gap = timedelta(hours=int(run.configuration["gap_hours"]))
        return {
            pair
            for pair in gold
            if (source := messages.get(pair[0])) is not None
            and (target := messages.get(pair[1])) is not None
            and source.conversation_id == target.conversation_id
            and source.reply_to_external_id == target.external_id
            and target.resolved_timestamp < source.resolved_timestamp - gap
        }

    @staticmethod
    def _candidate_generation_metrics(
        gold: set[tuple[str, str]],
        candidates: set[tuple[str, str]],
        unit_count: int,
        out_of_window_gold: set[tuple[str, str]],
    ) -> dict[str, Any]:
        hits = candidates & gold
        candidate_sources = {source_id for source_id, _target_id in candidates}
        out_of_window_hits = out_of_window_gold & candidates
        return {
            "availability_status": "AVAILABLE",
            "reference_targets": len(gold),
            "generated_pairs": len(candidates),
            "hits": len(hits),
            "recall": len(hits) / len(gold) if gold else None,
            "precision": len(hits) / len(candidates) if candidates else None,
            "coverage": len(candidate_sources) / unit_count if unit_count else None,
            "out_of_window_native_targets": len(out_of_window_gold),
            "out_of_window_native_hits": len(out_of_window_hits),
            "out_of_window_native_misses": len(out_of_window_gold - candidates),
        }

    @staticmethod
    def _ranking_metrics(
        gold: set[tuple[str, str]],
        rank_by_pair: dict[tuple[str, str], int],
        unit_count: int,
    ) -> dict[str, Any]:
        hits = [rank_by_pair[pair] for pair in gold if pair in rank_by_pair]
        sources = {source_id for source_id, _target_id in rank_by_pair}
        predicted_pairs = set(rank_by_pair)
        max_rank = max((rank for rank in rank_by_pair.values() if rank), default=0)
        rank_tradeoff = []
        for cutoff in range(1, max_rank + 1):
            predicted_at_k = {
                pair for pair, rank in rank_by_pair.items() if rank and rank <= cutoff
            }
            true_positive = len(predicted_at_k & gold)
            rank_tradeoff.append(
                {
                    "k": cutoff,
                    "predicted_pairs": len(predicted_at_k),
                    "true_positive": true_positive,
                    "precision": (
                        true_positive / len(predicted_at_k) if predicted_at_k else None
                    ),
                    "recall": true_positive / len(gold) if gold else None,
                }
            )
        return {
            "reference_targets": len(gold),
            "hits": len(hits),
            "full_ranking_recall": len(hits) / len(gold) if gold else None,
            "full_ranking_precision": (
                len(predicted_pairs & gold) / len(predicted_pairs) if predicted_pairs else None
            ),
            "mean_reciprocal_rank": (
                sum(1 / rank for rank in hits if rank) / len(gold) if gold else None
            ),
            "coverage": len(sources) / unit_count if unit_count else None,
            "rank_tradeoff": rank_tradeoff,
        }

    @staticmethod
    def _top1_disagreement(
        left: dict[tuple[str, str], int],
        right: dict[tuple[str, str], int],
    ) -> dict[str, Any]:
        left_top = {source: target for (source, target), rank in left.items() if rank == 1}
        right_top = {source: target for (source, target), rank in right.items() if rank == 1}
        common = set(left_top) & set(right_top)
        disagreements = sum(left_top[source] != right_top[source] for source in common)
        return {
            "comparable_sources": len(common),
            "disagreements": disagreements,
            "rate": disagreements / len(common) if common else None,
        }

    @staticmethod
    def _set_metrics(gold: set[Any], predicted: set[Any]) -> dict[str, Any]:
        summary = ConversationGraphService._basic_set_metrics(gold, predicted)
        labels = sorted({item[2] for item in gold | predicted})
        return {
            **summary,
            "by_label": {
                label: ConversationGraphService._basic_set_metrics(
                    {item for item in gold if item[2] == label},
                    {item for item in predicted if item[2] == label},
                )
                for label in labels
            },
        }

    @staticmethod
    def _basic_set_metrics(gold: set[Any], predicted: set[Any]) -> dict[str, Any]:
        true_positive = len(gold & predicted)
        precision = true_positive / len(predicted) if predicted else None
        recall = true_positive / len(gold) if gold else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None and precision + recall
            else None
        )
        return {
            "reference_relations": len(gold),
            "predicted_relations": len(predicted),
            "true_positive": true_positive,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }

    def _run_baseline(self, run: AnalysisRun) -> None:
        tasks = self._tasks(run.id)
        candidate_task = tasks["candidate_generation"]
        lexical_task = tasks["lexical_scoring"]
        discourse_task = tasks["discourse_proposals"]
        if all(
            task.status == "completed" for task in (candidate_task, lexical_task, discourse_task)
        ):
            return
        for task in (candidate_task, lexical_task, discourse_task):
            task.status = "running"
            task.error = None
        self.session.commit()
        checkpoint = candidate_task.checkpoint or {}
        snapshot = self._snapshot(run.snapshot_id)
        scan = restore_snapshot_scan(snapshot, checkpoint)
        cursor = scan.cursor
        processed = scan.processed
        diagnostics = Counter(checkpoint.get("diagnostics", {}))
        history = deque(
            self._hydrate_checkpoint_rows(
                snapshot.corpus_id,
                snapshot.id,
                [MessageRow.from_checkpoint(value) for value in checkpoint.get("history", [])],
            ),
            maxlen=int(run.configuration["candidate_limit"]),
        )
        pending_history = self._hydrate_checkpoint_rows(
            snapshot.corpus_id,
            snapshot.id,
            [MessageRow.from_checkpoint(value) for value in checkpoint.get("pending_history", [])],
        )
        directional_reply_counts = Counter(
            {
                (item["source_sender_id"], item["target_sender_id"]): int(item["count"])
                for item in checkpoint.get("directional_reply_counts", [])
            }
        )
        outbound_reply_counts = Counter(
            {key: int(value) for key, value in checkpoint.get("outbound_reply_counts", {}).items()}
        )
        pending_directional_updates = [
            (item["source_sender_id"], item["target_sender_id"])
            for item in checkpoint.get("pending_directional_updates", [])
        ]
        pending_event_timestamp = (
            datetime.fromisoformat(checkpoint["pending_event_timestamp"])
            if checkpoint.get("pending_event_timestamp")
            else None
        )
        active_conversation_id = checkpoint.get("active_conversation_id")
        next_sequence_index = int(checkpoint.get("next_sequence_index", 0))
        participant_names = {
            participant.id: participant.display_name
            for participant in self.session.scalars(
                select(Participant).where(Participant.corpus_id == snapshot.corpus_id)
            )
        }
        linguistic_cache: dict[str, dict[str, Any]] = {}
        dialogue_act_cache: dict[str, set[str]] = {}
        payload_storage = ImmutablePayloadStorage(self.session, self.settings.object_store)
        total = (
            self.session.scalar(
                select(func.count(SnapshotMessageRevision.id)).where(
                    SnapshotMessageRevision.snapshot_id == run.snapshot_id
                )
            )
            or 0
        )
        batch_size = int(run.configuration["batch_size"])
        watchdog = self._budget_watchdog(run)
        sequence_by_message: dict[str, int] = {}
        if active_conversation_id:
            sequence_by_message = conversation_sequence_map(
                self.session,
                corpus_id=snapshot.corpus_id,
                snapshot_id=snapshot.id,
                conversation_id=active_conversation_id,
            )
        if cursor is not None:
            tail_ids = self._order_a_tail_message_ids(snapshot.id, snapshot.corpus_id, cursor)
            if tail_ids:
                delete_uncheckpointed_run_tail(
                    self.session, run.id, source_message_ids=tail_ids
                )
                self.session.flush()
        while processed < total:
            if self._is_cancelled(run.id):
                return
            rows = self._rows(snapshot.corpus_id, run.snapshot_id, cursor, batch_size)
            if not rows:
                break
            explicit_of = self._explicit_targets_for_batch(
                snapshot.corpus_id,
                run.snapshot_id,
                rows,
            )
            annotation_rows: list[dict[str, Any]] = []
            response_rows: list[dict[str, Any]] = []
            discourse_rows: list[dict[str, Any]] = []
            derivation_rows: list[dict[str, Any]] = []
            for row in rows:
                if active_conversation_id != row.conversation_id:
                    history.clear()
                    pending_history = []
                    directional_reply_counts.clear()
                    outbound_reply_counts.clear()
                    pending_directional_updates = []
                    pending_event_timestamp = None
                    active_conversation_id = row.conversation_id
                    next_sequence_index = 0
                    sequence_by_message = {}
                elif pending_event_timestamp is not None and pending_event_timestamp != row.sent_at:
                    if pending_history:
                        history.extend(pending_history)
                    pending_history = []
                    for source_sender_id, target_sender_id in pending_directional_updates:
                        directional_reply_counts[(source_sender_id, target_sender_id)] += 1
                        outbound_reply_counts[source_sender_id] += 1
                    pending_directional_updates = []
                    pending_event_timestamp = None
                row = replace(row, sequence_index=next_sequence_index)
                sequence_by_message[row.message_id] = next_sequence_index
                next_sequence_index += 1
                pending_event_timestamp = row.sent_at
                horizon = row.sent_at - timedelta(hours=int(run.configuration["gap_hours"]))
                while history and history[0].sent_at < horizon:
                    history.popleft()
                candidates = [item for item in history if item.sent_at < row.sent_at]
                explicit = explicit_of.get(row.message_id)
                if explicit is not None:
                    sequence_index = sequence_by_message.get(explicit.message_id)
                    if sequence_index is None:
                        rebuilt = conversation_sequence_map(
                            self.session,
                            corpus_id=snapshot.corpus_id,
                            snapshot_id=snapshot.id,
                            conversation_id=explicit.conversation_id,
                        )
                        sequence_by_message.update(rebuilt)
                        sequence_index = rebuilt.get(explicit.message_id)
                    explicit = replace(explicit, sequence_index=sequence_index)
                if not row.text.strip():
                    diagnostics["empty_source_messages"] += 1
                if row.reply_to_external_id and explicit is None:
                    diagnostics["missing_explicit_targets"] += 1
                if explicit is not None and explicit.sent_at < horizon:
                    diagnostics["explicit_targets_outside_horizon"] += 1
                if explicit is not None and explicit.sent_at >= row.sent_at:
                    diagnostics["non_prior_explicit_targets"] += 1
                if (
                    explicit is not None
                    and explicit.sent_at < row.sent_at
                    and row.sender_id is not None
                    and explicit.sender_id is not None
                ):
                    pending_directional_updates.append((row.sender_id, explicit.sender_id))
                if not row.text.strip():
                    continue
                if explicit is not None and explicit.sent_at < row.sent_at and all(
                    item.message_id != explicit.message_id for item in candidates
                ):
                    candidates.append(explicit)
                ranked_universe = self._rank(row, candidates)
                ranked_universe = [
                    replace(
                        candidate,
                        features=self._candidate_feature_bundle(
                            run,
                            row,
                            candidate,
                            participant_names=participant_names,
                            directional_reply_counts=directional_reply_counts,
                            outbound_reply_counts=outbound_reply_counts,
                            linguistic_cache=linguistic_cache,
                            dialogue_act_cache=dialogue_act_cache,
                            payload_storage=payload_storage,
                        ),
                    )
                    for candidate in ranked_universe
                ]
                ranked = self._select_ranked(
                    ranked_universe,
                    int(run.configuration["result_limit"]),
                )
                if ranked_universe:
                    watchdog.add_result_bytes(
                        self._persist_response_candidates(
                            run,
                            row,
                            ranked_universe,
                            ranked,
                            LEXICAL_METHOD,
                            annotation_rows=annotation_rows,
                            response_rows=response_rows,
                            derivation_rows=derivation_rows,
                        )
                    )
                if ranked:
                    watchdog.add_result_bytes(
                        self._persist_discourse(
                            run,
                            row,
                            ranked,
                            annotation_rows=annotation_rows,
                            discourse_rows=discourse_rows,
                            derivation_rows=derivation_rows,
                        )
                    )
                if row.text.strip():
                    pending_history.append(row)
            if annotation_rows:
                bulk_insert_chunks(self.session, Annotation, annotation_rows)
            if response_rows:
                bulk_insert_chunks(self.session, ResponseRelation, response_rows)
            if discourse_rows:
                bulk_insert_chunks(self.session, DiscourseRelation, discourse_rows)
            if derivation_rows:
                bulk_insert_chunks(self.session, DerivationEdge, derivation_rows)
            cursor = SnapshotCursor.from_values(
                conversation_id=rows[-1].conversation_id,
                resolved_timestamp=rows[-1].sent_at,
                message_id=rows[-1].message_id,
            )
            processed += len(rows)
            progress = processed / total if total else 1
            candidate_task.checkpoint = {
                **snapshot_scan_checkpoint(snapshot, cursor=cursor, processed=processed),
                "history": [item.compact_checkpoint() for item in history],
                "pending_history": [item.compact_checkpoint() for item in pending_history],
                "candidate_limit": run.configuration["candidate_limit"],
                "diagnostics": dict(diagnostics),
                "active_conversation_id": active_conversation_id,
                "next_sequence_index": next_sequence_index,
                "directional_reply_counts": [
                    {
                        "source_sender_id": source_sender_id,
                        "target_sender_id": target_sender_id,
                        "count": count,
                    }
                    for (source_sender_id, target_sender_id), count in sorted(
                        directional_reply_counts.items()
                    )
                ],
                "outbound_reply_counts": dict(outbound_reply_counts),
                "pending_directional_updates": [
                    {
                        "source_sender_id": source_sender_id,
                        "target_sender_id": target_sender_id,
                    }
                    for source_sender_id, target_sender_id in pending_directional_updates
                ],
                "pending_event_timestamp": (
                    pending_event_timestamp.isoformat()
                    if pending_event_timestamp is not None
                    else None
                ),
            }
            for task in (candidate_task, lexical_task, discourse_task):
                task.progress = progress
            run.progress = progress * 0.8
            # Checkpoint bytes are resume state, not analysis results. Counting the
            # full serialized checkpoint on every batch double-counts and can trip
            # result_bytes even when persisted annotations stay within budget.
            budget = watchdog.check()
            candidate_task.checkpoint = {
                **candidate_task.checkpoint,
                "budget": budget,
            }
            self.session.commit()
        for task in (candidate_task, lexical_task, discourse_task):
            task.status = "completed"
            task.progress = 1
        self.session.commit()

    def _run_encoder(self, run: AnalysisRun) -> None:
        task = self._tasks(run.id)["encoder_challenger"]
        if task.status in {"completed", "unavailable", "disabled"}:
            return
        if not run.configuration.get("include_encoder"):
            task.status = "disabled"
            task.progress = 1
            self.session.commit()
            return
        base_url = self.settings.local_embedding_base_url
        if not base_url:
            task.status = "unavailable"
            task.progress = 1
            task.error = "PROMETHEUS_LOCAL_EMBEDDING_BASE_URL is not configured"
            self.session.commit()
            return
        if self.settings.local_embedding_revision == "unversioned":
            task.status = "unavailable"
            task.progress = 1
            task.error = "PROMETHEUS_LOCAL_EMBEDDING_REVISION must pin the model artifact"
            self.session.commit()
            return
        task.status = "running"
        self.session.commit()
        adapter = LocalOpenAICompatibleEmbeddingAdapter(
            base_url=base_url,
            model=self.settings.local_embedding_model,
            model_revision=self.settings.local_embedding_revision,
        )
        registry = TaskCapabilityRegistry()
        registry.register("conversation_graph_embeddings", minimum_context=1024)
        router = ModelRouter(self.session, registry)
        producer_hash = hashlib.sha256(
            (
                f"{adapter.model}:{adapter.model_revision}:query-prefix:mean-normalized:"
                f"{ENCODER_FEATURE_PRODUCER_VERSION}"
            ).encode()
        ).hexdigest()
        completed = int((task.checkpoint or {}).get("groups_completed", 0))
        last_source_id = (task.checkpoint or {}).get("last_source_message_id")
        total_groups = (
            self.session.scalar(
                select(func.count(func.distinct(ResponseRelation.source_message_id))).where(
                    ResponseRelation.run_id == run.id,
                    ResponseRelation.scoring_method == LEXICAL_METHOD,
                )
            )
            or 0
        )
        if total_groups == 0:
            task.status = "unavailable"
            task.progress = 1
            task.error = "no_candidate_messages_to_embed"
            self.session.commit()
            return
        while True:
            source_statement = (
                select(ResponseRelation.source_message_id)
                .where(
                    ResponseRelation.run_id == run.id,
                    ResponseRelation.scoring_method == LEXICAL_METHOD,
                )
                .distinct()
                .order_by(ResponseRelation.source_message_id)
                .limit(int(run.configuration["batch_size"]))
            )
            if last_source_id:
                source_statement = source_statement.where(
                    ResponseRelation.source_message_id > last_source_id
                )
            source_ids = list(self.session.scalars(source_statement))
            if not source_ids:
                break
            for source_id in source_ids:
                if self._is_cancelled(run.id):
                    return
                lexical_relation = self.session.scalar(
                    select(ResponseRelation)
                    .where(
                        ResponseRelation.run_id == run.id,
                        ResponseRelation.scoring_method == LEXICAL_METHOD,
                        ResponseRelation.source_message_id == source_id,
                    )
                    .order_by(ResponseRelation.rank)
                    .limit(1)
                )
                if lexical_relation is None or lexical_relation.annotation_id is None:
                    raise RuntimeError("lexical candidate universe annotation is missing")
                candidate_annotation = self.session.get(
                    Annotation,
                    lexical_relation.annotation_id,
                )
                if (
                    candidate_annotation is None
                    or candidate_annotation.value.get("method") != LEXICAL_METHOD
                ):
                    raise RuntimeError("lexical candidate universe annotation is invalid")
                completed += 1
                last_source_id = source_id
                self._encode_group(
                    run,
                    task,
                    candidate_annotation,
                    router,
                    adapter,
                    producer_hash,
                    completed,
                    total_groups,
                )
        task.status = "completed"
        task.progress = 1
        encoder_configuration = run.configuration["encoder"]
        feature_configuration = {
            **encoder_configuration,
            "feature_producer_version": ENCODER_FEATURE_PRODUCER_VERSION,
            "storage_dtype": "float32",
        }
        FeatureDependencyRegistry(self.session).commit_feature_set(
            snapshot_id=run.snapshot_id,
            run_id=run.id,
            feature_type="sentence_embedding",
            producer=f"{encoder_configuration['provider']}:{encoder_configuration['model']}",
            model_revision=encoder_configuration["model_revision"],
            producer_hash=producer_hash,
            configuration=feature_configuration,
            normalization="provider_declared_l2_unverified",
            dtype="float32",
            language_routing={"policy": "all_candidate_messages", "language": "multilingual"},
            fit_population={"kind": "pretrained_encoder", "fitted_on_snapshot": False},
        )
        self.session.commit()

    def _encode_group(
        self,
        run: AnalysisRun,
        task: AnalysisTask,
        candidate_annotation: Annotation,
        router: ModelRouter,
        adapter: LocalOpenAICompatibleEmbeddingAdapter,
        producer_hash: str,
        completed: int,
        total_groups: int,
    ) -> None:
        source_message_id = str(candidate_annotation.value["source_message_id"])
        source_revision_id = str(candidate_annotation.value["source_revision_id"])
        candidate_values = [
            item.get("value", {})
            for item in candidate_annotation.alternatives
            if item.get("value", {}).get("target_message_id")
            and item.get("value", {}).get("target_revision_id")
        ]
        revision_ids = [source_revision_id] + [
            str(item["target_revision_id"]) for item in candidate_values
        ]
        revisions = {
            revision.id: revision
            for revision in self.session.scalars(
                select(MessageRevision).where(MessageRevision.id.in_(revision_ids))
            )
        }
        ordered = [revisions[item] for item in revision_ids if item in revisions]
        if len(ordered) != len(revision_ids):
            raise RuntimeError("candidate revision disappeared during encoder analysis")
        vectors = self._cached_or_embed(router, adapter, run, ordered, producer_hash)
        source_vector = vectors[ordered[0].id]
        ranked = sorted(
            (
                (
                    candidate,
                    self._vector_cosine(
                        source_vector,
                        vectors[str(candidate["target_revision_id"])],
                    ),
                )
                for candidate in candidate_values
            ),
            key=lambda item: (
                -item[1],
                int(item[0].get("rank") or 0),
                str(item[0]["target_message_id"]),
            ),
        )
        ranked_with_rank = [
            (rank, candidate, score)
            for rank, (candidate, score) in enumerate(ranked, start=1)
        ]
        selected = ranked_with_rank[: int(run.configuration["result_limit"])]
        explicit = next(
            (item for item in ranked_with_rank if item[1].get("source_native")),
            None,
        )
        if explicit is not None and explicit not in selected:
            selected = [
                *selected[: max(0, int(run.configuration["result_limit"]) - 1)],
                explicit,
            ]
        source_revision = revisions[source_revision_id]
        annotation = Annotation(
            id=new_id(),
            snapshot_id=run.snapshot_id,
            run_id=run.id,
            object_type="message_pair_ranking",
            object_id=source_message_id,
            kind="responds_to_candidates",
            value={
                "relation_type": "RESPONDS_TO",
                "method": ENCODER_METHOD,
                "source_message_id": source_message_id,
                "source_revision_id": source_revision_id,
                "score_semantics": "uncalibrated_similarity",
                "candidate_policy_version": CANDIDATE_POLICY_VERSION,
                "candidate_universe_size": len(candidate_values),
                "ranked_result_limit": int(run.configuration["result_limit"]),
                "accepted_edge": False,
            },
            evidence=[self._evidence(source_message_id, source_revision)]
            + [
                self._evidence(
                    str(candidate["target_message_id"]),
                    revisions[str(candidate["target_revision_id"])],
                )
                for candidate in candidate_values
            ],
            status="provisional",
            raw_confidence=None,
            calibrated_confidence=None,
            alternatives=[
                {
                    "value": {
                        "target_message_id": candidate["target_message_id"],
                        "target_revision_id": candidate["target_revision_id"],
                        "raw_score": score,
                        "rank": rank,
                        "source_native": bool(candidate.get("source_native")),
                        "candidate_origin": candidate.get("candidate_origin"),
                        "target_evidence": self._evidence(
                            str(candidate["target_message_id"]),
                            revisions[str(candidate["target_revision_id"])],
                        ),
                    }
                }
                for rank, candidate, score in ranked_with_rank
            ],
            provenance=self._provenance(
                run,
                ENCODER_METHOD,
                model=adapter.model,
                model_revision=adapter.model_revision,
            ),
        )
        self.session.add(annotation)
        self.session.add_all(
            DerivationEdge(
                id=new_id(),
                source_type="message_revision",
                source_id=revision_id,
                target_type="annotation",
                target_id=annotation.id,
                relation=(
                    "PROPOSES_RESPONSE_CANDIDATES"
                    if revision_id == source_revision_id
                    else "USES_CANDIDATE_TARGET"
                ),
                run_id=run.id,
            )
            for revision_id in revision_ids
        )
        for rank, candidate, score in selected:
            self.session.add(
                ResponseRelation(
                    id=new_id(),
                    snapshot_id=run.snapshot_id,
                    run_id=run.id,
                    source_message_id=source_message_id,
                    target_message_id=str(candidate["target_message_id"]),
                    source_revision_id=source_revision_id,
                    target_revision_id=str(candidate["target_revision_id"]),
                    relation_type="RESPONDS_TO",
                    annotation_id=annotation.id,
                    confidence=score,
                    explicit=False,
                    scoring_method=ENCODER_METHOD,
                    rank=rank,
                    status="provisional",
                )
            )
        task.checkpoint = {
            "groups_completed": completed,
            "groups_total": total_groups,
            "last_source_message_id": source_message_id,
        }
        task.progress = completed / total_groups if total_groups else 1
        run.progress = 0.8 + task.progress * 0.2
        self.session.commit()

    def _cached_or_embed(
        self,
        router: ModelRouter,
        adapter: LocalOpenAICompatibleEmbeddingAdapter,
        run: AnalysisRun,
        revisions: list[MessageRevision],
        producer_hash: str,
    ) -> dict[str, list[float]]:
        storage = ImmutablePayloadStorage(self.session, self.settings.object_store)
        existing = {
            feature.revision_id: feature
            for feature in self.session.scalars(
                select(MessageFeature)
                .join(AnalysisRun, AnalysisRun.id == MessageFeature.run_id)
                .where(
                    MessageFeature.snapshot_id == run.snapshot_id,
                    MessageFeature.revision_id.in_([item.id for item in revisions]),
                    MessageFeature.feature_type == "sentence_embedding",
                    MessageFeature.producer_hash == producer_hash,
                    or_(AnalysisRun.status == "completed", AnalysisRun.id == run.id),
                )
            )
        }
        missing = [item for item in revisions if item.id not in existing]
        if missing:
            result = router.embed(
                corpus_id=self._snapshot(run.snapshot_id).corpus_id,
                run_id=run.id,
                task="conversation_graph_embeddings",
                adapter=adapter,
                items=[
                    EvidenceItem(evidence_id=item.id, text=f"query: {item.text}")
                    for item in missing
                ],
                policy=ModelPolicy(
                    privacy_policy=PrivacyPolicy.LOCAL_ONLY,
                    max_cost=0,
                    max_input_tokens=8192,
                    preferred_language="ru",
                    redact_pii=False,
                ),
                reason="local uncalibrated conversation-graph similarity",
            )
            message_ids = {
                revision_id: message_id
                for revision_id, message_id in self.session.execute(
                    select(MessageRevision.id, MessageRevision.message_id).where(
                        MessageRevision.id.in_([item.id for item in missing])
                    )
                )
            }
            computed_at = datetime.now(UTC)
            chunk = storage.write_dense_chunk(
                snapshot_id=run.snapshot_id,
                run_id=run.id,
                payload_kind="sentence_embedding",
                revision_ids=[revision.id for revision in missing],
                vectors=result.vectors,
            )
            for index, (revision, vector) in enumerate(zip(missing, result.vectors, strict=True)):
                source_availability = revision_availability(self.session, revision.id)
                availability_status, available_at = feature_available_at(
                    input_status=source_availability.status,
                    input_available_at=source_availability.evidence_available_at,
                    fit_status=NOT_APPLICABLE,
                    fit_available_at=None,
                )
                feature = MessageFeature(
                    id=new_id(),
                    snapshot_id=run.snapshot_id,
                    run_id=run.id,
                    message_id=message_ids[revision.id],
                    revision_id=revision.id,
                    feature_type="sentence_embedding",
                    producer_hash=producer_hash,
                    dimensions=len(vector),
                    values=[],
                    payload_chunk_id=chunk.id,
                    payload_row_index=index,
                    truncated=result.truncated[index] if result.truncated else False,
                    event_at=source_availability.event_at,
                    input_available_at=source_availability.evidence_available_at,
                    input_availability_status=source_availability.status,
                    fit_available_at=None,
                    fit_availability_status=NOT_APPLICABLE,
                    available_at=available_at,
                    availability_status=availability_status,
                    support_start_at=source_availability.event_at,
                    support_end_at=source_availability.event_at,
                    computed_at=computed_at,
                    availability_provenance={
                        "input": source_availability.provenance,
                        "fit": {
                            "status": NOT_APPLICABLE,
                            "basis": "pretrained_encoder_not_fit_on_snapshot",
                        },
                    },
                )
                self.session.add(feature)
                existing[revision.id] = feature
            self.session.flush()
        return storage.read_feature_vectors(existing.values())

    def _persist_response_candidates(
        self,
        run: AnalysisRun,
        source: MessageRow,
        candidate_universe: list[RankedCandidate],
        ranked: list[RankedCandidate],
        method: str,
        *,
        annotation_rows: list[dict[str, Any]],
        response_rows: list[dict[str, Any]],
        derivation_rows: list[dict[str, Any]],
    ) -> int:
        created_at = datetime.now(UTC)
        annotation_id = new_id()
        value = {
            "relation_type": "RESPONDS_TO",
            "method": method,
            "source_message_id": source.message_id,
            "source_revision_id": source.revision_id,
            "score_semantics": "uncalibrated_similarity",
            "candidate_policy_version": CANDIDATE_POLICY_VERSION,
            "feature_policy_version": CANDIDATE_FEATURE_POLICY_VERSION,
            "feature_role": "challenger_features_only",
            "candidate_universe_size": len(candidate_universe),
            "ranked_result_limit": int(run.configuration["result_limit"]),
            "accepted_edge": False,
        }
        evidence = [self._row_evidence(source)] + [
            self._row_evidence(candidate.row) for candidate in candidate_universe
        ]
        alternatives = [
            {
                "value": {
                    "target_message_id": candidate.row.message_id,
                    "target_revision_id": candidate.row.revision_id,
                    "raw_score": candidate.score,
                    "rank": rank,
                    "source_native": candidate.source_native,
                    "candidate_origin": (
                        "source_native_out_of_window"
                        if candidate.source_native
                        and candidate.row.sent_at
                        < source.sent_at - timedelta(hours=int(run.configuration["gap_hours"]))
                        else "bounded_history"
                    ),
                    "candidate_features": candidate.features,
                    "proposal_eligible": self._proposal_eligibility(
                        source.reply_to_external_id,
                        candidate.row.external_id,
                        rank,
                        candidate.score,
                    )[0],
                    "eligibility_reasons": self._proposal_eligibility(
                        source.reply_to_external_id,
                        candidate.row.external_id,
                        rank,
                        candidate.score,
                    )[1],
                    "target_evidence": self._row_evidence(candidate.row),
                }
            }
            for rank, candidate in enumerate(candidate_universe, start=1)
        ]
        annotation_rows.append(
            {
                "id": annotation_id,
                "snapshot_id": run.snapshot_id,
                "run_id": run.id,
                "object_type": "message_pair_ranking",
                "object_id": source.message_id,
                "kind": "responds_to_candidates",
                "value": value,
                "evidence": evidence,
                "status": "provisional",
                "raw_confidence": None,
                "calibrated_confidence": None,
                "alternatives": alternatives,
                "provenance": self._provenance(run, method),
                "superseded_by": None,
                "payload_chunk_id": None,
                "payload_row_index": None,
                "created_at": created_at,
            }
        )
        rank_by_target = {
            candidate.row.message_id: rank
            for rank, candidate in enumerate(candidate_universe, start=1)
        }
        response_rows.extend(
            {
                "id": new_id(),
                "snapshot_id": run.snapshot_id,
                "run_id": run.id,
                "source_message_id": source.message_id,
                "target_message_id": candidate.row.message_id,
                "source_revision_id": source.revision_id,
                "target_revision_id": candidate.row.revision_id,
                "relation_type": "RESPONDS_TO",
                "annotation_id": annotation_id,
                "confidence": candidate.score,
                "explicit": False,
                "scoring_method": method,
                "rank": rank_by_target[candidate.row.message_id],
                "status": "provisional",
                "created_at": created_at,
            }
            for candidate in ranked
        )
        derivation_rows.extend(
            self._derive_rows(
                source,
                annotation_id,
                run.id,
                "PROPOSES_RESPONSE_CANDIDATES",
                targets=[candidate.row for candidate in candidate_universe],
                created_at=created_at,
            )
        )
        return _json_result_bytes(
            {
                "value": value,
                "evidence": evidence,
                "alternatives": alternatives,
            }
        )

    def _persist_discourse(
        self,
        run: AnalysisRun,
        source: MessageRow,
        ranked: list[RankedCandidate],
        *,
        annotation_rows: list[dict[str, Any]],
        discourse_rows: list[dict[str, Any]],
        derivation_rows: list[dict[str, Any]],
    ) -> int:
        persisted_bytes = 0
        created_at = datetime.now(UTC)
        for rank, candidate in enumerate(ranked, start=1):
            eligible, eligibility_reasons = self._proposal_eligibility(
                source.reply_to_external_id,
                candidate.row.external_id,
                rank,
                candidate.score,
            )
            if not eligible:
                continue
            for proposal in self._discourse_proposals(source, candidate.row, candidate.score):
                relation_type = proposal["relation_type"]
                annotation_id = new_id()
                value = {
                    "relation_type": relation_type,
                    "source_message_id": source.message_id,
                    "target_message_id": candidate.row.message_id,
                    "method": ANALYSIS_VERSION,
                    "accepted_edge": False,
                    "eligibility_reasons": eligibility_reasons,
                    "structural_basis": proposal["structural_basis"],
                    "context_evidence": [
                        self._row_evidence(source),
                        self._row_evidence(candidate.row),
                    ],
                }
                annotation_rows.append(
                    {
                        "id": annotation_id,
                        "snapshot_id": run.snapshot_id,
                        "run_id": run.id,
                        "object_type": "message_pair",
                        "object_id": source.message_id,
                        "kind": "discourse_relation",
                        "value": value,
                        "evidence": proposal["evidence"],
                        "status": "provisional",
                        "raw_confidence": None,
                        "calibrated_confidence": None,
                        "alternatives": [],
                        "provenance": self._provenance(run, ANALYSIS_VERSION),
                        "superseded_by": None,
                        "payload_chunk_id": None,
                        "payload_row_index": None,
                        "created_at": created_at,
                    }
                )
                discourse_rows.append(
                    {
                        "id": new_id(),
                        "snapshot_id": run.snapshot_id,
                        "run_id": run.id,
                        "source_message_id": source.message_id,
                        "target_message_id": candidate.row.message_id,
                        "source_revision_id": source.revision_id,
                        "target_revision_id": candidate.row.revision_id,
                        "relation_type": relation_type,
                        "annotation_id": annotation_id,
                        "scoring_method": ANALYSIS_VERSION,
                        "raw_score": candidate.score,
                        "status": "provisional",
                        "created_at": created_at,
                    }
                )
                derivation_rows.extend(
                    self._derive_rows(
                        source,
                        annotation_id,
                        run.id,
                        "PROPOSES_DISCOURSE_RELATION",
                        targets=[candidate.row],
                        created_at=created_at,
                    )
                )
                persisted_bytes += _json_result_bytes(
                    {"value": value, "evidence": proposal["evidence"]}
                )
        return persisted_bytes

    @staticmethod
    def _rank(source: MessageRow, candidates: list[MessageRow]) -> list[RankedCandidate]:
        source_terms = ConversationGraphService._term_counts(source.text)
        ranked = [
            RankedCandidate(
                row=candidate,
                score=ConversationGraphService._sparse_cosine(
                    source_terms, ConversationGraphService._term_counts(candidate.text)
                ),
                source_native=candidate.external_id == source.reply_to_external_id,
            )
            for candidate in candidates
            if candidate.text.strip() and candidate.message_id != source.message_id
        ]
        ranked.sort(
            key=lambda item: (-item.score, -item.row.sent_at.timestamp(), item.row.message_id)
        )
        return ranked

    @staticmethod
    def _select_ranked(
        ranked: list[RankedCandidate], result_limit: int
    ) -> list[RankedCandidate]:
        selected = ranked[:result_limit]
        explicit = next((item for item in ranked if item.source_native), None)
        if explicit is not None and explicit not in selected:
            selected = [*selected[: max(0, result_limit - 1)], explicit]
        return selected

    def _candidate_feature_bundle(
        self,
        run: AnalysisRun,
        source: MessageRow,
        candidate: RankedCandidate,
        *,
        participant_names: dict[str, str],
        directional_reply_counts: Counter[tuple[str, str]],
        outbound_reply_counts: Counter[str],
        linguistic_cache: dict[str, dict[str, Any]],
        dialogue_act_cache: dict[str, set[str]],
        payload_storage: ImmutablePayloadStorage,
    ) -> dict[str, Any]:
        target = candidate.row
        common_provenance = {
            "policy_version": CANDIDATE_FEATURE_POLICY_VERSION,
            "analysis_version": ANALYSIS_VERSION,
            "source_revision_id": source.revision_id,
            "target_revision_id": target.revision_id,
        }

        def available(value: Any, producer: str, **extra: Any) -> dict[str, Any]:
            return {
                "value": value,
                "availability": {"status": "AVAILABLE", "reason": None},
                "provenance": {**common_provenance, "producer": producer, **extra},
            }

        def unavailable(reason: str, producer: str, **extra: Any) -> dict[str, Any]:
            return {
                "value": None,
                "availability": {"status": "UNAVAILABLE", "reason": reason},
                "provenance": {**common_provenance, "producer": producer, **extra},
            }

        strict_prior = target.sent_at < source.sent_at
        if strict_prior:
            gap_seconds = (source.sent_at - target.sent_at).total_seconds()
            time_gap = available(
                {"seconds": gap_seconds, "hours": gap_seconds / 3600},
                "resolved_timestamp_difference@1",
            )
        else:
            time_gap = unavailable(
                "target_not_strictly_prior_to_source",
                "resolved_timestamp_difference@1",
            )

        if strict_prior and source.sequence_index is not None and target.sequence_index is not None:
            turn_distance = available(
                source.sequence_index - target.sequence_index,
                "stable_snapshot_message_order@1",
                tie_policy="message_id_stable_order_with_strict_time_history",
            )
        else:
            turn_distance = unavailable(
                "stable_sequence_index_unavailable_or_target_not_strictly_prior",
                "stable_snapshot_message_order@1",
            )

        if source.sender_id is not None and target.sender_id is not None:
            speaker_pair = available(
                {
                    "source_sender_id": source.sender_id,
                    "target_sender_id": target.sender_id,
                    "same_speaker": source.sender_id == target.sender_id,
                },
                "source_sender_identity@1",
            )
        else:
            speaker_pair = unavailable(
                "source_or_target_sender_unresolved",
                "source_sender_identity@1",
            )

        target_name = participant_names.get(target.sender_id or "", "").strip()
        if target.sender_id is None or not target_name:
            explicit_mentions = unavailable(
                "target_participant_display_name_unavailable",
                "target_display_name_literal_match@0.1.0",
            )
        else:
            mention_matches = list(
                re.finditer(rf"(?<!\w){re.escape(target_name)}(?!\w)", source.text, re.I)
            )
            explicit_mentions = available(
                {
                    "target_display_name": target_name,
                    "matched": bool(mention_matches),
                    "match_count": len(mention_matches),
                    "spans": [
                        {"start_codepoint": match.start(), "end_codepoint": match.end()}
                        for match in mention_matches
                    ],
                },
                "target_display_name_literal_match@0.1.0",
            )

        quote_fragments = self._quote_fragments(source.text)
        target_terms = self._term_counts(target.text)
        quote_scores = [
            self._sparse_cosine(self._term_counts(fragment), target_terms)
            for fragment in quote_fragments
        ]
        quoted_text_overlap = available(
            {
                "quote_fragment_count": len(quote_fragments),
                "max_lexical_cosine": max(quote_scores, default=0.0),
            },
            "explicit_quote_lexical_overlap@0.1.0",
        )

        linguistic_run_id = run.configuration["candidate_feature_policy"].get(
            "linguistic_run_id"
        )
        if linguistic_run_id:
            source_linguistic = self._linguistic_candidate_resources(
                linguistic_run_id,
                source,
                linguistic_cache,
                payload_storage,
            )
            target_linguistic = self._linguistic_candidate_resources(
                linguistic_run_id,
                target,
                linguistic_cache,
                payload_storage,
            )
            if source_linguistic["status"] == target_linguistic["status"] == "available":
                entity_overlap = self._set_overlap(
                    source_linguistic["entities"], target_linguistic["entities"]
                )
                noun_phrase_overlap = self._set_overlap(
                    source_linguistic["noun_phrases"], target_linguistic["noun_phrases"]
                )
                named_entities = available(
                    entity_overlap,
                    "pymorphy3-entity-baseline-overlap@0.1.0",
                    dependency_run_id=linguistic_run_id,
                    quality="heuristic_challenger",
                )
                noun_phrases = available(
                    noun_phrase_overlap,
                    "pymorphy3-noun-phrase-baseline-overlap@0.1.0",
                    dependency_run_id=linguistic_run_id,
                    quality="heuristic_challenger",
                )
            else:
                reason = "pinned_linguistic_features_missing_for_source_or_target"
                named_entities = unavailable(
                    reason,
                    "pymorphy3-entity-baseline-overlap@0.1.0",
                    dependency_run_id=linguistic_run_id,
                )
                noun_phrases = unavailable(
                    reason,
                    "pymorphy3-noun-phrase-baseline-overlap@0.1.0",
                    dependency_run_id=linguistic_run_id,
                )
        else:
            named_entities = unavailable(
                "pinned_linguistic_dependency_not_resolved",
                "pymorphy3-entity-baseline-overlap@0.1.0",
            )
            noun_phrases = unavailable(
                "pinned_linguistic_dependency_not_resolved",
                "pymorphy3-noun-phrase-baseline-overlap@0.1.0",
            )

        question_answer = available(
            {
                "target_has_question_mark": "?" in target.text,
                "source_has_question_mark": "?" in source.text,
                "source_token_count": len(TOKEN_PATTERN.findall(source.text)),
                "compatible": (
                    "?" in target.text
                    and "?" not in source.text
                    and len(TOKEN_PATTERN.findall(source.text)) >= 2
                ),
            },
            "question-answer-lexical-heuristic@0.1.0",
        )

        dialogue_act_run_id = run.configuration["candidate_feature_policy"].get(
            "dialogue_act_run_id"
        )
        if dialogue_act_run_id:
            source_acts = self._dialogue_acts_for_revision(
                dialogue_act_run_id, source.revision_id, dialogue_act_cache
            )
            target_acts = self._dialogue_acts_for_revision(
                dialogue_act_run_id, target.revision_id, dialogue_act_cache
            )
            if source_acts and target_acts:
                compatible_pairs = {
                    ("QUESTION", "ASSERT"),
                    ("QUESTION", "ACKNOWLEDGE"),
                    ("PROPOSE", "AGREE"),
                    ("PROPOSE", "DISAGREE"),
                    ("PROPOSE", "COMMIT"),
                    ("ASSERT", "ACKNOWLEDGE"),
                }
                dialogue_act_compatibility = available(
                    {
                        "source_acts": sorted(source_acts),
                        "target_acts": sorted(target_acts),
                        "compatible": any(
                            (target_act, source_act) in compatible_pairs
                            for target_act in target_acts
                            for source_act in source_acts
                        ),
                    },
                    "deterministic-dialogue-act-pair-compatibility@0.1.0",
                    dependency_run_id=dialogue_act_run_id,
                    quality="heuristic_challenger",
                )
            else:
                dialogue_act_compatibility = unavailable(
                    "pinned_dialogue_act_annotations_missing_for_source_or_target",
                    "deterministic-dialogue-act-pair-compatibility@0.1.0",
                    dependency_run_id=dialogue_act_run_id,
                )
        else:
            dialogue_act_compatibility = unavailable(
                "pinned_dialogue_act_dependency_not_resolved",
                "deterministic-dialogue-act-pair-compatibility@0.1.0",
            )

        if source.sender_id is not None and target.sender_id is not None:
            prior_count = directional_reply_counts[(source.sender_id, target.sender_id)]
            prior_outbound = outbound_reply_counts[source.sender_id]
            prior_directional_reply_tendency = available(
                {
                    "prior_directional_replies": prior_count,
                    "prior_outbound_replies": prior_outbound,
                    "rate": prior_count / prior_outbound if prior_outbound else None,
                },
                "strict-prior-source-native-reply-history@0.1.0",
                cutoff="strictly_before_source_timestamp",
            )
        else:
            prior_directional_reply_tendency = unavailable(
                "source_or_target_sender_unresolved",
                "strict-prior-source-native-reply-history@0.1.0",
                cutoff="strictly_before_source_timestamp",
            )

        topic_context_similarity = unavailable(
            "pinned_per_message_topic_feature_contract_not_defined",
            "topic-context-similarity",
        )
        second_person_address = available(
            {
                "present": bool(SECOND_PERSON_PATTERN.search(source.text)),
                "matches": sorted(
                    {
                        match.group(0).casefold()
                        for match in SECOND_PERSON_PATTERN.finditer(source.text)
                    }
                ),
            },
            "russian-second-person-lexicon@0.1.0",
        )
        lexical_similarity = available(
            candidate.score,
            LEXICAL_METHOD,
            score_semantics="uncalibrated_similarity",
        )
        return {
            "schema": "hetaira.reply-candidate-features.v1",
            "policy_version": CANDIDATE_FEATURE_POLICY_VERSION,
            "candidate_policy_version": CANDIDATE_POLICY_VERSION,
            "role": "challenger_features_only",
            "ranking_effect": "none",
            "historical_cutoff": "strictly_before_source_timestamp",
            "features": {
                "time_gap": time_gap,
                "turn_distance": turn_distance,
                "speaker_pair": speaker_pair,
                "explicit_mentions": explicit_mentions,
                "quoted_text_overlap": quoted_text_overlap,
                "named_entities": named_entities,
                "noun_phrases": noun_phrases,
                "question_answer_compatibility": question_answer,
                "dialogue_act_compatibility": dialogue_act_compatibility,
                "prior_directional_reply_tendency": prior_directional_reply_tendency,
                "topic_context_similarity": topic_context_similarity,
                "second_person_address": second_person_address,
                "lexical_similarity": lexical_similarity,
            },
        }

    def _linguistic_candidate_resources(
        self,
        run_id: str,
        row: MessageRow,
        cache: dict[str, dict[str, Any]],
        payload_storage: ImmutablePayloadStorage,
    ) -> dict[str, Any]:
        cached = cache.get(row.revision_id)
        if cached is not None:
            return cached
        annotations = list(
            self.session.scalars(
                select(Annotation).where(
                    Annotation.run_id == run_id,
                    Annotation.object_id == row.message_id,
                    Annotation.kind.in_(["linguistic_features", "entity_mention"]),
                )
            )
        )
        feature_annotation = next(
            (item for item in annotations if item.kind == "linguistic_features"), None
        )
        if feature_annotation is None:
            result = {"status": "unavailable", "entities": set(), "noun_phrases": set()}
            cache[row.revision_id] = result
            return result
        feature_payload = payload_storage.read_annotation_value(feature_annotation)
        noun_phrases = {
            normalize_text(
                row.text[int(item["start_codepoint"]) : int(item["end_codepoint"])]
            ).casefold()
            for item in feature_payload.get("noun_phrases", [])
            if int(item["end_codepoint"]) > int(item["start_codepoint"])
        }
        entities = {
            normalize_text(
                str(payload_storage.read_annotation_value(item).get("text", ""))
            ).casefold()
            for item in annotations
            if item.kind == "entity_mention"
        }
        result = {
            "status": "available",
            "entities": {item for item in entities if item},
            "noun_phrases": {item for item in noun_phrases if item},
        }
        cache[row.revision_id] = result
        return result

    def _dialogue_acts_for_revision(
        self,
        run_id: str,
        revision_id: str,
        cache: dict[str, set[str]],
    ) -> set[str]:
        cached = cache.get(revision_id)
        if cached is not None:
            return cached
        annotations = self.session.scalars(
            select(Annotation)
            .join(Span, Span.id == Annotation.object_id)
            .where(
                Annotation.run_id == run_id,
                Annotation.kind == "dialogue_act",
                Span.revision_id == revision_id,
            )
        )
        acts = {
            str(annotation.value.get("label"))
            for annotation in annotations
            if annotation.value.get("label")
        }
        cache[revision_id] = acts
        return acts

    @staticmethod
    def _quote_fragments(text: str) -> list[str]:
        fragments: list[str] = []
        for pattern in QUOTE_PATTERNS:
            fragments.extend(
                normalize_text(match.group(1))
                for match in pattern.finditer(text)
                if normalize_text(match.group(1))
            )
        return fragments

    @staticmethod
    def _set_overlap(source: set[str], target: set[str]) -> dict[str, Any]:
        overlap = source & target
        union = source | target
        return {
            "source_items": sorted(source),
            "target_items": sorted(target),
            "overlap": sorted(overlap),
            "jaccard": len(overlap) / len(union) if union else None,
        }

    @staticmethod
    def _proposal_eligibility(
        source_reply_to_external_id: str | None,
        target_external_id: str,
        rank: int,
        score: float,
    ) -> tuple[bool, list[str]]:
        if source_reply_to_external_id:
            if target_external_id == source_reply_to_external_id:
                return True, ["source_native_reply_target"]
            return False, ["source_native_reply_target_takes_precedence"]
        if rank != 1:
            return False, ["only_rank_1_is_relation_eligible"]
        if score < 0.15:
            return False, ["lexical_similarity_below_0.15"]
        return True, ["rank_1", "lexical_similarity_at_least_0.15"]

    @staticmethod
    def _term_counts(value: str) -> Counter[str]:
        return Counter(
            token.casefold()
            for token in TOKEN_PATTERN.findall(normalize_text(value))
            if len(token) > 1
        )

    @staticmethod
    def _sparse_cosine(left: Counter[str], right: Counter[str]) -> float:
        if not left or not right:
            return 0
        numerator = sum(count * right.get(term, 0) for term, count in left.items())
        denominator = math.sqrt(sum(value * value for value in left.values())) * math.sqrt(
            sum(value * value for value in right.values())
        )
        return numerator / denominator if denominator else 0

    @staticmethod
    def _vector_cosine(left: list[float], right: list[float]) -> float:
        if len(left) != len(right) or not left:
            raise ValueError("embedding dimensions do not match")
        denominator = math.sqrt(sum(item * item for item in left)) * math.sqrt(
            sum(item * item for item in right)
        )
        return (
            sum(a * b for a, b in zip(left, right, strict=True)) / denominator if denominator else 0
        )

    @staticmethod
    def _discourse_labels(source: str, target: str, lexical_score: float) -> list[str]:
        labels = [name for name, pattern in DISCOURSE_PATTERNS.items() if pattern.search(source)]
        if "?" in target and "?" not in source and len(source.split()) >= 2:
            labels.append("ANSWERS")
        if lexical_score > 0 and len(source.split()) > len(target.split()):
            labels.append("ELABORATES")
        return sorted(set(labels))

    @classmethod
    def _discourse_proposals(
        cls, source: MessageRow, target: MessageRow, lexical_score: float
    ) -> list[dict[str, Any]]:
        proposals: dict[str, dict[str, Any]] = {}
        for relation_type, pattern in DISCOURSE_PATTERNS.items():
            matches = list(pattern.finditer(source.text))
            if relation_type == "ACCEPTS":
                matches = [
                    match
                    for match in matches
                    if not re.search(r"\bне\s+$", source.text[: match.start()], re.I)
                ]
            if matches:
                proposals[relation_type] = {
                    "relation_type": relation_type,
                    "evidence": [
                        cls._cue_evidence(source, match.start(), match.end(), "source_cue")
                        for match in matches
                    ],
                    "structural_basis": [],
                }
        if "?" in target.text and "?" not in source.text and len(source.text.split()) >= 2:
            proposals["ANSWERS"] = {
                "relation_type": "ANSWERS",
                "evidence": [
                    cls._cue_evidence(target, index, index + 1, "target_interrogative")
                    for index, character in enumerate(target.text)
                    if character == "?"
                ],
                "structural_basis": [
                    "target_contains_question_mark",
                    "source_contains_no_question_mark",
                    "source_has_at_least_two_tokens",
                ],
            }
        if lexical_score > 0 and len(source.text.split()) > len(target.text.split()):
            proposals["ELABORATES"] = {
                "relation_type": "ELABORATES",
                "evidence": [],
                "structural_basis": [
                    "positive_lexical_overlap",
                    "source_token_count_exceeds_target",
                ],
            }
        return [proposals[key] for key in sorted(proposals)]

    @staticmethod
    def _cue_evidence(
        row: MessageRow, start: int, end: int, role: str
    ) -> dict[str, Any]:
        exact = row.text[start:end]
        return {
            "object_type": "message",
            "object_id": row.message_id,
            "revision_id": row.revision_id,
            "start_codepoint": start,
            "end_codepoint": end,
            "exact_text_hash": hashlib.sha256(exact.encode()).hexdigest(),
            "role": role,
        }

    def _rows(
        self,
        corpus_id: str,
        snapshot_id: str,
        cursor: SnapshotCursor | None,
        limit: int,
    ) -> list[MessageRow]:
        batch = next(
            iter_snapshot_scalar_batches(
                self.session,
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                batch_size=limit,
                cursor=cursor,
            ),
            [],
        )
        return [
            MessageRow(
                message_id=row.message_id,
                revision_id=row.revision_id,
                conversation_id=row.conversation_id,
                external_id=row.external_id,
                reply_to_external_id=row.reply_to_external_id,
                sender_id=row.sender_id,
                sent_at=row.resolved_timestamp,
                text=row.text_nfc,
                text_hash=row.text_hash,
                sequence_index=row.sequence_index,
            )
            for row in batch
        ]

    def _completed_dependency_run(
        self, snapshot_id: str, run_type: str
    ) -> AnalysisRun | None:
        return self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
            .limit(1)
        )

    def _explicit_target_statement(self, corpus_id: str, snapshot_id: str):
        return (
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.reply_to_external_id,
                Message.resolved_timestamp,
                MessageRevision.id,
                MessageRevision.text,
                MessageRevision.text_hash,
                Participant.id,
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
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
            )
        )

    def _message_row_from_explicit(self, row: Any) -> MessageRow:
        (
            message_id,
            conversation_id,
            external_id,
            reply_to_external_id,
            resolved_timestamp,
            revision_id,
            revision_text,
            text_hash,
            participant_id,
        ) = row
        sent_at = utc(resolved_timestamp) or resolved_timestamp
        return MessageRow(
            message_id=message_id,
            revision_id=revision_id,
            conversation_id=conversation_id,
            external_id=external_id,
            reply_to_external_id=reply_to_external_id,
            sender_id=participant_id,
            sent_at=sent_at,
            text=normalize_text(revision_text),
            text_hash=text_hash,
        )

    def _explicit_targets_for_batch(
        self,
        corpus_id: str,
        snapshot_id: str,
        rows: list[MessageRow],
    ) -> dict[str, MessageRow]:
        wanted: dict[str, set[str]] = defaultdict(set)
        sources: list[MessageRow] = []
        for row in rows:
            if row.reply_to_external_id:
                wanted[row.conversation_id].add(row.reply_to_external_id)
                sources.append(row)
        if not sources:
            return {}
        found: dict[tuple[str, str], MessageRow] = {}
        for conversation_id, external_ids in wanted.items():
            ordered = sorted(external_ids)
            for start in range(0, len(ordered), _SQL_IN_CHUNK):
                chunk = tuple(ordered[start : start + _SQL_IN_CHUNK])
                for db_row in self.session.execute(
                    self._explicit_target_statement(corpus_id, snapshot_id).where(
                        Message.conversation_id == conversation_id,
                        Message.external_id.in_(chunk),
                    )
                ):
                    target = self._message_row_from_explicit(db_row)
                    found[(target.conversation_id, target.external_id)] = target
        return {
            source.message_id: found[(source.conversation_id, source.reply_to_external_id)]
            for source in sources
            if source.reply_to_external_id
            and (source.conversation_id, source.reply_to_external_id) in found
        }

    def _explicit_target(
        self,
        corpus_id: str,
        snapshot_id: str,
        source: MessageRow,
        *,
        sequence_by_message: dict[str, int] | None = None,
    ) -> MessageRow | None:
        if not source.reply_to_external_id:
            return None
        row = self.session.execute(
            self._explicit_target_statement(corpus_id, snapshot_id).where(
                Message.conversation_id == source.conversation_id,
                Message.external_id == source.reply_to_external_id,
            )
        ).one_or_none()
        if row is None:
            return None
        target = self._message_row_from_explicit(row)
        sequence_index = None
        if sequence_by_message is not None:
            sequence_index = sequence_by_message.get(target.message_id)
        if sequence_index is None:
            rebuilt = conversation_sequence_map(
                self.session,
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                conversation_id=target.conversation_id,
            )
            if sequence_by_message is not None:
                sequence_by_message.update(rebuilt)
            sequence_index = rebuilt.get(target.message_id)
        return replace(target, sequence_index=sequence_index)

    def _explicit_edges(
        self, snapshot_id: str, message_id: str | None, offset: int, limit: int
    ) -> list[dict[str, Any]]:
        source = Message
        target = Message.__table__.alias("explicit_target")
        statement = (
            select(source.id, target.c.id, source.reply_to_external_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == source.id)
            .join(
                target,
                (target.c.conversation_id == source.conversation_id)
                & (target.c.external_id == source.reply_to_external_id),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                source.reply_to_external_id.is_not(None),
            )
        )
        if message_id:
            statement = statement.where(or_(source.id == message_id, target.c.id == message_id))
        return [
            {
                "source_message_id": source_id,
                "target_message_id": target_id,
                "relation_type": "REPLIES_TO",
                "source_native": True,
                "markup_certainty": 1,
                "semantic_response_confidence": None,
                "score_semantics": "source_markup_certainty",
                "legacy_confidence": 1,
                "confidence": 1,
            }
            for source_id, target_id, _external in self.session.execute(
                statement.order_by(source.id).offset(offset).limit(limit)
            )
        ]

    def _message_payloads(self, snapshot_id: str, message_ids: set[str]) -> list[dict[str, Any]]:
        if not message_ids:
            return []
        return [
            {
                "id": message.id,
                "conversation_id": message.conversation_id,
                "external_id": message.external_id,
                "reply_to_external_id": message.reply_to_external_id,
                "revision_id": revision.id,
                "sender_id": message.sender_id,
                "sender_name": sender_display_name(message, participant),
                "sent_at": message.sent_at,
                "text": revision.text,
                "text_hash": revision.text_hash,
            }
            for message, revision, participant in self.session.execute(
                select(Message, MessageRevision, Participant)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .outerjoin(Participant, Participant.id == Message.sender_id)
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    Message.id.in_(message_ids),
                )
                .order_by(Message.resolved_timestamp, Message.id)
            )
        ]

    def _review_map(self, annotation_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not annotation_ids:
            return {}
        reviews: dict[str, dict[str, Any]] = {}
        for review in self.session.scalars(
            select(AnnotationReview)
            .where(AnnotationReview.annotation_id.in_(annotation_ids))
            .order_by(AnnotationReview.created_at)
        ):
            reviewed_at = utc(review.reviewed_at)
            created_at = utc(review.created_at)
            if reviewed_at is None:
                raise ValueError(f"annotation review {review.id} is missing reviewed_at")
            available_at = max(reviewed_at, created_at or reviewed_at)
            reviews[review.annotation_id] = {
                "id": review.id,
                "decision": review.decision,
                "reviewer": review.reviewer,
                "reviewed_at": reviewed_at.isoformat(),
                "available_at": available_at.isoformat(),
                "availability_basis": "human_review_event_and_system_observation",
            }
        return reviews

    def _response_candidate_feature_map(
        self, run_id: str, responses: list[ResponseRelation]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        pairs = {(item.source_message_id, item.target_message_id) for item in responses}
        if not pairs:
            return {}
        source_ids = {source_id for source_id, _target_id in pairs}
        lexical_annotations = [
            annotation
            for annotation in self.session.scalars(
                select(Annotation).where(
                    Annotation.run_id == run_id,
                    Annotation.kind == "responds_to_candidates",
                    Annotation.object_id.in_(source_ids),
                )
            )
            if annotation.value.get("method") == LEXICAL_METHOD
        ]
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for annotation in lexical_annotations:
            source_id = str(annotation.value.get("source_message_id") or annotation.object_id)
            for item in annotation.alternatives:
                alternative = item.get("value", {})
                target_id = alternative.get("target_message_id")
                if not target_id or (source_id, str(target_id)) not in pairs:
                    continue
                feature_bundle = alternative.get("candidate_features")
                if feature_bundle is not None:
                    result[(source_id, str(target_id))] = feature_bundle
        return result

    def _graph_run(self, corpus_id: str, run_id: str | None) -> AnalysisRun:
        statement = (
            select(AnalysisRun)
            .join(CorpusSnapshot, CorpusSnapshot.id == AnalysisRun.snapshot_id)
            .where(
                CorpusSnapshot.corpus_id == corpus_id,
                AnalysisRun.run_type == "conversation-graph",
                AnalysisRun.status == "completed",
            )
        )
        if run_id:
            statement = statement.where(AnalysisRun.id == run_id)
        run = self.session.scalar(statement.order_by(AnalysisRun.created_at.desc()))
        if run is None:
            raise LookupError("conversation graph run not found")
        return run

    def _latest_snapshot(self, corpus_id: str) -> CorpusSnapshot:
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        return snapshot

    def _budget_watchdog(self, run: AnalysisRun) -> BudgetWatchdog:
        preflight = dict(run.configuration.get("resource_preflight") or {})
        caps = dict(preflight.get("configured_resource_caps") or preflight)
        return BudgetWatchdog(
            max_rss_mib=int(
                caps.get("max_rss_mib") or self.settings.analysis_streaming_max_rss_mib
            ),
            max_elapsed_seconds=float(
                caps.get("max_elapsed_seconds")
                or self.settings.analysis_streaming_max_elapsed_seconds
            ),
            max_result_bytes=int(
                caps.get("max_result_bytes") or self.settings.analysis_streaming_max_result_bytes
            ),
        )

    def _hydrate_checkpoint_rows(
        self,
        corpus_id: str,
        snapshot_id: str,
        rows: list[MessageRow],
    ) -> list[MessageRow]:
        missing = [row.revision_id for row in rows if not row.text]
        texts = load_revision_texts(
            self.session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            revision_ids=missing,
        )
        hydrated: list[MessageRow] = []
        for row in rows:
            text = row.text or texts.get(row.revision_id, "")
            hydrated.append(replace(row, text=text))
        return hydrated

    def _order_a_tail_message_ids(
        self, snapshot_id: str, corpus_id: str, cursor: SnapshotCursor
    ) -> list[str]:
        return list(
            self.session.scalars(
                select(Message.id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    Conversation.corpus_id == corpus_id,
                    after_snapshot_cursor(cursor),
                )
            )
        )

    def _explicit_streaming_tail_source_ids(
        self,
        snapshot_id: str,
        corpus_id: str,
        last_sent_at: datetime,
        last_msg_id: str,
    ) -> list[str]:
        return list(
            self.session.scalars(
                select(Message.id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    Conversation.corpus_id == corpus_id,
                    Message.reply_to_external_id.is_not(None),
                    or_(
                        Message.sent_at > last_sent_at,
                        and_(Message.sent_at == last_sent_at, Message.id > last_msg_id),
                    ),
                )
            )
        )

    def _snapshot(self, snapshot_id: str) -> CorpusSnapshot:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        return snapshot

    def _run(self, run_id: str) -> AnalysisRun:
        run = self.session.get(AnalysisRun, run_id)
        if run is None or run.run_type != "conversation-graph":
            raise LookupError("conversation graph run not found")
        return run

    def _tasks(self, run_id: str) -> dict[str, AnalysisTask]:
        return {
            task.task_key: task
            for task in self.session.scalars(
                select(AnalysisTask).where(AnalysisTask.run_id == run_id)
            )
        }

    def _is_cancelled(self, run_id: str) -> bool:
        self.session.expire_all()
        return self._run(run_id).status == "cancelled"

    @staticmethod
    def _row_evidence(row: MessageRow) -> dict[str, Any]:
        return {
            "object_type": "message",
            "object_id": row.message_id,
            "revision_id": row.revision_id,
            "start_codepoint": 0,
            "end_codepoint": len(row.text),
            "exact_text_hash": row.text_hash,
        }

    @staticmethod
    def _evidence(message_id: str, revision: MessageRevision) -> dict[str, Any]:
        return {
            "object_type": "message",
            "object_id": message_id,
            "revision_id": revision.id,
            "start_codepoint": 0,
            "end_codepoint": len(revision.text),
            "exact_text_hash": revision.text_hash,
        }

    def _provenance(
        self,
        run: AnalysisRun,
        method: str,
        *,
        model: str = "rules-ru-v1",
        model_revision: str | None = None,
    ) -> dict[str, Any]:
        return {
            "corpus_snapshot_id": run.snapshot_id,
            "ontology_version": self.settings.ontology_version,
            "codebook_version": run.configuration["codebook_release"],
            "codebook_artifact_hash": run.configuration["codebook_artifact_hash"],
            "pipeline_version": ANALYSIS_VERSION,
            "model_provider": "deterministic" if model == "rules-ru-v1" else "local",
            "model": model,
            "model_revision": model_revision,
            "analysis_run_id": run.id,
            "method": method,
            "random_seed": None,
            "created_at": datetime.now(UTC).isoformat(),
        }

    def _derive_rows(
        self,
        source: MessageRow,
        annotation_id: str,
        run_id: str,
        relation: str,
        *,
        targets: list[MessageRow] | None = None,
        created_at: datetime | None = None,
    ) -> list[dict[str, Any]]:
        stamp = created_at or datetime.now(UTC)
        rows = [(source, relation)] + [
            (target, "USES_CANDIDATE_TARGET") for target in targets or []
        ]
        return [
            {
                "id": new_id(),
                "source_type": "message_revision",
                "source_id": row.revision_id,
                "target_type": "annotation",
                "target_id": annotation_id,
                "relation": edge_relation,
                "run_id": run_id,
                "created_at": stamp,
            }
            for row, edge_relation in rows
        ]

    def _derive(
        self,
        source: MessageRow,
        annotation_id: str,
        run_id: str,
        relation: str,
        *,
        targets: list[MessageRow] | None = None,
    ) -> None:
        self.session.add_all(
            DerivationEdge(**row)
            for row in self._derive_rows(
                source, annotation_id, run_id, relation, targets=targets
            )
        )
