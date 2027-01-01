from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, insert, select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .analyzer import DeterministicAnalyzer
from .codebooks import release_identity
from .config import get_settings
from .conversation_graph import LEXICAL_METHOD, ConversationGraphService
from .execution_provenance import ExecutionProvenanceService
from .model_gateway import (
    EvidenceItem,
    LocalPairClassificationAdapter,
    ModelPolicy,
    ModelRouter,
    TaskCapabilityRegistry,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    Annotation,
    Conversation,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    DiscourseRelation,
    Message,
    MessageRevision,
    PropositionMention,
    PropositionRelation,
    ResponseRelation,
    SnapshotMessageRevision,
    Span,
    Utterance,
    new_id,
)
from .ontology import PrivacyPolicy
from .selectors import resolve_completed_dependency_run, resolve_corpus_snapshot
from .validity import provisional_validity_report

ANALYSIS_VERSION = "reasoning-graph-ru@0.4.0"
PREMISE = re.compile(r"\b(потому что|так как|поскольку|ведь|поэтому|следовательно)\b", re.I)
EVIDENCE = re.compile(r"\b(по данным|исследовани\w*|показыва\w*|наблюдени\w*|согласно)\b", re.I)
SUPPORT = re.compile(r"\b(соглас\w*|верно|поддержива\w*|именно|да[, ])\b", re.I)
ATTACK = re.compile(r"\b(не соглас\w*|неверно|нет[, :]|ошиб\w*|против|однако|но )\b", re.I)
QUOTED_TEXT = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"]*\"|'[^']*'", re.DOTALL)
CLAUSE_BOUNDARY = re.compile(r"[;:\n—]")
ARGUMENT_WORD = re.compile(r"[^\W_]+", re.UNICODE)
TARGET_DEICTICS = {"это", "этот", "эта", "эти", "так", "this", "that", "it"}
STREAM_BATCH = 250
INSERT_BATCH = 1000
NLI_BATCH = 32

ARGUMENT_STOPWORDS = {
    "а",
    "и",
    "или",
    "но",
    "не",
    "с",
    "со",
    "я",
    "мы",
    "он",
    "она",
    "они",
    "the",
    "a",
    "an",
    "and",
    "or",
    "but",
    "not",
    "i",
    "we",
    *TARGET_DEICTICS,
}


@dataclass(frozen=True, slots=True)
class _PropositionRef:
    id: str
    normalized_text: str


@dataclass(frozen=True, slots=True)
class _AnnotationRef:
    evidence: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class _MessageRef:
    id: str
    conversation_id: str
    external_id: str
    reply_to_external_id: str | None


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


class ReasoningGraphService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        foundation_run_id: str | None = None,
        conversation_graph_run_id: str | None = None,
        include_nli: bool = True,
    ) -> AnalysisRun:
        _corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "reasoning-graph"
        )
        foundation = resolve_completed_dependency_run(
            self.session,
            snapshot_id=snapshot.id,
            run_type="deterministic-foundation",
            run_id=foundation_run_id,
            allow_missing=True,
            require_unambiguous=True,
        )
        if foundation is None:
            foundation = DeterministicAnalyzer(self.session).analyze(
                corpus_id, snapshot_id=snapshot.id
            )
        conversation = resolve_completed_dependency_run(
            self.session,
            snapshot_id=snapshot.id,
            run_type="conversation-graph",
            run_id=conversation_graph_run_id,
            allow_missing=True,
            require_unambiguous=True,
        )
        if conversation is None:
            conversation = ConversationGraphService(self.session).create(
                corpus_id,
                snapshot_id=snapshot.id,
                foundation_run_id=foundation.id,
                include_encoder=False,
            )
        release, codebook_hash = release_identity(self.session, "reasoning-graph-ru", "0.2.0")
        configuration = {
            "analysis_version": ANALYSIS_VERSION,
            "codebook_release": release,
            "codebook_artifact_hash": codebook_hash,
            "foundation_run_id": foundation.id,
            "conversation_graph_run_id": conversation.id,
            "include_nli": include_nli,
            "nli": {
                "base_url": self.settings.local_nli_base_url,
                "model": self.settings.local_nli_model,
                "model_revision": self.settings.local_nli_revision,
            },
            "nli_is_truth": False,
            "resource_preflight": resource_preflight,
        }
        fingerprint = hashlib.sha256(
            json.dumps({"snapshot_id": snapshot.id, **configuration}, sort_keys=True).encode()
        ).hexdigest()
        existing = next(
            (
                run
                for run in self.session.scalars(
                    select(AnalysisRun).where(
                        AnalysisRun.snapshot_id == snapshot.id,
                        AnalysisRun.run_type == "reasoning-graph",
                        AnalysisRun.status == "completed",
                    )
                )
                if run.configuration.get("fingerprint") == fingerprint
            ),
            None,
        )
        if existing:
            return existing
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="reasoning-graph",
            status="running",
            progress=0,
            configuration={**configuration, "fingerprint": fingerprint},
            started_at=datetime.now(UTC),
        )
        self.session.add(run)
        self.session.flush()
        for task_key in ("argument_components", "argument_relations", "nli_challenger"):
            task = AnalysisTask(
                id=new_id(),
                run_id=run.id,
                task_key=task_key,
                status="pending",
                progress=0,
                idempotency_key=f"{run.id}:{task_key}",
                checkpoint={},
            )
            self.session.add(task)
            self.session.flush()
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="reasoning_graph_configuration",
                    dependency_key=task_key,
                    fingerprint=fingerprint,
                )
            )
        self.session.commit()
        try:
            propositions = self._propositions(foundation.id, snapshot.id, corpus_id)
            self._components(run, propositions)
            pairs = self._candidate_pairs(
                conversation.id, propositions, snapshot.id, corpus_id
            )
            self._argument_relations(run, pairs)
            try:
                self._nli(run, corpus_id, pairs)
            except Exception as nli_error:
                self.session.rollback()
                run = self._run(run.id)
                task = self._tasks(run.id)["nli_challenger"]
                task.status = "failed"
                task.error = str(nli_error)
                run.configuration = {**run.configuration, "nli_warning": str(nli_error)}
                self.session.commit()
            run.status = "completed"
            run.progress = 1
            run.completed_at = datetime.now(UTC)
            self.session.commit()
            return run
        except Exception as error:
            self.session.rollback()
            run = self.session.get(AnalysisRun, run.id)
            if run is not None:
                run.status = "failed"
                run.error = str(error)
                self.session.commit()
            raise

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

    def graph(self, corpus_id: str, *, run_id: str | None = None) -> dict[str, Any]:
        snapshot = self._latest_snapshot(corpus_id)
        run = self._run(run_id) if run_id else self._latest_run(snapshot.id, "reasoning-graph")
        if run is None:
            raise LookupError("reasoning graph run not found")
        relations = list(
            self.session.scalars(
                select(PropositionRelation)
                .where(PropositionRelation.run_id == run.id)
                .order_by(PropositionRelation.created_at, PropositionRelation.id)
            )
        )
        proposition_ids = {
            proposition_id
            for relation in relations
            for proposition_id in (
                relation.source_proposition_id,
                relation.target_proposition_id,
            )
        }
        propositions = (
            {
                item.id: item
                for item in self.session.scalars(
                    select(PropositionMention).where(PropositionMention.id.in_(proposition_ids))
                )
            }
            if proposition_ids
            else {}
        )
        annotations = list(
            self.session.scalars(
                select(Annotation)
                .where(
                    Annotation.run_id == run.id,
                    Annotation.kind.in_(
                        ["argument_component", "argument_relation_candidate", "nli_relation"]
                    ),
                )
                .order_by(Annotation.created_at, Annotation.id)
            )
        )
        return {
            "run": self.run_payload(run.id),
            "validity_report": provisional_validity_report(
                run_id=run.id,
                execution_status=run.status,
                sample_size=len(relations),
                unavailable_reasons=[
                    "argument_edges_are_provisional_and_not_scientifically_promoted"
                ],
            ),
            "propositions": [
                {
                    "id": item.id,
                    "text": item.normalized_text,
                    "type": item.proposition_type,
                }
                for item in propositions.values()
            ],
            "relations": [
                {
                    "id": relation.id,
                    "annotation_id": relation.annotation_id,
                    "source_proposition_id": relation.source_proposition_id,
                    "target_proposition_id": relation.target_proposition_id,
                    "relation_type": relation.relation_type,
                    "method": relation.scoring_method,
                    "raw_score": relation.confidence,
                    "status": relation.status,
                }
                for relation in relations
            ],
            "argument_components": [
                {
                    "id": annotation.id,
                    "proposition_id": annotation.value["proposition_id"],
                    "component_type": annotation.value["component_type"],
                    "status": annotation.status,
                    "evidence": annotation.evidence,
                }
                for annotation in annotations
                if annotation.kind == "argument_component"
            ],
            "relation_candidates": [
                {
                    "id": annotation.id,
                    **annotation.value,
                    "status": annotation.status,
                    "evidence": annotation.evidence,
                }
                for annotation in annotations
                if annotation.kind == "argument_relation_candidate"
            ],
            "nli_challengers": [
                {
                    "id": annotation.id,
                    **annotation.value,
                    "status": annotation.status,
                    "evidence": annotation.evidence,
                    "calibrated_confidence": annotation.calibrated_confidence,
                }
                for annotation in annotations
                if annotation.kind == "nli_relation"
            ],
            "guardrail": (
                "NLI and argument links are provisional evidence channels, not truth or causality."
            ),
        }

    def _propositions(
        self, foundation_run_id: str, snapshot_id: str, corpus_id: str
    ) -> list[dict[str, Any]]:
        statement = (
            select(
                PropositionMention.id,
                PropositionMention.normalized_text,
                Annotation.evidence,
                MessageRevision.message_id,
            )
            .join(Annotation, Annotation.id == PropositionMention.annotation_id)
            .join(Span, Span.id == PropositionMention.span_id)
            .join(Utterance, Utterance.id == PropositionMention.utterance_id)
            .join(MessageRevision, MessageRevision.id == Utterance.revision_id)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.revision_id == MessageRevision.id,
                    SnapshotMessageRevision.message_id == MessageRevision.message_id,
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                ),
            )
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Annotation.run_id == foundation_run_id,
                Annotation.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
            )
            .order_by(MessageRevision.message_id, Span.start_codepoint)
            .execution_options(yield_per=STREAM_BATCH)
        )
        output: list[dict[str, Any]] = []
        for proposition_id, normalized_text, evidence, message_id in self.session.execute(
            statement
        ):
            output.append(
                {
                    "proposition": _PropositionRef(
                        id=proposition_id, normalized_text=normalized_text
                    ),
                    "annotation": _AnnotationRef(evidence=list(evidence or [])),
                    "message_id": message_id,
                    "text": normalized_text,
                }
            )
        return output

    def _components(self, run: AnalysisRun, propositions: list[dict[str, Any]]) -> None:
        task = self._tasks(run.id)["argument_components"]
        task.status = "running"
        annotation_rows: list[dict[str, Any]] = []
        edge_rows: list[dict[str, Any]] = []
        for index, item in enumerate(propositions, start=1):
            text = item["text"]
            component = (
                "EVIDENCE"
                if EVIDENCE.search(text)
                else "PREMISE"
                if PREMISE.search(text)
                else "CLAIM"
            )
            source = item["annotation"]
            annotation = self._annotation_row(
                run,
                item["proposition"].id,
                "argument_component",
                {"component_type": component, "proposition_id": item["proposition"].id},
                source.evidence,
                "argument-component-rules@0.2.0",
            )
            annotation_rows.append(annotation)
            edge_rows.append(
                {
                    "id": new_id(),
                    "source_type": "proposition",
                    "source_id": item["proposition"].id,
                    "target_type": "annotation",
                    "target_id": annotation["id"],
                    "relation": "CLASSIFIES_COMPONENT",
                    "run_id": run.id,
                }
            )
            task.progress = index / len(propositions) if propositions else 1
            if len(annotation_rows) >= INSERT_BATCH:
                _bulk_insert(self.session, Annotation, annotation_rows)
                _bulk_insert(self.session, DerivationEdge, edge_rows)
                annotation_rows = []
                edge_rows = []
        _bulk_insert(self.session, Annotation, annotation_rows)
        _bulk_insert(self.session, DerivationEdge, edge_rows)
        task.status = "completed"
        task.progress = 1
        self.session.commit()

    def _candidate_pairs(
        self,
        conversation_run_id: str,
        propositions: list[dict[str, Any]],
        snapshot_id: str,
        corpus_id: str,
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        by_message: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for proposition in propositions:
            by_message[proposition["message_id"]].append(proposition)
        source_messages = self._message_refs(list(by_message), snapshot_id, corpus_id)
        message_pairs: set[tuple[str, str]] = set()
        relations = self.session.execute(
            select(
                ResponseRelation.source_message_id,
                ResponseRelation.target_message_id,
            )
            .where(
                ResponseRelation.run_id == conversation_run_id,
                ResponseRelation.scoring_method == LEXICAL_METHOD,
                ResponseRelation.rank == 1,
                ResponseRelation.confidence >= 0.15,
            )
            .execution_options(yield_per=STREAM_BATCH)
        )
        for source_message_id, target_message_id in relations:
            source = source_messages.get(source_message_id)
            if source is not None and source.reply_to_external_id is None:
                message_pairs.add((source_message_id, target_message_id))
        self._run(conversation_run_id, expected_type="conversation-graph")
        reply_keys = [
            (source.conversation_id, source.reply_to_external_id)
            for source in source_messages.values()
            if source.reply_to_external_id is not None
        ]
        targets = self._reply_targets(reply_keys, snapshot_id, corpus_id)
        for source in source_messages.values():
            if source.reply_to_external_id is None:
                continue
            target = targets.get((source.conversation_id, source.reply_to_external_id))
            if target and target.id in by_message:
                message_pairs.add((source.id, target.id))
        return [
            (source, target)
            for source_message_id, target_message_id in sorted(message_pairs)
            for source in by_message.get(source_message_id, [])[:5]
            for target in by_message.get(target_message_id, [])[:5]
        ]

    def _message_refs(
        self, message_ids: list[str], snapshot_id: str, corpus_id: str
    ) -> dict[str, _MessageRef]:
        output: dict[str, _MessageRef] = {}
        if not message_ids:
            return output
        for chunk in _chunks(message_ids, INSERT_BATCH):
            for message_id, conversation_id, external_id, reply_to_external_id in (
                self.session.execute(
                    select(
                        Message.id,
                        Message.conversation_id,
                        Message.external_id,
                        Message.reply_to_external_id,
                    )
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .join(
                        SnapshotMessageRevision,
                        SnapshotMessageRevision.message_id == Message.id,
                    )
                    .where(
                        Message.id.in_(list(chunk)),
                        SnapshotMessageRevision.snapshot_id == snapshot_id,
                        Conversation.corpus_id == corpus_id,
                    )
                )
            ):
                output[message_id] = _MessageRef(
                    id=message_id,
                    conversation_id=conversation_id,
                    external_id=external_id,
                    reply_to_external_id=reply_to_external_id,
                )
        return output

    def _reply_targets(
        self,
        keys: list[tuple[str, str | None]],
        snapshot_id: str,
        corpus_id: str,
    ) -> dict[tuple[str, str], _MessageRef]:
        wanted = {
            (conversation_id, external_id)
            for conversation_id, external_id in keys
            if external_id
        }
        output: dict[tuple[str, str], _MessageRef] = {}
        if not wanted:
            return output
        conversation_ids = sorted({conversation_id for conversation_id, _ in wanted})
        external_ids = sorted({external_id for _, external_id in wanted})
        for conversation_chunk in _chunks(conversation_ids, INSERT_BATCH):
            for external_chunk in _chunks(external_ids, INSERT_BATCH):
                for message_id, conversation_id, external_id, reply_to_external_id in (
                    self.session.execute(
                        select(
                            Message.id,
                            Message.conversation_id,
                            Message.external_id,
                            Message.reply_to_external_id,
                        )
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .join(
                            SnapshotMessageRevision,
                            SnapshotMessageRevision.message_id == Message.id,
                        )
                        .where(
                            Message.conversation_id.in_(list(conversation_chunk)),
                            Message.external_id.in_(list(external_chunk)),
                            SnapshotMessageRevision.snapshot_id == snapshot_id,
                            Conversation.corpus_id == corpus_id,
                        )
                    )
                ):
                    key = (conversation_id, external_id)
                    if key in wanted:
                        output[key] = _MessageRef(
                            id=message_id,
                            conversation_id=conversation_id,
                            external_id=external_id,
                            reply_to_external_id=reply_to_external_id,
                        )
        return output

    def _argument_relations(
        self, run: AnalysisRun, pairs: list[tuple[dict[str, Any], dict[str, Any]]]
    ) -> None:
        task = self._tasks(run.id)["argument_relations"]
        task.status = "running"
        discourse: dict[tuple[str, str], set[str]] = defaultdict(set)
        for item in self.session.scalars(
            select(DiscourseRelation).where(
                DiscourseRelation.run_id == run.configuration["conversation_graph_run_id"]
            )
        ):
            discourse[(item.source_message_id, item.target_message_id)].add(item.relation_type)
        source_propositions: dict[tuple[str, str], set[str]] = defaultdict(set)
        target_propositions: dict[tuple[str, str], set[str]] = defaultdict(set)
        for source, target in pairs:
            message_pair = (source["message_id"], target["message_id"])
            source_propositions[message_pair].add(source["proposition"].id)
            target_propositions[message_pair].add(target["proposition"].id)
        message_ids = {
            item["message_id"]
            for source, target in pairs
            for item in (source, target)
        }
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        message_by_id = self._message_refs(
            list(message_ids), run.snapshot_id, snapshot.corpus_id
        )
        annotation_rows: list[dict[str, Any]] = []
        relation_rows: list[dict[str, Any]] = []
        for index, (source, target) in enumerate(pairs, start=1):
            message_pair = (source["message_id"], target["message_id"])
            discourse_types = discourse.get(message_pair, set())
            ambiguous_endpoints = (
                len(source_propositions[message_pair]) > 1
                or len(target_propositions[message_pair]) > 1
            )
            source_message = message_by_id.get(source["message_id"])
            target_message = message_by_id.get(target["message_id"])
            source_native = bool(
                source_message is not None
                and target_message is not None
                and source_message.conversation_id == target_message.conversation_id
                and source_message.reply_to_external_id == target_message.external_id
            )
            relation_type, abstention_reasons, lexical_cues = self._relation_signal(
                source["text"],
                target["text"],
                discourse_types,
                ambiguous_endpoints,
                source_native=source_native,
            )
            candidate = self._annotation_row(
                run,
                source["proposition"].id,
                "argument_relation_candidate",
                {
                    "source_proposition_id": source["proposition"].id,
                    "target_proposition_id": target["proposition"].id,
                    "accepted_relation": None,
                    "candidate_relation": relation_type,
                    "candidate_features": {
                        "discourse_relations": sorted(discourse_types),
                        "unquoted_lexical_cues": lexical_cues,
                        "source_native_reply_target": source_native,
                    },
                    "proposal_eligible": relation_type is not None,
                    "eligibility_reasons": (
                        [
                            "single_proposition_endpoints",
                            *(["source_native_reply_target"] if source_native else []),
                            "target_bound_unquoted_lexical_cue",
                        ]
                        if relation_type
                        else []
                    ),
                    "abstention_reasons": abstention_reasons,
                },
                source["annotation"].evidence + target["annotation"].evidence,
                "argument-pair-candidates@0.4.0",
            )
            annotation_rows.append(candidate)
            if relation_type:
                annotation = self._annotation_row(
                    run,
                    source["proposition"].id,
                    "argument_relation",
                    {
                        "source_proposition_id": source["proposition"].id,
                        "target_proposition_id": target["proposition"].id,
                        "relation_type": relation_type,
                        "accepted_edge": False,
                    },
                    source["annotation"].evidence + target["annotation"].evidence,
                    "argument-relation-rules@0.4.0",
                )
                annotation_rows.append(annotation)
                relation_rows.append(
                    {
                        "id": new_id(),
                        "snapshot_id": run.snapshot_id,
                        "run_id": run.id,
                        "source_proposition_id": source["proposition"].id,
                        "target_proposition_id": target["proposition"].id,
                        "relation_type": relation_type,
                        "annotation_id": annotation["id"],
                        "confidence": None,
                        "scoring_method": "argument-relation-rules@0.4.0",
                        "status": "provisional",
                    }
                )
            task.progress = index / len(pairs) if pairs else 1
            if len(annotation_rows) >= INSERT_BATCH:
                _bulk_insert(self.session, Annotation, annotation_rows)
                _bulk_insert(self.session, PropositionRelation, relation_rows)
                annotation_rows = []
                relation_rows = []
        _bulk_insert(self.session, Annotation, annotation_rows)
        _bulk_insert(self.session, PropositionRelation, relation_rows)
        task.status = "completed"
        task.progress = 1
        self.session.commit()

    @staticmethod
    def _relation_signal(
        text: str,
        target_text: str,
        discourse_types: set[str],
        ambiguous_endpoints: bool,
        *,
        source_native: bool,
    ) -> tuple[str | None, list[str], list[dict[str, Any]]]:
        visible = list(text)
        for quoted in QUOTED_TEXT.finditer(text):
            visible[quoted.start() : quoted.end()] = " " * (quoted.end() - quoted.start())
        unquoted = "".join(visible)
        support = [
            {"kind": kind, "start_codepoint": match.start(), "end_codepoint": match.end()}
            for kind, pattern in (("support", SUPPORT), ("premise", PREMISE))
            for match in pattern.finditer(unquoted)
        ]
        attack = [
            {"kind": "attack", "start_codepoint": match.start(), "end_codepoint": match.end()}
            for match in ATTACK.finditer(unquoted)
        ]
        attack_spans = {
            (int(item["start_codepoint"]), int(item["end_codepoint"])) for item in attack
        }
        support = [
            item
            for item in support
            if not any(
                int(item["start_codepoint"]) >= attack_start
                and int(item["end_codepoint"]) <= attack_end
                for attack_start, attack_end in attack_spans
            )
        ]
        cues = sorted([*support, *attack], key=lambda item: int(item["start_codepoint"]))
        if ambiguous_endpoints:
            return None, ["ambiguous_multi_proposition_endpoints"], cues
        for cue in cues:
            target_bound, binding_basis = ReasoningGraphService._cue_targets_proposition(
                text,
                target_text,
                int(cue["start_codepoint"]),
                int(cue["end_codepoint"]),
                source_native=source_native,
            )
            cue["target_bound"] = target_bound
            cue["binding_basis"] = binding_basis
        bound_support = [item for item in support if item.get("target_bound")]
        bound_attack = [item for item in attack if item.get("target_bound")]
        if cues and not bound_support and not bound_attack:
            return None, ["argument_cue_not_target_bound"], cues
        if bound_support and bound_attack:
            return None, ["conflicting_support_and_attack_cues"], cues
        if bound_attack:
            return "ATTACKS", [], cues
        if bound_support:
            return "SUPPORTS", [], cues
        if discourse_types:
            return None, ["discourse_features_insufficient_for_argument_edge"], cues
        return None, ["no_target_bound_argument_cue"], cues

    @staticmethod
    def _cue_targets_proposition(
        source_text: str,
        target_text: str,
        cue_start: int,
        cue_end: int,
        *,
        source_native: bool,
    ) -> tuple[bool, str]:
        left = max(
            (match.end() for match in CLAUSE_BOUNDARY.finditer(source_text, 0, cue_start)),
            default=0,
        )
        right_match = CLAUSE_BOUNDARY.search(source_text, cue_end)
        right = right_match.start() if right_match is not None else len(source_text)
        clause = source_text[left:right]
        local_start = cue_start - left
        local_end = cue_end - left
        without_cue = f"{clause[:local_start]} {clause[local_end:]}"
        clause_words = {word.casefold() for word in ARGUMENT_WORD.findall(clause)}
        remaining_terms = ReasoningGraphService._argument_content_terms(without_cue)
        if not remaining_terms:
            return (
                (True, "standalone_relational_cue_in_source_native_reply")
                if source_native
                else (False, "standalone_cue_requires_source_native_target")
            )
        if clause_words & TARGET_DEICTICS:
            return (
                (True, "deictic_reference_in_source_native_cue_clause")
                if source_native
                else (False, "deictic_cue_requires_source_native_target")
            )
        target_terms = ReasoningGraphService._argument_content_terms(target_text)
        if remaining_terms & target_terms:
            return True, "cue_clause_target_lexical_overlap"
        return False, "cue_clause_has_no_target_binding"

    @staticmethod
    def _argument_content_terms(text: str) -> set[str]:
        return {
            word.casefold()
            for word in ARGUMENT_WORD.findall(text)
            if len(word) > 1 and word.casefold() not in ARGUMENT_STOPWORDS
        }

    def _nli(
        self,
        run: AnalysisRun,
        corpus_id: str,
        pairs: list[tuple[dict[str, Any], dict[str, Any]]],
    ) -> None:
        task = self._tasks(run.id)["nli_challenger"]
        config = run.configuration["nli"]
        if not run.configuration["include_nli"]:
            task.status = "disabled"
            task.progress = 1
            return
        if not config.get("base_url") or config.get("model_revision") == "unversioned":
            task.status = "unavailable"
            task.progress = 1
            task.error = "pinned PROMETHEUS_LOCAL_NLI endpoint is not configured"
            return
        adapter = LocalPairClassificationAdapter(
            base_url=config["base_url"],
            model=config["model"],
            model_revision=config["model_revision"],
        )
        registry = TaskCapabilityRegistry()
        registry.register("nli_proposition_pairs", minimum_context=1024)
        router = ModelRouter(self.session, registry)
        task.status = "running"
        for start in range(0, len(pairs), NLI_BATCH):
            batch = pairs[start : start + NLI_BATCH]
            pair_payloads = [
                {
                    "pair_id": f"{source['proposition'].id}:{target['proposition'].id}",
                    "premise": target["text"],
                    "hypothesis": source["text"],
                }
                for source, target in batch
            ]
            result = router.classify_pairs(
                corpus_id=corpus_id,
                run_id=run.id,
                task="nli_proposition_pairs",
                adapter=adapter,
                items=[
                    EvidenceItem(
                        evidence_id=item["pair_id"], text=f"{item['premise']}\n{item['hypothesis']}"
                    )
                    for item in pair_payloads
                ],
                pairs=pair_payloads,
                policy=ModelPolicy(privacy_policy=PrivacyPolicy.LOCAL_ONLY, max_cost=0),
                reason="local NLI challenger over proposition pairs",
            )
            annotation_rows: list[dict[str, Any]] = []
            relation_rows: list[dict[str, Any]] = []
            for (source, target), classification in zip(batch, result.classifications, strict=True):
                annotation = self._annotation_row(
                    run,
                    source["proposition"].id,
                    "nli_relation",
                    {
                        "source_proposition_id": source["proposition"].id,
                        "target_proposition_id": target["proposition"].id,
                        "label": classification["label"],
                        "scores": classification["scores"],
                        "truth_status": "not_determined",
                    },
                    source["annotation"].evidence + target["annotation"].evidence,
                    "local-nli-challenger",
                    model=adapter.model,
                    model_revision=adapter.model_revision,
                )
                annotation_rows.append(annotation)
                relation_rows.append(
                    {
                        "id": new_id(),
                        "snapshot_id": run.snapshot_id,
                        "run_id": run.id,
                        "source_proposition_id": source["proposition"].id,
                        "target_proposition_id": target["proposition"].id,
                        "relation_type": f"NLI_{classification['label']}",
                        "annotation_id": annotation["id"],
                        "confidence": float(classification["scores"][classification["label"]]),
                        "scoring_method": "local-nli-challenger",
                        "status": "provisional",
                    }
                )
            _bulk_insert(self.session, Annotation, annotation_rows)
            _bulk_insert(self.session, PropositionRelation, relation_rows)
            task.checkpoint = {
                "processed_pairs": min(start + NLI_BATCH, len(pairs)),
                "total": len(pairs),
            }
            task.progress = min(start + NLI_BATCH, len(pairs)) / len(pairs) if pairs else 1
            self.session.commit()
        task.status = "completed"
        task.progress = 1

    def _annotation_row(
        self,
        run: AnalysisRun,
        object_id: str,
        kind: str,
        value: dict[str, Any],
        evidence: list[dict[str, Any]],
        method: str,
        *,
        model: str = "rules-ru-v1",
        model_revision: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": new_id(),
            "snapshot_id": run.snapshot_id,
            "run_id": run.id,
            "object_type": "proposition",
            "object_id": object_id,
            "kind": kind,
            "value": value,
            "evidence": evidence,
            "status": "provisional",
            "raw_confidence": None,
            "calibrated_confidence": None,
            "alternatives": [],
            "provenance": {
                "corpus_snapshot_id": run.snapshot_id,
                "ontology_version": self.settings.ontology_version,
                "codebook_version": run.configuration["codebook_release"],
                "codebook_artifact_hash": run.configuration["codebook_artifact_hash"],
                "pipeline_version": ANALYSIS_VERSION,
                "model_provider": "deterministic" if model == "rules-ru-v1" else "local",
                "model": model,
                "model_revision": model_revision,
                "method": method,
                "analysis_run_id": run.id,
                "created_at": datetime.now(UTC).isoformat(),
            },
        }

    def _latest_snapshot(self, corpus_id: str) -> CorpusSnapshot:
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        return snapshot

    def _latest_run(self, snapshot_id: str, run_type: str) -> AnalysisRun | None:
        return self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.created_at.desc())
        )

    def _run(self, run_id: str, expected_type: str = "reasoning-graph") -> AnalysisRun:
        run = self.session.get(AnalysisRun, run_id)
        if run is None or run.run_type != expected_type:
            raise LookupError(f"{expected_type} run not found")
        return run

    def _tasks(self, run_id: str) -> dict[str, AnalysisTask]:
        return {
            task.task_key: task
            for task in self.session.scalars(
                select(AnalysisTask).where(AnalysisTask.run_id == run_id)
            )
        }
