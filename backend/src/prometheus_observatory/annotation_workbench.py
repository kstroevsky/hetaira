from __future__ import annotations

import hashlib
import heapq
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .codebooks import register_codebooks, release_identity
from .config import get_settings
from .models import (
    AnalysisRun,
    Annotation,
    AnnotationReview,
    AnnotationSet,
    AnnotationSetAnnotation,
    AnnotationUnit,
    CodebookArtifact,
    Conversation,
    Corpus,
    CorpusSnapshot,
    EpisodeMessage,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    Participant,
    ReferenceDriftAssignment,
    ReferenceDriftCheck,
    ReferenceDriftProtocol,
    SegmentationMembership,
    SnapshotMessageRevision,
    SplitUnitPolicy,
    new_id,
)
from .ontology import RunStatus
from .segmentation import SnapshotSegmentationService
from .text import sentence_spans, text_hash
from .workspace import sender_display_name

REVIEW_DECISIONS = {"confirmed", "disputed", "rejected"}
GOLD_TASKS = (
    "dialogue_act",
    "proposition",
    "stance",
    "epistemic_state",
    "grounding",
    "argumentation",
)
CONVERSATION_GRAPH_TASKS = ("reply_target", "discourse_relation")
TONE_TASKS = (
    "tone_key",
    "tone_to_person",
    "tone_of_thing",
    "tone_acts",
    "tone_engagement",
    "tone_politeness",
    "tone_attitude",
    "tone_reaction_move",
    "tone_voice",
    "tone_frame",
    "tone_sticker_move",
)
CENSUS_PROTOCOL = "single_reader_census_v1"
FINAL_ONLY_PROTOCOLS = {"single_final_reference_v1", CENSUS_PROTOCOL}
JUDGMENT_PROTOCOLS = {
    "legacy_review",
    "blind_ab_final_v1",
    "single_final_reference_v1",
    CENSUS_PROTOCOL,
}
DISCOURSE_RELATION_LABELS = {
    "ANSWERS",
    "ELABORATES",
    "CONTRASTS",
    "ACKNOWLEDGES",
    "CORRECTS",
    "CLARIFIES",
    "ACCEPTS",
    "REJECTS",
}
JUDGMENT_STATUSES = {"PRESENT", "ABSENT", "ABSTAIN", "NOT_ANNOTATED"}
JUDGMENT_SLOTS = {"A", "B", "FINAL"}
IDENTITY_DERIVED_GROUPING_KEYS = {
    "semantic_family",
    "concept_family",
    "semantic_cluster_id",
    "proposition_cluster_id",
    "target_proposition_id",
    "target_cluster_id",
    "linked_endpoint_id",
    "endpoint_id",
}
RARE_CUES = {
    "repair": re.compile(r"\b(точнее|поправлюсь|имел[аи]? в виду|не так выразил)\b", re.I),
    "concession": re.compile(r"\b(согласен|согласна|допустим|пусть).{0,80}\bно\b", re.I),
    "attribution": re.compile(r"\b(по словам|считает|утверждает|говорят|якобы)\b", re.I),
    "uncertainty": re.compile(r"\b(возможно|кажется|наверное|не уверен|не уверена)\b", re.I),
    "argument": re.compile(r"\b(потому что|так как|поэтому|следовательно|однако)\b", re.I),
}


class AnnotationWorkbenchService:
    def __init__(
        self,
        session: Session,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self.settings = get_settings()
        self._now = now or (lambda: datetime.now(UTC))

    def create_reference_pilot(self, corpus_id: str) -> AnnotationSet:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus.id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        slug = re.sub(r"[^a-z0-9а-яё]+", "-", corpus.name.casefold()).strip("-")
        return self.create_set(
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            name=f"{slug}-reference-ru-pilot-v1",
            target_size=80,
            codebook_key="foundational-conversation-ru",
            codebook_version="0.1.0",
            seed=f"{corpus.id}:reference-ru-pilot-v1",
            double_annotation_fraction=0.3,
            required_tasks=list(GOLD_TASKS),
            judgment_protocol="blind_ab_final_v1",
            split_policy_required=False,
            require_full_target=True,
            _legacy_frozen_split_contract=True,
        )

    def create_conversation_graph_reference(self, corpus_id: str) -> AnnotationSet:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus.id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        slug = re.sub(r"[^a-z0-9а-яё]+", "-", corpus.name.casefold()).strip("-")
        annotation_set = self.create_set(
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            name=f"{slug}-conversation-graph-reference-v1",
            target_size=min(80, snapshot.message_count),
            codebook_key="conversation-graph-ru",
            codebook_version="0.1.0",
            seed=f"{corpus.id}:conversation-graph-reference-v1",
            double_annotation_fraction=0,
            required_tasks=list(CONVERSATION_GRAPH_TASKS),
            judgment_protocol="single_final_reference_v1",
            split_policy_required=True,
        )
        if annotation_set.sampling_spec.get("split_policy_state") != "frozen":
            units = list(
                self.session.scalars(
                    select(AnnotationUnit).where(
                        AnnotationUnit.annotation_set_id == annotation_set.id
                    )
                )
            )
            conversation_by_unit = {
                unit.id: self.session.get(Message, unit.object_id).conversation_id
                for unit in units
            }
            self.freeze_split_unit_policies(
                annotation_set.id,
                [
                    {
                        "task": task,
                        "generalization_target": "unseen_conversation",
                        "independence_unit": "conversation",
                        "grouping_keys": ["conversation_id"],
                        "unit_groups": {
                            unit_id: {"conversation_id": [conversation_id]}
                            for unit_id, conversation_id in conversation_by_unit.items()
                        },
                        "source_versions": {
                            "snapshot_id": annotation_set.snapshot_id,
                            "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
                        },
                        "identity_versions": {},
                        "claim_scope": "unseen_conversation",
                    }
                    for task in CONVERSATION_GRAPH_TASKS
                ],
            )
        return annotation_set

    def create_set(
        self,
        *,
        corpus_id: str,
        snapshot_id: str,
        name: str,
        target_size: int,
        codebook_key: str,
        codebook_version: str,
        seed: str = "gold-ru-v0",
        double_annotation_fraction: float = 0,
        required_tasks: list[str] | None = None,
        judgment_protocol: str = "legacy_review",
        split_policy_required: bool | None = None,
        require_full_target: bool = False,
        _legacy_frozen_split_contract: bool = False,
    ) -> AnnotationSet:
        corpus = self.session.get(Corpus, corpus_id)
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if corpus is None or snapshot is None or snapshot.corpus_id != corpus_id:
            raise LookupError("corpus or snapshot not found")
        if corpus.language != "ru":
            raise ValueError("gold pilot currently accepts Russian corpora only")
        if not 1 <= target_size <= 1_200:
            raise ValueError("target_size must be between 1 and 1200")
        required_tasks = required_tasks or list(GOLD_TASKS)
        unknown_tasks = (
            set(required_tasks)
            - set(GOLD_TASKS)
            - set(CONVERSATION_GRAPH_TASKS)
            - set(TONE_TASKS)
        )
        if unknown_tasks:
            raise ValueError(f"unknown required tasks: {sorted(unknown_tasks)}")
        if judgment_protocol not in JUDGMENT_PROTOCOLS:
            raise ValueError("unknown judgment protocol")
        existing = self.session.scalar(
            select(AnnotationSet).where(
                AnnotationSet.snapshot_id == snapshot_id,
                AnnotationSet.name == name,
            )
        )
        if existing is not None:
            if existing.status == "draft":
                if (
                    not existing.sampling_spec.get("split_policy_required")
                    and existing.sampling_spec.get("judgment_protocol") != CENSUS_PROTOCOL
                ):
                    self._rebalance_splits(existing)
                self._assign_double_annotation(existing)
                self._create_task_judgments(existing)
                self.session.commit()
            return existing
        if split_policy_required is None:
            split_policy_required = judgment_protocol not in {"legacy_review", CENSUS_PROTOCOL}
        if judgment_protocol == CENSUS_PROTOCOL:
            split_policy_required = False
        if judgment_protocol in {"blind_ab_final_v1", "single_final_reference_v1"}:
            if not split_policy_required and not _legacy_frozen_split_contract:
                raise ValueError(
                    "new blind reference sets require a typed SplitUnitPolicy; "
                    "the legacy split contract is reserved for the frozen Foundation pilot"
                )
            if _legacy_frozen_split_contract and (
                judgment_protocol != "blind_ab_final_v1"
                or codebook_key != "foundational-conversation-ru"
                or codebook_version != "0.1.0"
                or required_tasks != list(GOLD_TASKS)
            ):
                raise ValueError(
                    "the inherited legacy split contract is only valid for the Foundation pilot"
                )
        elif _legacy_frozen_split_contract:
            raise ValueError(
                "the inherited legacy split contract is only valid for the Foundation pilot"
            )
        release, artifact_hash = release_identity(self.session, codebook_key, codebook_version)
        if "@" not in release:
            raise RuntimeError("invalid codebook release identity")
        if self.session.get(CodebookArtifact, artifact_hash) is None:
            register_codebooks(self.session)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "human-annotation",
            selected_messages=min(target_size, snapshot.message_count),
        )
        segmentation_run = SnapshotSegmentationService(self.session).build(snapshot_id)
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot_id,
            run_type="human-annotation",
            status=RunStatus.RUNNING,
            progress=0,
            configuration={
                "annotation_set": name,
                "codebook_release": release,
                "codebook_artifact_hash": artifact_hash,
                "segmentation_run_id": segmentation_run.id,
                "segmentation_fingerprint": segmentation_run.fingerprint,
                "resource_preflight": resource_preflight,
            },
            started_at=self._now(),
        )
        annotation_set = AnnotationSet(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            analysis_run_id=run.id,
            name=name,
            language="ru",
            codebook_key=codebook_key,
            codebook_version=codebook_version,
            codebook_artifact_hash=artifact_hash,
            status="draft",
            target_size=target_size,
            sampling_spec={
                "strategy": "deterministic-stratified-group-balanced-v2",
                "seed": seed,
                "target_size": target_size,
                "split_group": "episode_or_conversation",
                "split_ratio": {"train": 0.6, "development": 0.2, "test": 0.2},
                "double_annotation_fraction": double_annotation_fraction,
                "required_tasks": required_tasks,
                "judgment_protocol": judgment_protocol,
                "split_policy_required": split_policy_required,
                "split_policy_state": "required_unfrozen" if split_policy_required else "legacy",
                "require_full_target": require_full_target,
                "segmentation_run_id": segmentation_run.id,
                "segmentation_fingerprint": segmentation_run.fingerprint,
                "segmentation_algorithm": segmentation_run.algorithm,
                "segmentation_provenance": segmentation_run.legacy_provenance,
                "context_policy": {
                    "previous_turns": 3,
                    "reply_target": True,
                    "next_turns": (
                        1
                        if "tone_reaction_move" in required_tasks
                        else 0
                        if judgment_protocol == CENSUS_PROTOCOL
                        or set(required_tasks) & set(TONE_TASKS)
                        else 1
                    ),
                    "anchor_only_labelable": True,
                },
            },
        )
        self.session.add_all([run, annotation_set])
        self.session.flush()
        if judgment_protocol == CENSUS_PROTOCOL:
            from .tone.census import lottery_sample, snapshot_tone_facts_ready
            from .tone.cues import CODEBOOK_VERSION, CUE_VERSION

            if not snapshot_tone_facts_ready(self.session, corpus_id, snapshot_id):
                raise ValueError(
                    "census lottery requires populated snapshot_tone_facts for this snapshot"
                )
            selected, sampling_diagnostics = lottery_sample(
                self.session,
                corpus_id,
                snapshot_id,
                seed=seed,
                target_size=target_size,
                cue_version=CUE_VERSION,
                codebook_version=CODEBOOK_VERSION,
            )
            candidates = []
            for row in selected:
                message = self.session.get(Message, row["message_id"])
                revision = self.session.get(MessageRevision, row["revision_id"])
                if message is None or revision is None:
                    continue
                membership = self.session.scalar(
                    select(SegmentationMembership).where(
                        SegmentationMembership.segmentation_run_id == segmentation_run.id,
                        SegmentationMembership.message_id == message.id,
                        SegmentationMembership.revision_id == revision.id,
                    )
                )
                candidates.append((message, revision, membership, row["strata"]))
            annotation_set.sampling_spec = {
                **annotation_set.sampling_spec,
                **sampling_diagnostics,
                "cohort_complete": len(candidates) == target_size,
            }
        elif judgment_protocol in {"blind_ab_final_v1", "single_final_reference_v1"}:
            candidates, sampling_diagnostics = self._whole_snapshot_candidates(
                snapshot_id,
                target_size,
                seed,
                segmentation_run_id=segmentation_run.id,
            )
            if require_full_target and len(candidates) != target_size:
                raise ValueError(
                    "reference population does not contain enough eligible Russian-text anchors: "
                    f"required {target_size}, found {len(candidates)}"
                )
            annotation_set.sampling_spec = {
                **annotation_set.sampling_spec,
                **sampling_diagnostics,
                "cohort_complete": len(candidates) == target_size,
            }
        else:
            candidates = [
                (*candidate, self._strata(candidate[0], candidate[1]))
                for candidate in self._candidate_units(
                    snapshot_id,
                    target_size,
                    seed,
                    segmentation_run_id=segmentation_run.id,
                )
            ]
        for ordinal, candidate in enumerate(candidates):
            message, revision, episode_message, strata = candidate
            group_id = (
                message.conversation_id
                if judgment_protocol in FINAL_ONLY_PROTOCOLS
                else episode_message.episode_id
                if episode_message
                else message.conversation_id
            )
            annotation_unit = AnnotationUnit(
                id=new_id(),
                annotation_set_id=annotation_set.id,
                object_type=(
                    "anchor_message" if judgment_protocol == "blind_ab_final_v1" else "message"
                ),
                object_id=message.id,
                revision_id=revision.id,
                group_id=group_id,
                ordinal=ordinal,
                split="census" if judgment_protocol == CENSUS_PROTOCOL else "pending",
                strata=strata,
                status="pending",
            )
            self.session.add(annotation_unit)
        self.session.flush()
        if split_policy_required:
            annotation_set.sampling_spec = {
                **annotation_set.sampling_spec,
                "split_strategy": "typed-policy-pending",
                "actual_split_counts": {"pending": len(candidates)},
            }
        elif judgment_protocol != CENSUS_PROTOCOL:
            self._rebalance_splits(annotation_set)
        else:
            annotation_set.sampling_spec = {
                **annotation_set.sampling_spec,
                "split_strategy": "census",
                "actual_split_counts": {"census": len(candidates)},
            }
        self._assign_double_annotation(annotation_set)
        self._create_task_judgments(annotation_set)
        self.session.commit()
        return annotation_set

    def statistics(self, annotation_set_id: str) -> dict[str, Any]:
        annotation_set = self._set(annotation_set_id)
        if annotation_set.sampling_spec.get("judgment_protocol") in {
            "blind_ab_final_v1",
            "single_final_reference_v1",
            "blind_repeat_v1",
            CENSUS_PROTOCOL,
        }:
            return self._judgment_statistics(annotation_set)
        units = list(
            self.session.scalars(
                select(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                .order_by(AnnotationUnit.ordinal)
            )
        )
        links = list(
            self.session.scalars(
                select(AnnotationSetAnnotation).where(
                    AnnotationSetAnnotation.annotation_set_id == annotation_set.id
                )
            )
        )
        annotations = {
            annotation.id: annotation
            for annotation_id in {link.annotation_id for link in links}
            if (annotation := self.session.get(Annotation, annotation_id)) is not None
        }
        reviews: dict[str, AnnotationReview] = {}
        if annotations:
            for review in self.session.scalars(
                select(AnnotationReview)
                .where(AnnotationReview.annotation_id.in_(annotations))
                .order_by(
                    AnnotationReview.annotation_id,
                    AnnotationReview.reviewed_at.desc(),
                    AnnotationReview.id.desc(),
                )
            ):
                reviews.setdefault(review.annotation_id, review)
        confirmed_by_unit: dict[str, list[Annotation]] = defaultdict(list)
        coverage_by_kind: Counter[str] = Counter()
        agreement_groups: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
        for link in links:
            annotation = annotations.get(link.annotation_id)
            review = reviews.get(link.annotation_id)
            if (
                annotation is None
                or annotation.superseded_by
                or review is None
                or review.decision != "confirmed"
            ):
                continue
            confirmed_by_unit[link.unit_id].append(annotation)
            coverage_by_kind[annotation.kind] += 1
            annotator = str(annotation.provenance.get("model", "unknown"))
            agreement_groups[(link.unit_id, annotation.kind)][annotator] = json.dumps(
                annotation.value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        agreement_total = 0
        agreement_equal = 0
        for values_by_annotator in agreement_groups.values():
            if len(values_by_annotator) < 2:
                continue
            agreement_total += 1
            agreement_equal += int(len(set(values_by_annotator.values())) == 1)
        double_units = [
            unit for unit in units if bool(unit.strata.get("double_annotation_required"))
        ]
        double_completed = 0
        for unit in double_units:
            annotators = {
                str(annotation.provenance.get("model", "unknown"))
                for annotation in confirmed_by_unit.get(unit.id, [])
            }
            double_completed += int(len(annotators) >= 2)
        status_counts = Counter(unit.status for unit in units)
        split_counts = Counter(unit.split for unit in units)
        return {
            "annotation_set_id": annotation_set.id,
            "name": annotation_set.name,
            "status": annotation_set.status,
            "target_size": annotation_set.target_size,
            "total_units": len(units),
            "status_counts": dict(status_counts),
            "split_counts": dict(split_counts),
            "difficult_units": sum(bool(unit.strata.get("difficult")) for unit in units),
            "confirmed_units": len(confirmed_by_unit),
            "coverage_by_kind": dict(coverage_by_kind),
            "double_annotation": {
                "required": len(double_units),
                "completed": double_completed,
                "fraction": annotation_set.sampling_spec.get("double_annotation_fraction", 0),
            },
            "agreement": {
                "comparable_unit_kinds": agreement_total,
                "exact": agreement_equal,
                "raw_rate": agreement_equal / agreement_total if agreement_total else None,
            },
            "freeze_ready": (
                bool(units)
                and len(confirmed_by_unit) == len(units)
                and double_completed == len(double_units)
            ),
            "manifest_hash": annotation_set.manifest_hash,
        }

    def _judgment_statistics(self, annotation_set: AnnotationSet) -> dict[str, Any]:
        units = list(
            self.session.scalars(
                select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == annotation_set.id)
            )
        )
        judgments = list(
            self.session.scalars(
                select(GoldTaskJudgment).where(
                    GoldTaskJudgment.annotation_set_id == annotation_set.id
                )
            )
        )
        links = (
            list(
                self.session.scalars(
                    select(GoldJudgmentAnnotation).where(
                        GoldJudgmentAnnotation.judgment_id.in_(
                            [judgment.id for judgment in judgments]
                        )
                    )
                )
            )
            if judgments
            else []
        )
        annotation_by_id = {
            annotation.id: annotation
            for annotation_id in {link.annotation_id for link in links}
            if (annotation := self.session.get(Annotation, annotation_id)) is not None
        }
        annotations_by_judgment: dict[str, list[Annotation]] = defaultdict(list)
        for link in links:
            annotation = annotation_by_id.get(link.annotation_id)
            if annotation is not None:
                annotations_by_judgment[link.judgment_id].append(annotation)
        by_unit: dict[str, list[GoldTaskJudgment]] = defaultdict(list)
        by_key: dict[tuple[str, str, str], GoldTaskJudgment] = {}
        for judgment in judgments:
            by_unit[judgment.unit_id].append(judgment)
            by_key[(judgment.unit_id, judgment.task, judgment.slot)] = judgment
        required_tasks = list(annotation_set.sampling_spec.get("required_tasks", GOLD_TASKS))
        final_completed_by_task = Counter(
            judgment.task
            for judgment in judgments
            if judgment.slot == "FINAL" and judgment.status != "NOT_ANNOTATED"
        )
        confirmed_units = sum(
            all(
                (judgment := by_key.get((unit.id, task, "FINAL"))) is not None
                and judgment.status != "NOT_ANNOTATED"
                for task in required_tasks
            )
            for unit in units
        )
        double_units = [
            unit for unit in units if bool(unit.strata.get("double_annotation_required"))
        ]
        double_completed = sum(
            all(
                (left := by_key.get((unit.id, task, "A"))) is not None
                and left.status != "NOT_ANNOTATED"
                and (right := by_key.get((unit.id, task, "B"))) is not None
                and right.status != "NOT_ANNOTATED"
                for task in required_tasks
            )
            for unit in double_units
        )
        agreement_by_task: dict[str, dict[str, Any]] = {}
        agreement_total = 0
        agreement_exact = 0
        for task in required_tasks:
            comparable = 0
            exact = 0
            for unit in double_units:
                left = by_key.get((unit.id, task, "A"))
                right = by_key.get((unit.id, task, "B"))
                if (
                    left is None
                    or right is None
                    or left.status == "NOT_ANNOTATED"
                    or right.status == "NOT_ANNOTATED"
                ):
                    continue
                comparable += 1
                exact += int(
                    self._judgment_signature(left, annotations_by_judgment[left.id])
                    == self._judgment_signature(right, annotations_by_judgment[right.id])
                )
            agreement_total += comparable
            agreement_exact += exact
            agreement_by_task[task] = {
                "comparable": comparable,
                "exact": exact,
                "raw_rate": exact / comparable if comparable else None,
            }
        status_counts = Counter(unit.status for unit in units)
        split_counts = Counter(unit.split for unit in units)
        coverage_by_kind = Counter(
            annotation.kind
            for judgment in judgments
            if judgment.slot == "FINAL" and judgment.status == "PRESENT"
            for annotation in annotations_by_judgment[judgment.id]
        )
        return {
            "annotation_set_id": annotation_set.id,
            "name": annotation_set.name,
            "status": annotation_set.status,
            "target_size": annotation_set.target_size,
            "total_units": len(units),
            "status_counts": dict(status_counts),
            "split_counts": dict(split_counts),
            "difficult_units": sum(bool(unit.strata.get("difficult")) for unit in units),
            "confirmed_units": confirmed_units,
            "coverage_by_kind": dict(coverage_by_kind),
            "task_completion": {
                task: {
                    "completed": final_completed_by_task[task],
                    "required": len(units),
                }
                for task in required_tasks
            },
            "double_annotation": {
                "required": len(double_units),
                "completed": double_completed,
                "fraction": annotation_set.sampling_spec.get("double_annotation_fraction", 0),
            },
            "agreement": {
                "comparable_unit_kinds": agreement_total,
                "exact": agreement_exact,
                "raw_rate": (agreement_exact / agreement_total if agreement_total else None),
                "by_task": agreement_by_task,
                "stage": "independent_A_vs_B_pre_adjudication",
            },
            "freeze_ready": bool(units) and confirmed_units == len(units),
            "manifest_hash": annotation_set.manifest_hash,
            "judgment_protocol": annotation_set.sampling_spec.get("judgment_protocol"),
        }

    @staticmethod
    def _judgment_signature(judgment: GoldTaskJudgment, annotations: list[Annotation]) -> str:
        payload = {
            "status": judgment.status,
            "annotations": sorted(
                (
                    {
                        "kind": annotation.kind,
                        "value": annotation.value,
                        "evidence": annotation.evidence,
                    }
                    for annotation in annotations
                ),
                key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True),
            ),
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def create_reference_drift_protocol(
        self,
        annotation_set_id: str,
        *,
        original_slot: str,
        sample_size: int,
        seed: str,
        washout_period_seconds: int,
        cadence_seconds: int,
        first_repeat_after: datetime,
        repeated_codebook_key: str | None = None,
        repeated_codebook_version: str | None = None,
    ) -> ReferenceDriftProtocol:
        source_set = self._set(annotation_set_id)
        if source_set.status != "frozen":
            raise ValueError("reference drift requires a frozen source reference set")
        if original_slot not in JUDGMENT_SLOTS:
            raise ValueError("original_slot must be A, B, or FINAL")
        if sample_size <= 0:
            raise ValueError("sample_size must be chosen explicitly and be positive")
        if washout_period_seconds <= 0:
            raise ValueError("washout_period_seconds must be chosen explicitly and be positive")
        if cadence_seconds <= 0:
            raise ValueError("cadence_seconds must be chosen explicitly and be positive")
        if first_repeat_after.tzinfo is None or first_repeat_after.utcoffset() is None:
            raise ValueError("first_repeat_after must include an explicit timezone")
        first_repeat_after = first_repeat_after.astimezone(UTC)
        repeated_codebook_key = repeated_codebook_key or source_set.codebook_key
        repeated_codebook_version = repeated_codebook_version or source_set.codebook_version
        _release, repeated_artifact_hash = release_identity(
            self.session, repeated_codebook_key, repeated_codebook_version
        )
        if self.session.get(CodebookArtifact, repeated_artifact_hash) is None:
            register_codebooks(self.session)

        source_units = {
            unit.id: unit
            for unit in self.session.scalars(
                select(AnnotationUnit).where(
                    AnnotationUnit.annotation_set_id == source_set.id,
                    AnnotationUnit.split != "test",
                )
            )
        }
        if not source_units:
            raise ValueError("no non-held-out reference units are eligible for sentinels")
        judgments = list(
            self.session.scalars(
                select(GoldTaskJudgment).where(
                    GoldTaskJudgment.annotation_set_id == source_set.id,
                    GoldTaskJudgment.unit_id.in_(source_units),
                    GoldTaskJudgment.slot == original_slot,
                    GoldTaskJudgment.status != "NOT_ANNOTATED",
                    GoldTaskJudgment.annotator.is_not(None),
                    GoldTaskJudgment.submitted_at.is_not(None),
                )
            )
        )
        grouped: dict[tuple[str, str], list[GoldTaskJudgment]] = defaultdict(list)
        for judgment in judgments:
            if judgment.annotator is None or judgment.submitted_at is None:
                continue
            grouped[(judgment.unit_id, judgment.annotator)].append(judgment)
        eligible_groups = sorted(
            grouped.items(),
            key=lambda item: hashlib.sha256(
                f"{seed}:{item[0][0]}:{item[0][1]}".encode()
            ).hexdigest(),
        )
        if sample_size > len(eligible_groups):
            raise ValueError(
                "requested sentinel sample exceeds eligible non-held-out unit/annotator groups"
            )
        selected = eligible_groups[:sample_size]
        latest_original_submission = max(
            judgment.submitted_at
            for _key, group_judgments in selected
            for judgment in group_judgments
            if judgment.submitted_at is not None
        )
        earliest_allowed = self._utc(latest_original_submission) + timedelta(
            seconds=washout_period_seconds
        )
        if first_repeat_after < earliest_allowed:
            raise ValueError(
                "first_repeat_after violates the chosen washout period for the sentinel sample"
            )

        snapshot = self.session.get(CorpusSnapshot, source_set.snapshot_id)
        if snapshot is None:
            raise LookupError("reference set snapshot not found")
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "reference-drift-repeat",
            effective_input_count=len(selected),
            effective_input_unit="annotation_unit_annotator_groups",
            effective_input_basis="selected_reference_drift_repeat_groups",
        )
        protocol_id = new_id()
        repeat_run = AnalysisRun(
            id=new_id(),
            snapshot_id=source_set.snapshot_id,
            run_type="reference-drift-repeat",
            status=RunStatus.RUNNING,
            progress=0,
            configuration={
                "purpose": "blinded_reference_drift_repeat",
                "source_annotation_set_id": source_set.id,
                "reference_drift_protocol_id": protocol_id,
                "original_slot": original_slot,
                "repeated_codebook_key": repeated_codebook_key,
                "repeated_codebook_version": repeated_codebook_version,
                "repeated_codebook_artifact_hash": repeated_artifact_hash,
                "resource_preflight": resource_preflight,
            },
            started_at=self._now(),
        )
        repeat_set = AnnotationSet(
            id=new_id(),
            corpus_id=source_set.corpus_id,
            snapshot_id=source_set.snapshot_id,
            analysis_run_id=repeat_run.id,
            name=f"internal-reference-drift-{protocol_id}",
            language=source_set.language,
            codebook_key=repeated_codebook_key,
            codebook_version=repeated_codebook_version,
            codebook_artifact_hash=repeated_artifact_hash,
            status="draft",
            target_size=len(selected),
            sampling_spec={
                "purpose": "reference_drift_repeat",
                "hidden_from_reference_listing": True,
                "judgment_protocol": "blind_repeat_v1",
                "required_tasks": sorted(
                    {judgment.task for _key, group in selected for judgment in group}
                ),
                "context_policy": source_set.sampling_spec.get("context_policy", {}),
                "source_annotation_set_id": source_set.id,
                "reference_drift_protocol_id": protocol_id,
                "split_policy_required": False,
                "split_policy_state": "not_applicable_sentinel_repeat",
                "evaluation_eligible": False,
            },
        )
        self.session.add_all([repeat_run, repeat_set])
        self.session.flush()

        sentinel_manifest: list[dict[str, Any]] = []
        first_cycle_end = first_repeat_after + timedelta(seconds=cadence_seconds)
        for ordinal, ((source_unit_id, annotator), group_judgments) in enumerate(selected):
            source_unit = source_units[source_unit_id]
            repeat_unit = AnnotationUnit(
                id=new_id(),
                annotation_set_id=repeat_set.id,
                object_type=source_unit.object_type,
                object_id=source_unit.object_id,
                revision_id=source_unit.revision_id,
                group_id=source_unit.group_id,
                ordinal=ordinal,
                split="development",
                strata=dict(source_unit.strata),
                status="pending",
            )
            self.session.add(repeat_unit)
            self.session.flush()
            pairs: list[dict[str, Any]] = []
            for original in sorted(group_judgments, key=lambda item: item.task):
                repeat_judgment = GoldTaskJudgment(
                    id=new_id(),
                    annotation_set_id=repeat_set.id,
                    unit_id=repeat_unit.id,
                    task=original.task,
                    slot="A",
                    stage="drift_repeat_blind",
                    status="NOT_ANNOTATED",
                    provenance={
                        "snapshot_id": repeat_set.snapshot_id,
                        "codebook_key": repeated_codebook_key,
                        "codebook_version": repeated_codebook_version,
                        "codebook_artifact_hash": repeated_artifact_hash,
                        "judgment_protocol": "blind_repeat_v1",
                        "reference_drift_protocol_id": protocol_id,
                        "original_judgment_id": original.id,
                        "cycle_index": 0,
                        "scheduled_repeat_after": first_repeat_after.isoformat(),
                        "scheduled_repeat_before": first_cycle_end.isoformat(),
                    },
                )
                self.session.add(repeat_judgment)
                pairs.append(
                    {
                        "task": original.task,
                        "original_judgment_id": original.id,
                        "repeat_judgment_id": repeat_judgment.id,
                    }
                )
            sentinel_manifest.append(
                {
                    "source_unit_id": source_unit.id,
                    "repeat_unit_id": repeat_unit.id,
                    "source_revision_id": source_unit.revision_id,
                    "source_object_id": source_unit.object_id,
                    "original_annotator_identity": annotator,
                    "original_slot": original_slot,
                    "source_split": source_unit.split,
                    "judgment_pairs": pairs,
                }
            )
        protocol_payload = {
            "source_annotation_set_id": source_set.id,
            "repeat_annotation_set_id": repeat_set.id,
            "seed": seed,
            "original_codebook_key": source_set.codebook_key,
            "original_codebook_version": source_set.codebook_version,
            "original_codebook_artifact_hash": source_set.codebook_artifact_hash,
            "repeated_codebook_key": repeated_codebook_key,
            "repeated_codebook_version": repeated_codebook_version,
            "repeated_codebook_artifact_hash": repeated_artifact_hash,
            "washout_period_seconds": washout_period_seconds,
            "cadence_seconds": cadence_seconds,
            "first_repeat_after": first_repeat_after.isoformat(),
            "original_slot": original_slot,
            "sentinel_manifest": sentinel_manifest,
        }
        manifest_hash = hashlib.sha256(
            json.dumps(protocol_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        protocol = ReferenceDriftProtocol(
            id=protocol_id,
            source_annotation_set_id=source_set.id,
            repeat_annotation_set_id=repeat_set.id,
            seed=seed,
            original_codebook_key=source_set.codebook_key,
            original_codebook_version=source_set.codebook_version,
            original_codebook_artifact_hash=source_set.codebook_artifact_hash,
            repeated_codebook_key=repeated_codebook_key,
            repeated_codebook_version=repeated_codebook_version,
            repeated_codebook_artifact_hash=repeated_artifact_hash,
            washout_period_seconds=washout_period_seconds,
            cadence_seconds=cadence_seconds,
            first_repeat_after=first_repeat_after,
            sentinel_manifest=sentinel_manifest,
            manifest_hash=manifest_hash,
            frozen_at=self._now(),
        )
        self.session.add(protocol)
        # Persist the frozen protocol and its cycle-0 repeat judgments before the
        # assignment rows that reference both. SQLite does not reliably derive
        # flush ordering here from scalar foreign-key ids alone.
        self.session.flush()
        for entry in sentinel_manifest:
            for pair in entry["judgment_pairs"]:
                assignment_payload = {
                    "protocol_id": protocol.id,
                    "cycle_index": 0,
                    "original_judgment_id": pair["original_judgment_id"],
                    "repeat_annotation_set_id": repeat_set.id,
                    "repeat_unit_id": entry["repeat_unit_id"],
                    "repeated_judgment_id": pair["repeat_judgment_id"],
                    "original_annotator_identity": entry["original_annotator_identity"],
                    "scheduled_repeat_after": first_repeat_after.isoformat(),
                    "scheduled_repeat_before": first_cycle_end.isoformat(),
                }
                self.session.add(
                    ReferenceDriftAssignment(
                        id=new_id(),
                        protocol_id=protocol.id,
                        cycle_index=0,
                        original_judgment_id=str(pair["original_judgment_id"]),
                        repeat_annotation_set_id=repeat_set.id,
                        repeat_unit_id=str(entry["repeat_unit_id"]),
                        repeated_judgment_id=str(pair["repeat_judgment_id"]),
                        original_annotator_identity=str(entry["original_annotator_identity"]),
                        scheduled_repeat_after=first_repeat_after,
                        scheduled_repeat_before=first_cycle_end,
                        content_hash=hashlib.sha256(
                            json.dumps(
                                assignment_payload,
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode()
                        ).hexdigest(),
                    )
                )
        self.session.commit()
        return protocol

    def advance_reference_drift_protocol(
        self,
        protocol_id: str,
        *,
        at: datetime | None = None,
    ) -> dict[str, Any]:
        protocol = self.session.get(ReferenceDriftProtocol, protocol_id)
        if protocol is None:
            raise LookupError("reference drift protocol not found")
        now = at or self._now()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("reference drift advance time must include a timezone")
        now = now.astimezone(UTC)
        missed = self.record_missed_reference_drift_checks(protocol.id, at=now)
        cycle_index = self._reference_drift_cycle_index(protocol, now)
        if cycle_index is None:
            return {
                "protocol_id": protocol.id,
                "status": "NOT_STARTED",
                "cycle_index": None,
                "scheduled_repeat_after": None,
                "scheduled_repeat_before": None,
                "assignments_created": 0,
                "assignments_available": 0,
                "missed_checks_created": len(missed),
            }
        before = len(self._reference_drift_assignments(protocol.id, cycle_index))
        assignments = self._materialize_reference_drift_cycle(protocol, cycle_index)
        scheduled_after, scheduled_before = self._reference_drift_cycle_bounds(
            protocol, cycle_index
        )
        return {
            "protocol_id": protocol.id,
            "status": "ACTIVE_CYCLE",
            "cycle_index": cycle_index,
            "scheduled_repeat_after": scheduled_after,
            "scheduled_repeat_before": scheduled_before,
            "assignments_created": len(assignments) - before,
            "assignments_available": len(assignments),
            "missed_checks_created": len(missed),
        }

    def _materialize_reference_drift_cycle(
        self,
        protocol: ReferenceDriftProtocol,
        cycle_index: int,
    ) -> list[ReferenceDriftAssignment]:
        if cycle_index < 0:
            raise ValueError("reference drift cycle index cannot be negative")
        existing = self._reference_drift_assignments(protocol.id, cycle_index)
        if existing:
            return existing
        scheduled_after, scheduled_before = self._reference_drift_cycle_bounds(
            protocol, cycle_index
        )
        if cycle_index == 0:
            for entry in protocol.sentinel_manifest:
                for pair in entry.get("judgment_pairs", []):
                    repeated = self.session.get(
                        GoldTaskJudgment, str(pair["repeat_judgment_id"])
                    )
                    if repeated is None:
                        raise RuntimeError("initial reference drift repeat judgment is missing")
                    self._add_reference_drift_assignment(
                        protocol=protocol,
                        cycle_index=0,
                        original_judgment_id=str(pair["original_judgment_id"]),
                        repeat_annotation_set_id=repeated.annotation_set_id,
                        repeat_unit_id=repeated.unit_id,
                        repeated_judgment_id=repeated.id,
                        original_annotator_identity=str(
                            entry["original_annotator_identity"]
                        ),
                        scheduled_after=scheduled_after,
                        scheduled_before=scheduled_before,
                    )
            self.session.commit()
            return self._reference_drift_assignments(protocol.id, cycle_index)

        source_set = self._set(protocol.source_annotation_set_id)
        snapshot = self.session.get(CorpusSnapshot, source_set.snapshot_id)
        if snapshot is None:
            raise LookupError("reference set snapshot not found")
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "reference-drift-repeat",
            effective_input_count=len(protocol.sentinel_manifest),
            effective_input_unit="annotation_unit_annotator_groups",
            effective_input_basis="scheduled_reference_drift_repeat_cycle",
        )
        original_judgments = {
            str(pair["original_judgment_id"]): original
            for entry in protocol.sentinel_manifest
            for pair in entry.get("judgment_pairs", [])
            if (
                original := self.session.get(
                    GoldTaskJudgment, str(pair["original_judgment_id"])
                )
            )
            is not None
        }
        expected_originals = sum(
            len(entry.get("judgment_pairs", [])) for entry in protocol.sentinel_manifest
        )
        if len(original_judgments) != expected_originals:
            raise RuntimeError("reference drift source judgment is missing")
        repeat_run = AnalysisRun(
            id=new_id(),
            snapshot_id=source_set.snapshot_id,
            run_type="reference-drift-repeat",
            status=RunStatus.RUNNING,
            progress=0,
            configuration={
                "purpose": "blinded_reference_drift_repeat",
                "source_annotation_set_id": source_set.id,
                "reference_drift_protocol_id": protocol.id,
                "cycle_index": cycle_index,
                "scheduled_repeat_after": scheduled_after.isoformat(),
                "scheduled_repeat_before": scheduled_before.isoformat(),
                "repeated_codebook_key": protocol.repeated_codebook_key,
                "repeated_codebook_version": protocol.repeated_codebook_version,
                "repeated_codebook_artifact_hash": protocol.repeated_codebook_artifact_hash,
                "resource_preflight": resource_preflight,
            },
            started_at=self._now(),
        )
        repeat_set = AnnotationSet(
            id=new_id(),
            corpus_id=source_set.corpus_id,
            snapshot_id=source_set.snapshot_id,
            analysis_run_id=repeat_run.id,
            name=f"internal-reference-drift-{protocol.id}-cycle-{cycle_index}",
            language=source_set.language,
            codebook_key=protocol.repeated_codebook_key,
            codebook_version=protocol.repeated_codebook_version,
            codebook_artifact_hash=protocol.repeated_codebook_artifact_hash,
            status="draft",
            target_size=len(protocol.sentinel_manifest),
            sampling_spec={
                "purpose": "reference_drift_repeat",
                "hidden_from_reference_listing": True,
                "judgment_protocol": "blind_repeat_v1",
                "required_tasks": sorted(
                    {judgment.task for judgment in original_judgments.values()}
                ),
                "context_policy": source_set.sampling_spec.get("context_policy", {}),
                "source_annotation_set_id": source_set.id,
                "reference_drift_protocol_id": protocol.id,
                "cycle_index": cycle_index,
                "scheduled_repeat_after": scheduled_after.isoformat(),
                "scheduled_repeat_before": scheduled_before.isoformat(),
                "split_policy_required": False,
                "split_policy_state": "not_applicable_sentinel_repeat",
                "evaluation_eligible": False,
            },
        )
        self.session.add_all([repeat_run, repeat_set])
        self.session.flush()
        for ordinal, entry in enumerate(protocol.sentinel_manifest):
            source_unit = self.session.get(AnnotationUnit, str(entry["source_unit_id"]))
            if source_unit is None:
                raise RuntimeError("reference drift source unit is missing")
            repeat_unit = AnnotationUnit(
                id=new_id(),
                annotation_set_id=repeat_set.id,
                object_type=source_unit.object_type,
                object_id=source_unit.object_id,
                revision_id=source_unit.revision_id,
                group_id=source_unit.group_id,
                ordinal=ordinal,
                split="development",
                strata=dict(source_unit.strata),
                status="pending",
            )
            self.session.add(repeat_unit)
            self.session.flush()
            for pair in entry.get("judgment_pairs", []):
                original = original_judgments[str(pair["original_judgment_id"])]
                repeated = GoldTaskJudgment(
                    id=new_id(),
                    annotation_set_id=repeat_set.id,
                    unit_id=repeat_unit.id,
                    task=original.task,
                    slot="A",
                    stage="drift_repeat_blind",
                    status="NOT_ANNOTATED",
                    provenance={
                        "snapshot_id": repeat_set.snapshot_id,
                        "codebook_key": protocol.repeated_codebook_key,
                        "codebook_version": protocol.repeated_codebook_version,
                        "codebook_artifact_hash": protocol.repeated_codebook_artifact_hash,
                        "judgment_protocol": "blind_repeat_v1",
                        "reference_drift_protocol_id": protocol.id,
                        "original_judgment_id": original.id,
                        "cycle_index": cycle_index,
                        "scheduled_repeat_after": scheduled_after.isoformat(),
                        "scheduled_repeat_before": scheduled_before.isoformat(),
                    },
                )
                self.session.add(repeated)
                self.session.flush()
                self._add_reference_drift_assignment(
                    protocol=protocol,
                    cycle_index=cycle_index,
                    original_judgment_id=original.id,
                    repeat_annotation_set_id=repeat_set.id,
                    repeat_unit_id=repeat_unit.id,
                    repeated_judgment_id=repeated.id,
                    original_annotator_identity=str(entry["original_annotator_identity"]),
                    scheduled_after=scheduled_after,
                    scheduled_before=scheduled_before,
                )
        self.session.commit()
        return self._reference_drift_assignments(protocol.id, cycle_index)

    def _add_reference_drift_assignment(
        self,
        *,
        protocol: ReferenceDriftProtocol,
        cycle_index: int,
        original_judgment_id: str,
        repeat_annotation_set_id: str,
        repeat_unit_id: str,
        repeated_judgment_id: str,
        original_annotator_identity: str,
        scheduled_after: datetime,
        scheduled_before: datetime,
    ) -> ReferenceDriftAssignment:
        payload = {
            "protocol_id": protocol.id,
            "cycle_index": cycle_index,
            "original_judgment_id": original_judgment_id,
            "repeat_annotation_set_id": repeat_annotation_set_id,
            "repeat_unit_id": repeat_unit_id,
            "repeated_judgment_id": repeated_judgment_id,
            "original_annotator_identity": original_annotator_identity,
            "scheduled_repeat_after": scheduled_after.isoformat(),
            "scheduled_repeat_before": scheduled_before.isoformat(),
        }
        assignment = ReferenceDriftAssignment(
            id=new_id(),
            protocol_id=protocol.id,
            cycle_index=cycle_index,
            original_judgment_id=original_judgment_id,
            repeat_annotation_set_id=repeat_annotation_set_id,
            repeat_unit_id=repeat_unit_id,
            repeated_judgment_id=repeated_judgment_id,
            original_annotator_identity=original_annotator_identity,
            scheduled_repeat_after=scheduled_after,
            scheduled_repeat_before=scheduled_before,
            content_hash=hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        )
        self.session.add(assignment)
        return assignment

    def _reference_drift_assignments(
        self,
        protocol_id: str,
        cycle_index: int,
    ) -> list[ReferenceDriftAssignment]:
        return list(
            self.session.scalars(
                select(ReferenceDriftAssignment)
                .where(
                    ReferenceDriftAssignment.protocol_id == protocol_id,
                    ReferenceDriftAssignment.cycle_index == cycle_index,
                )
                .order_by(
                    ReferenceDriftAssignment.repeat_unit_id,
                    ReferenceDriftAssignment.original_judgment_id,
                )
            )
        )

    @staticmethod
    def _reference_drift_cycle_bounds(
        protocol: ReferenceDriftProtocol,
        cycle_index: int,
    ) -> tuple[datetime, datetime]:
        if cycle_index < 0:
            raise ValueError("reference drift cycle index cannot be negative")
        scheduled_after = AnnotationWorkbenchService._utc(
            protocol.first_repeat_after
        ) + timedelta(seconds=protocol.cadence_seconds * cycle_index)
        return scheduled_after, scheduled_after + timedelta(seconds=protocol.cadence_seconds)

    @staticmethod
    def _reference_drift_cycle_index(
        protocol: ReferenceDriftProtocol,
        at: datetime,
    ) -> int | None:
        first_repeat_after = AnnotationWorkbenchService._utc(protocol.first_repeat_after)
        if at < first_repeat_after:
            return None
        elapsed_seconds = (at - first_repeat_after).total_seconds()
        return int(elapsed_seconds // protocol.cadence_seconds)

    def next_blind_reference_item(
        self,
        annotation_set_id: str,
        *,
        annotator: str,
        at: datetime | None = None,
        unit_ids: list[str] | None = None,
    ) -> dict[str, Any] | None:
        source_set = self._set(annotation_set_id)
        annotator = annotator.strip()
        if not annotator:
            raise ValueError("blind queue requires an explicit annotator identity")
        now = at or self._now()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("blind queue time must include a timezone")
        now = now.astimezone(UTC)
        protocols = list(
            self.session.scalars(
                select(ReferenceDriftProtocol)
                .where(
                    ReferenceDriftProtocol.source_annotation_set_id == source_set.id,
                    ReferenceDriftProtocol.first_repeat_after <= now,
                )
                .order_by(ReferenceDriftProtocol.first_repeat_after, ReferenceDriftProtocol.id)
            )
        )
        for protocol in protocols:
            cycle_index = self._reference_drift_cycle_index(protocol, now)
            if cycle_index is None:
                continue
            assignments = self._reference_drift_assignments(protocol.id, cycle_index)
            if cycle_index == 0 and not assignments:
                for entry in protocol.sentinel_manifest:
                    if entry.get("original_annotator_identity") != annotator:
                        continue
                    source_unit_id = str(entry["source_unit_id"])
                    if unit_ids is not None and source_unit_id not in unit_ids:
                        continue
                    repeat_unit_id = str(entry["repeat_unit_id"])
                    pending = any(
                        (
                            repeated := self.session.get(
                                GoldTaskJudgment, str(pair["repeat_judgment_id"])
                            )
                        )
                        is not None
                        and repeated.status == "NOT_ANNOTATED"
                        for pair in entry.get("judgment_pairs", [])
                    )
                    if not pending:
                        continue
                    context = self.unit_context(repeat_unit_id, "A")
                    return {
                        key: value
                        for key, value in context.items()
                        if key not in {"annotation_set_id", "split", "strata"}
                    }
            for assignment in assignments:
                if assignment.original_annotator_identity != annotator:
                    continue
                original = self.session.get(
                    GoldTaskJudgment, assignment.original_judgment_id
                )
                if original is None:
                    raise RuntimeError("reference drift source judgment is missing")
                if unit_ids is not None and original.unit_id not in unit_ids:
                    continue
                repeated = self.session.get(
                    GoldTaskJudgment, assignment.repeated_judgment_id
                )
                if repeated is None:
                    raise RuntimeError("reference drift repeat judgment is missing")
                if repeated.status != "NOT_ANNOTATED":
                    continue
                context = self.unit_context(assignment.repeat_unit_id, repeated.slot)
                return {
                    key: value
                    for key, value in context.items()
                    if key not in {"annotation_set_id", "split", "strata"}
                }
        if source_set.status != "draft":
            return None
        self._require_split_policy_frozen(source_set)
        protocol = source_set.sampling_spec.get("judgment_protocol")
        candidate_slots = ["FINAL"] if protocol in FINAL_ONLY_PROTOCOLS else ["A", "B"]
        if unit_ids is not None and not unit_ids:
            return None
        pending_query = select(GoldTaskJudgment).where(
            GoldTaskJudgment.annotation_set_id == source_set.id,
            GoldTaskJudgment.slot.in_(candidate_slots),
            GoldTaskJudgment.status == "NOT_ANNOTATED",
        )
        if unit_ids is not None:
            pending_query = pending_query.where(GoldTaskJudgment.unit_id.in_(unit_ids))
        pending_judgments = list(
            self.session.scalars(
                pending_query.order_by(GoldTaskJudgment.created_at, GoldTaskJudgment.id)
            )
        )
        if unit_ids is not None:
            queue_order = {unit_id: ordinal for ordinal, unit_id in enumerate(unit_ids)}
            pending_judgments.sort(
                key=lambda judgment: queue_order.get(judgment.unit_id, len(queue_order))
            )
        normal_judgment = None
        for candidate in pending_judgments:
            if candidate.slot not in {"A", "B"}:
                normal_judgment = candidate
                break
            other_slot = "B" if candidate.slot == "A" else "A"
            counterpart = self.session.scalar(
                select(GoldTaskJudgment).where(
                    GoldTaskJudgment.unit_id == candidate.unit_id,
                    GoldTaskJudgment.task == candidate.task,
                    GoldTaskJudgment.slot == other_slot,
                )
            )
            if counterpart is None or counterpart.annotator != annotator:
                normal_judgment = candidate
                break
        if normal_judgment is None:
            return None
        context = self.unit_context(normal_judgment.unit_id, normal_judgment.slot)
        return {
            key: value
            for key, value in context.items()
            if key not in {"annotation_set_id", "split", "strata"}
        }

    def reference_drift_pair(
        self,
        protocol_id: str,
        repeated_judgment_id: str,
    ) -> dict[str, Any]:
        protocol = self.session.get(ReferenceDriftProtocol, protocol_id)
        repeated = self.session.get(GoldTaskJudgment, repeated_judgment_id)
        if protocol is None or repeated is None:
            raise LookupError("reference drift protocol or repeated judgment not found")
        assignment = self.session.scalar(
            select(ReferenceDriftAssignment).where(
                ReferenceDriftAssignment.protocol_id == protocol.id,
                ReferenceDriftAssignment.repeated_judgment_id == repeated.id,
            )
        )
        if assignment is None:
            legacy_entry = next(
                (
                    (entry, pair)
                    for entry in protocol.sentinel_manifest
                    for pair in entry.get("judgment_pairs", [])
                    if pair.get("repeat_judgment_id") == repeated.id
                ),
                None,
            )
            if legacy_entry is None:
                raise ValueError("repeated judgment does not belong to this drift protocol")
            manifest_entry, pair_entry = legacy_entry
            cycle_index = 0
            original_judgment_id = str(pair_entry["original_judgment_id"])
            repeat_unit_id = str(manifest_entry["repeat_unit_id"])
            original_annotator_identity = str(
                manifest_entry["original_annotator_identity"]
            )
            scheduled_after, scheduled_before = self._reference_drift_cycle_bounds(
                protocol, 0
            )
        else:
            cycle_index = assignment.cycle_index
            original_judgment_id = assignment.original_judgment_id
            repeat_unit_id = assignment.repeat_unit_id
            original_annotator_identity = assignment.original_annotator_identity
            scheduled_after = self._utc(assignment.scheduled_repeat_after)
            scheduled_before = self._utc(assignment.scheduled_repeat_before)
        if repeated.status == "NOT_ANNOTATED" or repeated.submitted_at is None:
            raise ValueError(
                "paired results remain hidden until the repeat is independently submitted"
            )
        original = self.session.get(GoldTaskJudgment, original_judgment_id)
        if original is None or original.status == "NOT_ANNOTATED" or original.submitted_at is None:
            raise RuntimeError("reference drift original judgment is incomplete")
        if original.annotator != original_annotator_identity:
            raise RuntimeError("reference drift original annotator identity changed")
        original_unit = self.session.get(AnnotationUnit, original.unit_id)
        repeated_unit = self.session.get(AnnotationUnit, repeat_unit_id)
        if original_unit is None or repeated_unit is None:
            raise RuntimeError("reference drift source or repeat unit is missing")
        source_identity = (
            original_unit.object_type,
            original_unit.object_id,
            original_unit.revision_id,
            original_unit.group_id,
        )
        repeated_identity = (
            repeated_unit.object_type,
            repeated_unit.object_id,
            repeated_unit.revision_id,
            repeated_unit.group_id,
        )
        if source_identity != repeated_identity:
            raise RuntimeError("reference drift repeat source identity changed")
        original_annotations = self._judgment_annotations(original.id)
        repeated_annotations = self._judgment_annotations(repeated.id)
        exact_match = self._judgment_signature(
            original, original_annotations
        ) == self._judgment_signature(
            repeated,
            repeated_annotations,
        )
        original_endpoints = self._judgment_endpoint_signature(original_annotations)
        repeated_endpoints = self._judgment_endpoint_signature(repeated_annotations)
        endpoint_match = (
            original_endpoints == repeated_endpoints
            if original_endpoints is not None or repeated_endpoints is not None
            else None
        )
        original_submitted_at = self._utc(original.submitted_at)
        repeated_submitted_at = self._utc(repeated.submitted_at)
        earliest_allowed = original_submitted_at + timedelta(
            seconds=protocol.washout_period_seconds
        )
        eligibility_reasons: list[str] = []
        if repeated_submitted_at < earliest_allowed:
            eligibility_reasons.append("washout_not_met")
        if repeated_submitted_at < scheduled_after:
            eligibility_reasons.append("scheduled_repetition_early")
        if repeated_submitted_at >= scheduled_before:
            eligibility_reasons.append("scheduled_repetition_missed")
        if repeated.annotator != original_annotator_identity:
            eligibility_reasons.append("annotator_identity_changed")
        return {
            "protocol_id": protocol.id,
            "cycle_index": cycle_index,
            "scheduled_repeat_after": scheduled_after,
            "scheduled_repeat_before": scheduled_before,
            "original_judgment": self._judgment_payload(original),
            "repeated_judgment": self._judgment_payload(repeated),
            "washout_period_seconds": protocol.washout_period_seconds,
            "original_codebook_version": (
                f"{protocol.original_codebook_key}@{protocol.original_codebook_version}"
            ),
            "repeated_codebook_version": (
                f"{protocol.repeated_codebook_key}@{protocol.repeated_codebook_version}"
            ),
            "original_annotator_identity": original.annotator,
            "repeated_annotator_identity": repeated.annotator,
            "exact_match": exact_match,
            "endpoint_match": endpoint_match,
            "eligibility_status": "ELIGIBLE" if not eligibility_reasons else "INELIGIBLE",
            "eligibility_reasons": eligibility_reasons,
        }

    def finalize_reference_drift_check(
        self,
        protocol_id: str,
        repeated_judgment_id: str,
        *,
        disagreement_reason: str | None,
    ) -> ReferenceDriftCheck:
        existing = self.session.scalar(
            select(ReferenceDriftCheck).where(
                ReferenceDriftCheck.protocol_id == protocol_id,
                ReferenceDriftCheck.repeated_judgment_id == repeated_judgment_id,
            )
        )
        if existing is not None:
            return existing
        pair = self.reference_drift_pair(protocol_id, repeated_judgment_id)
        disagreement = disagreement_reason.strip() if disagreement_reason else None
        if (pair["exact_match"] is False or pair["endpoint_match"] is False) and not disagreement:
            raise ValueError("a disagreement reason is required after paired results are revealed")
        original_payload = pair["original_judgment"]
        repeated_payload = pair["repeated_judgment"]
        repeated = self.session.get(GoldTaskJudgment, repeated_judgment_id)
        if repeated is None or repeated.submitted_at is None:
            raise RuntimeError("submitted repeated judgment disappeared")
        payload = {
            "protocol_id": protocol_id,
            "cycle_index": pair["cycle_index"],
            "scheduled_repeat_after": pair["scheduled_repeat_after"].isoformat(),
            "scheduled_repeat_before": pair["scheduled_repeat_before"].isoformat(),
            "original_judgment_id": original_payload["id"],
            "repeated_judgment_id": repeated_payload["id"],
            "washout_period_seconds": pair["washout_period_seconds"],
            "original_codebook_version": pair["original_codebook_version"],
            "repeated_codebook_version": pair["repeated_codebook_version"],
            "original_annotator_identity": pair["original_annotator_identity"],
            "repeated_annotator_identity": pair["repeated_annotator_identity"],
            "eligibility_status": pair["eligibility_status"],
            "exact_match": pair["exact_match"],
            "endpoint_match": pair["endpoint_match"],
            "disagreement_reason": disagreement,
            "repeated_submitted_at": repeated.submitted_at.isoformat(),
            "eligibility_reasons": pair["eligibility_reasons"],
        }
        content_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        check = ReferenceDriftCheck(
            id=new_id(),
            protocol_id=protocol_id,
            original_judgment_id=str(original_payload["id"]),
            repeated_judgment_id=str(repeated_payload["id"]),
            cycle_index=int(pair["cycle_index"]),
            scheduled_repeat_after=pair["scheduled_repeat_after"],
            scheduled_repeat_before=pair["scheduled_repeat_before"],
            washout_period_seconds=int(pair["washout_period_seconds"]),
            original_codebook_version=str(pair["original_codebook_version"]),
            repeated_codebook_version=str(pair["repeated_codebook_version"]),
            original_annotator_identity=str(pair["original_annotator_identity"]),
            repeated_annotator_identity=(
                str(pair["repeated_annotator_identity"])
                if pair["repeated_annotator_identity"] is not None
                else None
            ),
            eligibility_status=str(pair["eligibility_status"]),
            exact_match=bool(pair["exact_match"]),
            endpoint_match=pair["endpoint_match"],
            eligibility_reasons=list(pair["eligibility_reasons"]),
            disagreement_reason=disagreement,
            repeated_submitted_at=repeated.submitted_at,
            content_hash=content_hash,
        )
        self.session.add(check)
        self.session.commit()
        return check

    def record_missed_reference_drift_checks(
        self,
        protocol_id: str,
        *,
        at: datetime | None = None,
    ) -> list[ReferenceDriftCheck]:
        protocol = self.session.get(ReferenceDriftProtocol, protocol_id)
        if protocol is None:
            raise LookupError("reference drift protocol not found")
        now = at or self._now()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("drift check time must include a timezone")
        now = now.astimezone(UTC)
        if not self._reference_drift_assignments(protocol.id, 0):
            self._materialize_reference_drift_cycle(protocol, 0)
        expired_assignments = list(
            self.session.scalars(
                select(ReferenceDriftAssignment)
                .where(
                    ReferenceDriftAssignment.protocol_id == protocol.id,
                    ReferenceDriftAssignment.scheduled_repeat_before <= now,
                )
                .order_by(
                    ReferenceDriftAssignment.cycle_index,
                    ReferenceDriftAssignment.repeat_unit_id,
                    ReferenceDriftAssignment.original_judgment_id,
                )
            )
        )
        created: list[ReferenceDriftCheck] = []
        for assignment in expired_assignments:
            repeated = self.session.get(
                GoldTaskJudgment, assignment.repeated_judgment_id
            )
            if repeated is None:
                raise RuntimeError("reference drift repeat judgment is missing")
            if repeated.status != "NOT_ANNOTATED":
                continue
            existing = self.session.scalar(
                select(ReferenceDriftCheck).where(
                    ReferenceDriftCheck.protocol_id == protocol.id,
                    ReferenceDriftCheck.repeated_judgment_id == repeated.id,
                )
            )
            if existing is not None:
                continue
            if assignment.cycle_index == 0:
                legacy_incomplete = self.session.scalar(
                    select(ReferenceDriftCheck).where(
                        ReferenceDriftCheck.protocol_id == protocol.id,
                        ReferenceDriftCheck.original_judgment_id
                        == assignment.original_judgment_id,
                        ReferenceDriftCheck.repeated_judgment_id.is_(None),
                        ReferenceDriftCheck.cycle_index.is_(None),
                        ReferenceDriftCheck.eligibility_status == "INCOMPLETE",
                    )
                )
                if legacy_incomplete is not None:
                    continue
            original = self.session.get(
                GoldTaskJudgment, assignment.original_judgment_id
            )
            if original is None or original.annotator is None:
                raise RuntimeError("reference drift original judgment is missing")
            scheduled_after = self._utc(assignment.scheduled_repeat_after)
            scheduled_before = self._utc(assignment.scheduled_repeat_before)
            eligibility_reasons = ["scheduled_repetition_missed"]
            payload = {
                "protocol_id": protocol.id,
                "cycle_index": assignment.cycle_index,
                "scheduled_repeat_after": scheduled_after.isoformat(),
                "scheduled_repeat_before": scheduled_before.isoformat(),
                "original_judgment_id": original.id,
                "repeated_judgment_id": repeated.id,
                "eligibility_status": "INCOMPLETE",
                "eligibility_reasons": eligibility_reasons,
            }
            check = ReferenceDriftCheck(
                id=new_id(),
                protocol_id=protocol.id,
                original_judgment_id=original.id,
                repeated_judgment_id=repeated.id,
                cycle_index=assignment.cycle_index,
                scheduled_repeat_after=scheduled_after,
                scheduled_repeat_before=scheduled_before,
                washout_period_seconds=protocol.washout_period_seconds,
                original_codebook_version=(
                    f"{protocol.original_codebook_key}@{protocol.original_codebook_version}"
                ),
                repeated_codebook_version=(
                    f"{protocol.repeated_codebook_key}@{protocol.repeated_codebook_version}"
                ),
                original_annotator_identity=assignment.original_annotator_identity,
                repeated_annotator_identity=None,
                eligibility_status="INCOMPLETE",
                exact_match=None,
                endpoint_match=None,
                eligibility_reasons=eligibility_reasons,
                disagreement_reason="scheduled_repetition_missed",
                repeated_submitted_at=None,
                content_hash=hashlib.sha256(
                    json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
            )
            self.session.add(check)
            created.append(check)
        self.session.commit()
        return created

    def reference_drift_summary(self, protocol_id: str) -> dict[str, Any]:
        protocol = self.session.get(ReferenceDriftProtocol, protocol_id)
        if protocol is None:
            raise LookupError("reference drift protocol not found")
        checks = list(
            self.session.scalars(
                select(ReferenceDriftCheck)
                .where(ReferenceDriftCheck.protocol_id == protocol.id)
                .order_by(ReferenceDriftCheck.created_at, ReferenceDriftCheck.id)
            )
        )
        eligible = [check for check in checks if check.eligibility_status == "ELIGIBLE"]
        assignments = list(
            self.session.scalars(
                select(ReferenceDriftAssignment)
                .where(ReferenceDriftAssignment.protocol_id == protocol.id)
                .order_by(
                    ReferenceDriftAssignment.cycle_index,
                    ReferenceDriftAssignment.repeat_unit_id,
                    ReferenceDriftAssignment.original_judgment_id,
                )
            )
        )

        def repeated_unit_ids(rows: list[ReferenceDriftCheck]) -> set[str]:
            unit_ids: set[str] = set()
            for row in rows:
                if row.repeated_judgment_id is None:
                    continue
                repeated = self.session.get(GoldTaskJudgment, row.repeated_judgment_id)
                if repeated is not None:
                    unit_ids.add(repeated.unit_id)
            return unit_ids

        def stability(rows: list[ReferenceDriftCheck]) -> dict[str, Any]:
            endpoint_rows = [row for row in rows if row.endpoint_match is not None]
            return {
                "eligible_repeated_units": len(repeated_unit_ids(rows)),
                "eligible_repeated_judgments": len(rows),
                "exact_matches": sum(row.exact_match is True for row in rows),
                "exact_stability": (
                    sum(row.exact_match is True for row in rows) / len(rows) if rows else None
                ),
                "endpoint_comparable": len(endpoint_rows),
                "endpoint_matches": sum(row.endpoint_match is True for row in endpoint_rows),
                "endpoint_stability": (
                    sum(row.endpoint_match is True for row in endpoint_rows) / len(endpoint_rows)
                    if endpoint_rows
                    else None
                ),
            }

        within_codebook = [
            check
            for check in eligible
            if check.original_annotator_identity == check.repeated_annotator_identity
            and check.original_codebook_version == check.repeated_codebook_version
        ]
        codebook_revision = [
            check
            for check in eligible
            if check.original_annotator_identity == check.repeated_annotator_identity
            and check.original_codebook_version != check.repeated_codebook_version
        ]
        reviewer_changed = [
            check
            for check in checks
            if check.repeated_submitted_at is not None
            and check.original_annotator_identity != check.repeated_annotator_identity
        ]
        cycle_indexes = sorted(
            {assignment.cycle_index for assignment in assignments}
            | {check.cycle_index for check in checks if check.cycle_index is not None}
        )
        cycle_coverage = []
        for cycle_index in cycle_indexes:
            cycle_assignments = [
                assignment
                for assignment in assignments
                if assignment.cycle_index == cycle_index
            ]
            cycle_checks = [check for check in checks if check.cycle_index == cycle_index]
            completed_cycle_checks = [
                check for check in cycle_checks if check.repeated_submitted_at is not None
            ]
            checked_repeat_ids = {
                check.repeated_judgment_id
                for check in cycle_checks
                if check.repeated_judgment_id is not None
            }
            cycle_coverage.append(
                {
                    "cycle_index": cycle_index,
                    "scheduled_repeat_after": (
                        min(
                            self._utc(assignment.scheduled_repeat_after)
                            for assignment in cycle_assignments
                        )
                        if cycle_assignments
                        else None
                    ),
                    "scheduled_repeat_before": (
                        max(
                            self._utc(assignment.scheduled_repeat_before)
                            for assignment in cycle_assignments
                        )
                        if cycle_assignments
                        else None
                    ),
                    "scheduled_units": len(
                        {assignment.repeat_unit_id for assignment in cycle_assignments}
                    ),
                    "scheduled_assignments": len(cycle_assignments),
                    "completed_units": len(repeated_unit_ids(completed_cycle_checks)),
                    "completed_checks": len(completed_cycle_checks),
                    "eligible_checks": sum(
                        check.eligibility_status == "ELIGIBLE" for check in cycle_checks
                    ),
                    "ineligible_checks": sum(
                        check.eligibility_status == "INELIGIBLE" for check in cycle_checks
                    ),
                    "incomplete_checks": sum(
                        check.eligibility_status == "INCOMPLETE" for check in cycle_checks
                    ),
                    "outstanding_assignments": sum(
                        assignment.repeated_judgment_id not in checked_repeat_ids
                        for assignment in cycle_assignments
                    ),
                }
            )
        return {
            "schema": "hetaira.reference-drift-report.v1",
            "protocol_id": protocol.id,
            "source_annotation_set_id": protocol.source_annotation_set_id,
            "manifest_hash": protocol.manifest_hash,
            "sentinel_units": len(protocol.sentinel_manifest),
            "scheduled_assignments": len(assignments),
            "completed_checks": sum(check.repeated_submitted_at is not None for check in checks),
            "eligible_repeated_units": len(repeated_unit_ids(eligible)),
            "eligible_checks": len(eligible),
            "ineligible_checks": sum(check.eligibility_status == "INELIGIBLE" for check in checks),
            "incomplete_checks": sum(check.eligibility_status == "INCOMPLETE" for check in checks),
            "cycle_coverage": cycle_coverage,
            "within_annotator_within_codebook": stability(within_codebook),
            "within_annotator_before_after_codebook_revision": stability(codebook_revision),
            "reviewer_changed": {
                "count": len(reviewer_changed),
                "pooled_with_intra_rater_stability": False,
            },
            "disagreements": [
                {
                    "check_id": check.id,
                    "original_judgment_id": check.original_judgment_id,
                    "repeated_judgment_id": check.repeated_judgment_id,
                    "cycle_index": check.cycle_index,
                    "reason": check.disagreement_reason,
                    "eligibility_reasons": check.eligibility_reasons or [],
                    "eligibility_status": check.eligibility_status,
                }
                for check in checks
                if check.disagreement_reason
            ],
            "scientific_role": "intra_rater_and_codebook_stability_diagnostic_only",
            "counts_as_second_independent_human": False,
            "counts_as_extra_gold": False,
            "counts_as_scientific_validation": False,
            "held_out_test_population_used": False,
        }

    def _judgment_annotations(self, judgment_id: str) -> list[Annotation]:
        links = list(
            self.session.scalars(
                select(GoldJudgmentAnnotation).where(
                    GoldJudgmentAnnotation.judgment_id == judgment_id
                )
            )
        )
        return [
            annotation
            for link in links
            if (annotation := self.session.get(Annotation, link.annotation_id)) is not None
        ]

    @staticmethod
    def _judgment_endpoint_signature(
        annotations: list[Annotation],
    ) -> str | None:
        endpoint_keys = (
            "holder_id",
            "target_id",
            "target",
            "proposition_id",
            "source_id",
            "source",
            "target_message_id",
            "target_message_ids",
            "source_message_id",
            "target_revision_id",
            "target_revision_ids",
        )
        rows: list[dict[str, Any]] = []
        for annotation in annotations:
            endpoints = {
                key: annotation.value[key]
                for key in endpoint_keys
                if key in annotation.value
            }
            if endpoints:
                rows.append({"kind": annotation.kind, "endpoints": endpoints})
        if not rows:
            return None
        return json.dumps(
            sorted(rows, key=lambda row: json.dumps(row, sort_keys=True)),
            sort_keys=True,
            separators=(",", ":"),
        )

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def _candidate_units(
        self,
        snapshot_id: str,
        target_size: int,
        seed: str,
        *,
        segmentation_run_id: str,
    ) -> list[tuple[Message, MessageRevision, SegmentationMembership]]:
        candidate_limit = max(target_size * 6, 300)
        raw_rows = list(
            self.session.execute(
                select(Message, MessageRevision, SegmentationMembership)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .join(
                    SegmentationMembership,
                    (SegmentationMembership.message_id == Message.id)
                    & (SegmentationMembership.revision_id == MessageRevision.id),
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    SegmentationMembership.segmentation_run_id == segmentation_run_id,
                )
                .order_by(Message.id)
                .limit(candidate_limit)
            )
        )
        rows: list[tuple[Message, MessageRevision, SegmentationMembership]] = []
        seen_messages: set[str] = set()
        for row in raw_rows:
            if row[0].id not in seen_messages:
                rows.append(row)
                seen_messages.add(row[0].id)
        rows.sort(key=lambda row: hashlib.sha256(f"{seed}:{row[0].id}".encode()).hexdigest())
        difficult = [row for row in rows if self._is_difficult(row[0], row[1])]
        routine = [row for row in rows if not self._is_difficult(row[0], row[1])]
        selected: list[tuple[Message, MessageRevision, SegmentationMembership]] = []
        for bucket in (difficult, routine):
            selected.extend(bucket[: target_size // 2])
        selected_ids = {row[0].id for row in selected}
        selected.extend(row for row in rows if row[0].id not in selected_ids)
        return selected[:target_size]

    def _whole_snapshot_candidates(
        self,
        snapshot_id: str,
        target_size: int,
        seed: str,
        *,
        segmentation_run_id: str,
    ) -> tuple[
        list[tuple[Message, MessageRevision, SegmentationMembership, dict[str, Any]]],
        dict[str, Any],
    ]:
        episode_sizes = {
            episode_id: count
            for episode_id, count in self.session.execute(
                select(SegmentationMembership.episode_id, func.count(SegmentationMembership.id))
                .where(SegmentationMembership.segmentation_run_id == segmentation_run_id)
                .group_by(SegmentationMembership.episode_id)
            )
        }
        per_bucket_limit = 2
        buckets: dict[str, list[tuple[int, str, tuple[Any, ...]]]] = defaultdict(list)
        fallback: list[tuple[int, str, tuple[Any, ...]]] = []
        fallback_limit = max(target_size * 4, target_size)
        scanned = 0
        eligible = 0
        excluded: Counter[str] = Counter()
        statement = (
            select(Message, MessageRevision, SegmentationMembership, Conversation)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SegmentationMembership,
                (SegmentationMembership.message_id == Message.id)
                & (SegmentationMembership.revision_id == MessageRevision.id),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SegmentationMembership.segmentation_run_id == segmentation_run_id,
            )
            .order_by(Message.id)
            .execution_options(yield_per=1000)
        )
        for message, revision, episode_membership, conversation in self.session.execute(statement):
            scanned += 1
            eligible_for_ru, exclusion_reason = self._russian_candidate_eligibility(
                message, revision
            )
            if not eligible_for_ru:
                excluded[exclusion_reason] += 1
                continue
            eligible += 1
            episode_size = episode_sizes.get(episode_membership.episode_id, 0)
            strata = self._gold_strata(message, revision, conversation, episode_size)
            bucket_key = json.dumps(
                {
                    "time_period": strata["time_period"],
                    "conversation": strata["conversation_id"],
                    "participant": strata["participant_id"],
                    "episode_size": strata["episode_size_bucket"],
                    "reply": strata["has_explicit_reply"],
                    "length": strata["length_bucket"],
                    "question": strata["contains_question"],
                    "multi": strata["multi_proposition_cue"],
                    "rare": strata["rare_cues"][0] if strata["rare_cues"] else "none",
                    "platform": strata["platform"],
                    "goal": strata["conversation_goal"],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            priority = int(
                hashlib.sha256(f"{seed}:whole-snapshot:{message.id}".encode()).hexdigest(),
                16,
            )
            candidate = (message, revision, episode_membership, strata)
            self._offer_candidate(
                buckets[bucket_key], priority, message.id, candidate, per_bucket_limit
            )
            self._offer_candidate(fallback, priority, message.id, candidate, fallback_limit)
        bucket_order = sorted(
            buckets,
            key=lambda key: hashlib.sha256(f"{seed}:bucket:{key}".encode()).hexdigest(),
        )
        ordered_buckets = {
            key: [item[2] for item in sorted(buckets[key], key=lambda item: -item[0])]
            for key in bucket_order
        }
        selected: list[tuple[Message, MessageRevision, SegmentationMembership, dict[str, Any]]] = []
        selected_ids: set[str] = set()
        depth = 0
        while len(selected) < target_size:
            added = False
            for key in bucket_order:
                candidates = ordered_buckets[key]
                if depth >= len(candidates):
                    continue
                candidate = candidates[depth]
                if candidate[0].id in selected_ids:
                    continue
                selected.append(candidate)
                selected_ids.add(candidate[0].id)
                added = True
                if len(selected) == target_size:
                    break
            if not added:
                break
            depth += 1
        for _negative_priority, _message_id, candidate in sorted(
            fallback, key=lambda item: -item[0]
        ):
            if len(selected) == target_size:
                break
            if candidate[0].id not in selected_ids:
                selected.append(candidate)
                selected_ids.add(candidate[0].id)
        return selected, {
            "strategy": "whole-snapshot-multistrata-bottom-hash-v1",
            "sampling_scope": "complete_snapshot",
            "scanned_units": scanned,
            "eligible_units": eligible,
            "excluded_units": dict(excluded),
            "language_eligibility": "contains_cyrillic_user_text_v1",
            "candidate_buckets": len(buckets),
            "sampled_units": len(selected),
            "segmentation_run_id": segmentation_run_id,
            "strata_dimensions": [
                "time_period",
                "conversation_id",
                "participant_id",
                "episode_size_bucket",
                "has_explicit_reply",
                "length_bucket",
                "contains_question",
                "multi_proposition_cue",
                "rare_cues",
                "platform",
                "conversation_goal",
            ],
        }

    @staticmethod
    def _russian_candidate_eligibility(
        message: Message, revision: MessageRevision
    ) -> tuple[bool, str]:
        text = revision.text.strip()
        if not text:
            return False, "empty_or_attachment_only"
        source_sender = str(message.raw_metadata.get("source_sender_name", "")).casefold()
        if source_sender in {"системное сообщение", "system message"}:
            return False, "system_event"
        if not re.search(r"[а-яё]", text, re.I):
            return False, "no_cyrillic_text"
        return True, "eligible"

    @staticmethod
    def _offer_candidate(
        heap: list[tuple[int, str, tuple[Any, ...]]],
        priority: int,
        message_id: str,
        candidate: tuple[Any, ...],
        limit: int,
    ) -> None:
        item = (-priority, message_id, candidate)
        if len(heap) < limit:
            heapq.heappush(heap, item)
        elif priority < -heap[0][0]:
            heapq.heapreplace(heap, item)

    @staticmethod
    def _gold_strata(
        message: Message,
        revision: MessageRevision,
        conversation: Conversation,
        episode_size: int,
    ) -> dict[str, Any]:
        length = len(revision.text)
        sentence_count = sum(1 for _span in sentence_spans(revision.text))
        rare_cues = [name for name, pattern in RARE_CUES.items() if pattern.search(revision.text)]
        return {
            "time_period": f"{message.sent_at.year}-Q{(message.sent_at.month - 1) // 3 + 1}",
            "conversation_id": conversation.id,
            "participant_id": message.sender_id or "UNRESOLVED",
            "episode_size_bucket": (
                "small" if episode_size < 10 else "medium" if episode_size < 50 else "large"
            ),
            "has_explicit_reply": bool(message.reply_to_external_id),
            "length_bucket": "short" if length < 60 else "medium" if length < 180 else "long",
            "contains_question": "?" in revision.text,
            "multi_proposition_cue": sentence_count > 1,
            "rare_cues": rare_cues,
            "platform": conversation.platform,
            "conversation_goal": conversation.goal,
            "difficult": bool(
                message.reply_to_external_id
                or "?" in revision.text
                or length > 180
                or sentence_count > 1
                or rare_cues
            ),
        }

    def list_units(
        self, annotation_set_id: str, *, after_ordinal: int = -1, limit: int = 50
    ) -> list[dict[str, Any]]:
        annotation_set = self._set(annotation_set_id)
        rows = self.session.execute(
            select(AnnotationUnit, Message, MessageRevision)
            .join(Message, Message.id == AnnotationUnit.object_id)
            .join(MessageRevision, MessageRevision.id == AnnotationUnit.revision_id)
            .where(
                AnnotationUnit.annotation_set_id == annotation_set.id,
                AnnotationUnit.ordinal > after_ordinal,
            )
            .order_by(AnnotationUnit.ordinal)
            .limit(min(max(limit, 1), 200))
        )
        return [
            self._unit_payload(annotation_set, unit, message, revision)
            for unit, message, revision in rows
        ]

    def add_annotation(
        self,
        unit_id: str,
        *,
        kind: str,
        value: dict[str, Any],
        spans: list[dict[str, int]],
        annotator: str,
        supersedes_annotation_id: str | None = None,
    ) -> Annotation:
        unit = self.session.get(AnnotationUnit, unit_id)
        if unit is None:
            raise LookupError("annotation unit not found")
        annotation_set = self._set(unit.annotation_set_id)
        if annotation_set.status != "draft":
            raise ValueError("frozen annotation sets cannot be modified")
        self._require_split_policy_frozen(annotation_set)
        revision = self.session.get(MessageRevision, unit.revision_id)
        if revision is None:
            raise RuntimeError("annotation unit revision is missing")
        evidence = self._evidence(revision, spans)
        annotation = Annotation(
            id=new_id(),
            snapshot_id=annotation_set.snapshot_id,
            run_id=annotation_set.analysis_run_id,
            object_type=unit.object_type,
            object_id=unit.object_id,
            kind=kind,
            value=value,
            evidence=evidence,
            status="provisional",
            raw_confidence=None,
            calibrated_confidence=None,
            alternatives=[],
            provenance={
                "corpus_snapshot_id": annotation_set.snapshot_id,
                "ontology_version": self.settings.ontology_version,
                "codebook_version": (
                    f"{annotation_set.codebook_key}@{annotation_set.codebook_version}"
                ),
                "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
                "pipeline_version": self.settings.pipeline_version,
                "model_provider": "human",
                "model": annotator,
                "analysis_run_id": annotation_set.analysis_run_id,
                "created_at": self._now().isoformat(),
            },
        )
        self.session.add(annotation)
        self.session.flush()
        role = "adjudicated" if supersedes_annotation_id else "human"
        self.session.add(
            AnnotationSetAnnotation(
                id=new_id(),
                annotation_set_id=annotation_set.id,
                unit_id=unit.id,
                annotation_id=annotation.id,
                role=role,
            )
        )
        if supersedes_annotation_id:
            superseded = self.session.get(Annotation, supersedes_annotation_id)
            if superseded is None or not self._annotation_belongs_to_unit(superseded.id, unit.id):
                raise ValueError("superseded annotation does not belong to this unit")
            superseded.superseded_by = annotation.id
        unit.status = "annotated"
        self.session.commit()
        return annotation

    def submit_task_judgment(
        self,
        unit_id: str,
        task: str,
        slot: str,
        *,
        status: str,
        annotator: str,
        annotations: list[dict[str, Any]],
    ) -> GoldTaskJudgment:
        if status not in JUDGMENT_STATUSES - {"NOT_ANNOTATED"}:
            raise ValueError("judgment status must be PRESENT, ABSENT, or ABSTAIN")
        if slot not in JUDGMENT_SLOTS:
            raise ValueError("judgment slot must be A, B, or FINAL")
        unit = self.session.get(AnnotationUnit, unit_id)
        if unit is None:
            raise LookupError("annotation unit not found")
        annotation_set = self._set(unit.annotation_set_id)
        if annotation_set.status != "draft":
            raise ValueError("frozen annotation sets cannot be modified")
        self._require_split_policy_frozen(annotation_set)
        judgment = self.session.scalar(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.unit_id == unit.id,
                GoldTaskJudgment.task == task,
                GoldTaskJudgment.slot == slot,
            )
        )
        if judgment is None:
            raise LookupError("task judgment not found for this unit and slot")
        if judgment.status != "NOT_ANNOTATED":
            raise ValueError("submitted judgments are immutable")
        annotator = annotator.strip()
        if not annotator:
            raise ValueError("judgments require an explicit annotator identity")
        if status == "PRESENT" and not annotations:
            raise ValueError("PRESENT judgments require at least one annotation")
        if status != "PRESENT" and annotations:
            raise ValueError("ABSENT and ABSTAIN judgments cannot contain annotations")
        if any(annotation["kind"] != task for annotation in annotations):
            raise ValueError("judgment annotations must match the judgment task")
        revision = self.session.get(MessageRevision, unit.revision_id)
        if revision is None:
            raise RuntimeError("annotation unit revision is missing")
        if task in TONE_TASKS:
            self._validate_tone_target_spans(revision.text, annotations)
        self._validate_task_annotations(task, status, annotations)
        if task in CONVERSATION_GRAPH_TASKS and status == "PRESENT":
            self._validate_graph_targets(annotation_set, unit, task, annotations)
        independent = list(
            self.session.scalars(
                select(GoldTaskJudgment).where(
                    GoldTaskJudgment.unit_id == unit.id,
                    GoldTaskJudgment.task == task,
                    GoldTaskJudgment.slot.in_(["A", "B"]),
                )
            )
        )
        if slot in {"A", "B"}:
            other_slot = "B" if slot == "A" else "A"
            other = next((item for item in independent if item.slot == other_slot), None)
            if other is not None and other.annotator == annotator:
                raise ValueError("independent A/B judgments require distinct annotators")
        if (
            slot == "FINAL"
            and annotation_set.sampling_spec.get("judgment_protocol") == "blind_ab_final_v1"
        ):
            if not independent or any(item.status == "NOT_ANNOTATED" for item in independent):
                raise ValueError("FINAL adjudication requires all independent judgments")
            if annotator in {item.annotator for item in independent}:
                raise ValueError("FINAL adjudicator must differ from independent annotators")
        revision = self.session.get(MessageRevision, unit.revision_id)
        if revision is None:
            raise RuntimeError("annotation unit revision is missing")
        role = "adjudicated" if slot == "FINAL" else f"independent_{slot.casefold()}"
        for item in annotations:
            annotation = Annotation(
                id=new_id(),
                snapshot_id=annotation_set.snapshot_id,
                run_id=annotation_set.analysis_run_id,
                object_type=unit.object_type,
                object_id=unit.object_id,
                kind=item["kind"],
                value=item["value"],
                evidence=self._evidence(revision, item["spans"]),
                status="confirmed" if slot == "FINAL" else "provisional",
                raw_confidence=None,
                calibrated_confidence=None,
                alternatives=[],
                provenance={
                    "corpus_snapshot_id": annotation_set.snapshot_id,
                    "ontology_version": self.settings.ontology_version,
                    "codebook_version": (
                        f"{annotation_set.codebook_key}@{annotation_set.codebook_version}"
                    ),
                    "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
                    "pipeline_version": self.settings.pipeline_version,
                    "model_provider": "human",
                    "model": annotator,
                    "analysis_run_id": annotation_set.analysis_run_id,
                    "judgment_slot": slot,
                    "judgment_stage": judgment.stage,
                    "created_at": self._now().isoformat(),
                },
            )
            self.session.add(annotation)
            self.session.flush()
            self.session.add_all(
                [
                    AnnotationSetAnnotation(
                        id=new_id(),
                        annotation_set_id=annotation_set.id,
                        unit_id=unit.id,
                        annotation_id=annotation.id,
                        role=role,
                    ),
                    GoldJudgmentAnnotation(
                        id=new_id(),
                        judgment_id=judgment.id,
                        annotation_id=annotation.id,
                    ),
                ]
            )
        judgment.status = status
        judgment.annotator = annotator
        judgment.submitted_at = self._now()
        judgment.provenance = {
            **judgment.provenance,
            "annotator": annotator,
            "submitted_at": judgment.submitted_at.isoformat(),
        }
        self.session.flush()
        self._refresh_unit_status(unit)
        self.session.commit()
        return judgment

    @staticmethod
    def _validate_tone_target_spans(text: str, annotations: list[dict[str, Any]]) -> None:
        for annotation in annotations:
            value = annotation.get("value") or {}
            start = value.get("target_start")
            end = value.get("target_end")
            if start is None and end is None:
                continue
            if type(start) is not int or type(end) is not int:
                raise ValueError("target span requires integer target_start and target_end")
            if start < 0 or end > len(text) or start >= end:
                raise ValueError("target span is outside the source revision")

    @staticmethod
    def _validate_task_annotations(
        task: str,
        status: str,
        annotations: list[dict[str, Any]],
    ) -> None:
        if status != "PRESENT":
            return
        for annotation in annotations:
            value = annotation["value"]
            if task == "stance" and not (
                value.get("holder_id")
                and (value.get("target_id") or value.get("target"))
                and value.get("position")
            ):
                raise ValueError("PRESENT stance requires holder, target, and position")
            if task == "epistemic_state" and not (
                value.get("holder_id")
                and (value.get("proposition_id") or value.get("target_id") or value.get("target"))
            ):
                raise ValueError("PRESENT epistemic state requires holder and target")
            if task == "grounding" and not (value.get("target_id") or value.get("target")):
                raise ValueError("PRESENT grounding requires an explicit target")
            if task == "argumentation" and not (
                (value.get("source_id") or value.get("source"))
                and (value.get("target_id") or value.get("target"))
                and (value.get("relation_type") or value.get("label"))
            ):
                raise ValueError(
                    "PRESENT argument relation requires source, target, and relation type"
                )
            if task == "reply_target" and not (
                value.get("target_message_id") or value.get("target_message_ids")
            ):
                raise ValueError("PRESENT reply target requires at least one target message")
            if task == "discourse_relation" and not (
                value.get("source_message_id")
                and value.get("target_message_id")
                and value.get("relation_type")
            ):
                raise ValueError(
                    "PRESENT discourse relation requires source, target, and relation type"
                )
            if (
                task == "discourse_relation"
                and value.get("relation_type") not in DISCOURSE_RELATION_LABELS
            ):
                raise ValueError("unknown discourse relation type")

    def _validate_graph_targets(
        self,
        annotation_set: AnnotationSet,
        unit: AnnotationUnit,
        task: str,
        annotations: list[dict[str, Any]],
    ) -> None:
        anchor = self.session.get(Message, unit.object_id)
        if anchor is None:
            raise RuntimeError("annotation anchor message is missing")
        target_ids: set[str] = set()
        for annotation in annotations:
            value = annotation["value"]
            if value.get("source_message_id") not in {None, anchor.id}:
                raise ValueError("graph relation source must be the anchor message")
            if task == "discourse_relation" and value.get("source_message_id") != anchor.id:
                raise ValueError("discourse relation source must be the anchor message")
            target_ids.update(value.get("target_message_ids", []))
            if value.get("target_message_id"):
                target_ids.add(value["target_message_id"])
        rows = list(
            self.session.execute(
                select(Message)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == annotation_set.snapshot_id,
                    Message.id.in_(target_ids),
                    Message.id != anchor.id,
                    Message.conversation_id == anchor.conversation_id,
                    Message.resolved_timestamp <= anchor.resolved_timestamp,
                )
            )
        )
        messages = {row[0].id: row[0] for row in rows}
        if set(messages) != target_ids:
            raise ValueError(
                "graph targets must be earlier messages in the same snapshot conversation"
            )
        revisions = dict(
            self.session.execute(
                select(
                    SnapshotMessageRevision.message_id,
                    SnapshotMessageRevision.revision_id,
                ).where(
                    SnapshotMessageRevision.snapshot_id == annotation_set.snapshot_id,
                    SnapshotMessageRevision.message_id.in_(target_ids),
                )
            ).all()
        )
        for annotation in annotations:
            value = annotation["value"]
            if target_id := value.get("target_message_id"):
                value["target_revision_id"] = revisions[target_id]
            if target_list := value.get("target_message_ids"):
                value["target_revision_ids"] = [revisions[target_id] for target_id in target_list]

    def _reference_episode_rows(
        self,
        annotation_set: AnnotationSet,
        unit: AnnotationUnit,
        anchor: Message,
    ) -> tuple[
        str | None,
        list[tuple[Message, MessageRevision, Participant | None, int]],
    ]:
        segmentation_run_id = annotation_set.sampling_spec.get("segmentation_run_id")
        if segmentation_run_id:
            membership = self.session.scalar(
                select(SegmentationMembership).where(
                    SegmentationMembership.segmentation_run_id == segmentation_run_id,
                    SegmentationMembership.message_id == anchor.id,
                    SegmentationMembership.revision_id == unit.revision_id,
                )
            )
            if membership is None:
                raise RuntimeError("pinned reference segmentation membership is missing")
            rows = list(
                self.session.execute(
                    select(Message, MessageRevision, Participant, SegmentationMembership.ordinal)
                    .join(
                        SegmentationMembership,
                        SegmentationMembership.message_id == Message.id,
                    )
                    .join(
                        SnapshotMessageRevision,
                        SnapshotMessageRevision.message_id == Message.id,
                    )
                    .join(
                        MessageRevision,
                        MessageRevision.id == SnapshotMessageRevision.revision_id,
                    )
                    .outerjoin(Participant, Participant.id == Message.sender_id)
                    .where(
                        SegmentationMembership.segmentation_run_id == segmentation_run_id,
                        SegmentationMembership.episode_id == membership.episode_id,
                        SegmentationMembership.revision_id == MessageRevision.id,
                        SnapshotMessageRevision.snapshot_id == annotation_set.snapshot_id,
                    )
                    .order_by(SegmentationMembership.ordinal)
                )
            )
            return membership.episode_id, rows

        episode_message = self.session.scalar(
            select(EpisodeMessage).where(EpisodeMessage.message_id == anchor.id)
        )
        if episode_message is None:
            return None, []
        rows = list(
            self.session.execute(
                select(Message, MessageRevision, Participant, EpisodeMessage.ordinal)
                .join(EpisodeMessage, EpisodeMessage.message_id == Message.id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .join(
                    MessageRevision,
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                )
                .outerjoin(Participant, Participant.id == Message.sender_id)
                .where(
                    EpisodeMessage.episode_id == episode_message.episode_id,
                    SnapshotMessageRevision.snapshot_id == annotation_set.snapshot_id,
                )
                .order_by(EpisodeMessage.ordinal)
            )
        )
        return episode_message.episode_id, rows

    def unit_context(self, unit_id: str, slot: str) -> dict[str, Any]:
        if slot not in JUDGMENT_SLOTS:
            raise ValueError("judgment slot must be A, B, or FINAL")
        unit = self.session.get(AnnotationUnit, unit_id)
        if unit is None:
            raise LookupError("annotation unit not found")
        annotation_set = self._set(unit.annotation_set_id)
        anchor = self.session.get(Message, unit.object_id)
        if anchor is None:
            raise RuntimeError("annotation anchor message is missing")
        context_rows: list[tuple[Message, MessageRevision, Participant | None, str]] = []
        episode_id, episode_rows = self._reference_episode_rows(annotation_set, unit, anchor)
        episode_size = len(episode_rows)
        if episode_rows:
            anchor_index = next(
                index for index, row in enumerate(episode_rows) if row[0].id == anchor.id
            )
            start = max(0, anchor_index - 3)
            next_turns = int(
                (annotation_set.sampling_spec.get("context_policy") or {}).get("next_turns", 1)
            )
            end = min(len(episode_rows), anchor_index + 1 + max(next_turns, 0))
            for index, row in enumerate(episode_rows[start:end], start=start):
                role = (
                    "anchor"
                    if index == anchor_index
                    else "previous"
                    if index < anchor_index
                    else "next"
                )
                context_rows.append((row[0], row[1], row[2], role))
        else:
            revision = self.session.get(MessageRevision, unit.revision_id)
            participant = (
                self.session.get(Participant, anchor.sender_id) if anchor.sender_id else None
            )
            if revision is not None:
                context_rows.append((anchor, revision, participant, "anchor"))
        if anchor.reply_to_external_id:
            reply_row = self.session.execute(
                select(Message, MessageRevision, Participant)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .join(
                    MessageRevision,
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                )
                .outerjoin(Participant, Participant.id == Message.sender_id)
                .where(
                    Message.conversation_id == anchor.conversation_id,
                    Message.external_id == anchor.reply_to_external_id,
                    SnapshotMessageRevision.snapshot_id == annotation_set.snapshot_id,
                )
            ).one_or_none()
            if reply_row:
                reply_index = next(
                    (
                        index
                        for index, row in enumerate(context_rows)
                        if row[0].id == reply_row[0].id
                    ),
                    None,
                )
                if reply_index is None:
                    context_rows.insert(
                        0, (reply_row[0], reply_row[1], reply_row[2], "reply_target")
                    )
                else:
                    existing = context_rows[reply_index]
                    context_rows[reply_index] = (*existing[:3], "reply_target")
        judgments = list(
            self.session.scalars(
                select(GoldTaskJudgment)
                .where(
                    GoldTaskJudgment.unit_id == unit.id,
                    (
                        GoldTaskJudgment.slot == slot
                        if slot in {"A", "B"}
                        else GoldTaskJudgment.slot.in_(["A", "B", "FINAL"])
                    ),
                )
                .order_by(GoldTaskJudgment.task, GoldTaskJudgment.slot)
            )
        )
        if slot == "B" and not judgments:
            raise ValueError("slot B is available only for DOUBLE annotation units")
        protocol = annotation_set.sampling_spec.get("judgment_protocol")
        tone_unit = self._tone_reader_set(annotation_set)
        payload = {
            "unit_id": unit.id,
            "annotation_set_id": annotation_set.id,
            "split": unit.split,
            "slot": slot,
            "blind": slot in {"A", "B"} or protocol in FINAL_ONLY_PROTOCOLS,
            "anchor_message_id": anchor.id,
            "anchor_conversation_id": anchor.conversation_id,
            "anchor_revision_id": unit.revision_id,
            "episode_id": episode_id,
            "episode_size": episode_size,
            "context_policy": annotation_set.sampling_spec.get("context_policy", {}),
            "messages": [
                {
                    "message_id": message.id,
                    "sender_id": message.sender_id,
                    "sender_name": sender_display_name(message, participant),
                    "sent_at": message.sent_at.isoformat(),
                    "text": revision.text,
                    "context_role": role,
                    "labelable": role == "anchor",
                }
                for message, revision, participant, role in context_rows
            ],
            "judgments": [self._judgment_payload(judgment) for judgment in judgments],
        }
        if not tone_unit:
            payload["strata"] = unit.strata
        return payload

    def review(self, annotation_id: str, *, decision: str, reviewer: str) -> AnnotationReview:
        if decision not in REVIEW_DECISIONS:
            raise ValueError(f"unknown review decision: {decision}")
        annotation = self.session.get(Annotation, annotation_id)
        if annotation is None:
            raise LookupError("annotation not found")
        link = self.session.scalar(
            select(AnnotationSetAnnotation).where(
                AnnotationSetAnnotation.annotation_id == annotation_id
            )
        )
        annotation_set = self._set(link.annotation_set_id) if link is not None else None
        if annotation_set is not None and annotation_set.status != "draft":
            raise ValueError("frozen annotation sets cannot be reviewed")
        review = AnnotationReview(
            id=new_id(),
            annotation_id=annotation_id,
            decision=decision,
            reviewer=reviewer,
            reviewed_at=self._now(),
        )
        self.session.add(review)
        if link is not None:
            unit = self.session.get(AnnotationUnit, link.unit_id)
            if unit is not None:
                unit.status = "reviewed" if decision == "confirmed" else decision
        self.session.flush()
        if annotation_set is None:
            self.session.commit()
            return review
        total_units = (
            self.session.scalar(
                select(func.count())
                .select_from(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
            )
            or 0
        )
        reviewed_units = (
            self.session.scalar(
                select(func.count())
                .select_from(AnnotationUnit)
                .where(
                    AnnotationUnit.annotation_set_id == annotation_set.id,
                    AnnotationUnit.status == "reviewed",
                )
            )
            or 0
        )
        run = self.session.get(AnalysisRun, annotation_set.analysis_run_id)
        if run is not None:
            run.progress = reviewed_units / total_units if total_units else 0
        self.session.commit()
        return review

    def freeze(self, annotation_set_id: str) -> AnnotationSet:
        annotation_set = self._set(annotation_set_id)
        if annotation_set.status == "frozen":
            return annotation_set
        self._require_split_policy_frozen(annotation_set)
        if annotation_set.sampling_spec.get("judgment_protocol") in {
            "blind_ab_final_v1",
            "single_final_reference_v1",
            CENSUS_PROTOCOL,
        }:
            return self._freeze_judgment_set(annotation_set)
        units = list(
            self.session.scalars(
                select(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                .order_by(AnnotationUnit.ordinal)
            )
        )
        manifest: list[dict[str, Any]] = []
        missing: list[int] = []
        missing_double: list[int] = []
        for unit in units:
            confirmed = self._confirmed_annotations(annotation_set.id, unit.id)
            if not confirmed:
                missing.append(unit.ordinal)
                continue
            if unit.strata.get("double_annotation_required"):
                annotators = {
                    str(annotation.provenance.get("model", "unknown")) for annotation in confirmed
                }
                if len(annotators) < 2:
                    missing_double.append(unit.ordinal)
                    continue
            revision = self.session.get(MessageRevision, unit.revision_id)
            if revision is None:
                raise RuntimeError("annotation unit revision is missing")
            manifest.append(
                {
                    "unit_id": unit.id,
                    "ordinal": unit.ordinal,
                    "object_id": unit.object_id,
                    "revision_id": unit.revision_id,
                    "text_hash": revision.text_hash,
                    "split": unit.split,
                    "annotations": [
                        {
                            "id": annotation.id,
                            "kind": annotation.kind,
                            "value": annotation.value,
                            "evidence": annotation.evidence,
                        }
                        for annotation in confirmed
                    ],
                }
            )
        if missing:
            preview = ", ".join(str(value) for value in missing[:10])
            raise ValueError(f"all units require a confirmed annotation; missing: {preview}")
        if missing_double:
            preview = ", ".join(str(value) for value in missing_double[:10])
            raise ValueError(
                f"double-annotation units require two confirmed annotators; missing: {preview}"
            )
        encoded = json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        annotation_set.manifest_hash = hashlib.sha256(encoded).hexdigest()
        annotation_set.status = "frozen"
        annotation_set.frozen_at = self._now()
        run = self.session.get(AnalysisRun, annotation_set.analysis_run_id)
        if run is not None:
            run.status = RunStatus.COMPLETED
            run.progress = 1
            run.completed_at = annotation_set.frozen_at
        self.session.commit()
        return annotation_set

    def _freeze_judgment_set(self, annotation_set: AnnotationSet) -> AnnotationSet:
        units = list(
            self.session.scalars(
                select(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                .order_by(AnnotationUnit.ordinal)
            )
        )
        required_tasks = list(annotation_set.sampling_spec.get("required_tasks", GOLD_TASKS))
        judgments = list(
            self.session.scalars(
                select(GoldTaskJudgment)
                .where(GoldTaskJudgment.annotation_set_id == annotation_set.id)
                .order_by(
                    GoldTaskJudgment.unit_id,
                    GoldTaskJudgment.task,
                    GoldTaskJudgment.slot,
                )
            )
        )
        by_unit: dict[str, list[GoldTaskJudgment]] = defaultdict(list)
        for judgment in judgments:
            by_unit[judgment.unit_id].append(judgment)
        missing: list[dict[str, Any]] = []
        manifest = []
        for unit in units:
            unit_judgments = by_unit[unit.id]
            final_by_task = {
                judgment.task: judgment for judgment in unit_judgments if judgment.slot == "FINAL"
            }
            missing_tasks = [
                task
                for task in required_tasks
                if task not in final_by_task or final_by_task[task].status == "NOT_ANNOTATED"
            ]
            if missing_tasks:
                missing.append({"ordinal": unit.ordinal, "tasks": missing_tasks})
                continue
            revision = self.session.get(MessageRevision, unit.revision_id)
            if revision is None:
                raise RuntimeError("annotation unit revision is missing")
            manifest.append(
                {
                    "unit_id": unit.id,
                    "ordinal": unit.ordinal,
                    "anchor_message_id": unit.object_id,
                    "revision_id": unit.revision_id,
                    "text_hash": revision.text_hash,
                    "split": unit.split,
                    "strata": unit.strata,
                    "judgments": [self._judgment_payload(judgment) for judgment in unit_judgments],
                }
            )
        if missing:
            preview = "; ".join(
                f"{item['ordinal']}: {','.join(item['tasks'])}" for item in missing[:5]
            )
            raise ValueError(
                "every required FINAL task judgment must be complete; missing "
                f"unit/task pairs: {preview}"
            )
        encoded = json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        annotation_set.manifest_hash = hashlib.sha256(encoded).hexdigest()
        annotation_set.status = "frozen"
        annotation_set.frozen_at = self._now()
        run = self.session.get(AnalysisRun, annotation_set.analysis_run_id)
        if run is not None:
            run.status = RunStatus.COMPLETED
            run.progress = 1
            run.completed_at = annotation_set.frozen_at
        self.session.commit()
        return annotation_set

    def export(self, annotation_set_id: str) -> dict[str, Any]:
        annotation_set = self._set(annotation_set_id)
        if annotation_set.status != "frozen":
            raise ValueError("only frozen annotation sets can be exported")
        if annotation_set.sampling_spec.get("judgment_protocol") in {
            "blind_ab_final_v1",
            "single_final_reference_v1",
            CENSUS_PROTOCOL,
        }:
            unit_ids = list(
                self.session.scalars(
                    select(AnnotationUnit.id)
                    .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                    .order_by(AnnotationUnit.ordinal)
                )
            )
            units = [self.unit_context(unit_id, "FINAL") for unit_id in unit_ids]
        else:
            units = []
            cursor = -1
            while True:
                page = self.list_units(annotation_set.id, after_ordinal=cursor, limit=200)
                if not page:
                    break
                units.extend(page)
                cursor = page[-1]["ordinal"]
        return {
            "schema": "hetaira.annotation-set.v1",
            "annotation_set_id": annotation_set.id,
            "name": annotation_set.name,
            "language": annotation_set.language,
            "snapshot_id": annotation_set.snapshot_id,
            "codebook": (f"{annotation_set.codebook_key}@{annotation_set.codebook_version}"),
            "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
            "manifest_hash": annotation_set.manifest_hash,
            "sampling_spec": annotation_set.sampling_spec,
            "units": units,
        }

    @staticmethod
    def _tone_reader_set(annotation_set: AnnotationSet) -> bool:
        protocol = annotation_set.sampling_spec.get("judgment_protocol")
        required_tasks = list(annotation_set.sampling_spec.get("required_tasks", GOLD_TASKS))
        return protocol == CENSUS_PROTOCOL or bool(set(required_tasks) & set(TONE_TASKS))

    def _unit_payload(
        self,
        annotation_set: AnnotationSet,
        unit: AnnotationUnit,
        message: Message,
        revision: MessageRevision,
    ) -> dict[str, Any]:
        hide_strata = self._tone_reader_set(annotation_set)
        if annotation_set.sampling_spec.get("judgment_protocol") in {
            "blind_ab_final_v1",
            "single_final_reference_v1",
            CENSUS_PROTOCOL,
        }:
            judgments = list(
                self.session.scalars(
                    select(GoldTaskJudgment).where(GoldTaskJudgment.unit_id == unit.id)
                )
            )
            payload = {
                "id": unit.id,
                "ordinal": unit.ordinal,
                "object_type": unit.object_type,
                "object_id": unit.object_id,
                "revision_id": unit.revision_id,
                "group_id": unit.group_id,
                "split": unit.split,
                "status": unit.status,
                "sender_id": message.sender_id,
                "sent_at": message.sent_at.isoformat(),
                "text": revision.text,
                "text_hash": revision.text_hash,
                "annotations": [],
                "judgment_progress": {
                    slot: {
                        "completed": sum(
                            judgment.status != "NOT_ANNOTATED"
                            for judgment in judgments
                            if judgment.slot == slot
                        ),
                        "required": sum(judgment.slot == slot for judgment in judgments),
                    }
                    for slot in ("A", "B", "FINAL")
                    if any(judgment.slot == slot for judgment in judgments)
                },
            }
            if not hide_strata:
                payload["strata"] = unit.strata
            return payload
        links = list(
            self.session.scalars(
                select(AnnotationSetAnnotation).where(AnnotationSetAnnotation.unit_id == unit.id)
            )
        )
        annotations: list[dict[str, Any]] = []
        for link in links:
            annotation = self.session.get(Annotation, link.annotation_id)
            if annotation is None:
                continue
            latest_review = self.session.scalar(
                select(AnnotationReview)
                .where(AnnotationReview.annotation_id == annotation.id)
                .order_by(AnnotationReview.reviewed_at.desc(), AnnotationReview.id.desc())
            )
            annotations.append(
                {
                    "id": annotation.id,
                    "kind": annotation.kind,
                    "value": annotation.value,
                    "evidence": annotation.evidence,
                    "role": link.role,
                    "superseded_by": annotation.superseded_by,
                    "review": (
                        {
                            "decision": latest_review.decision,
                            "reviewer": latest_review.reviewer,
                            "reviewed_at": latest_review.reviewed_at.isoformat(),
                        }
                        if latest_review
                        else None
                    ),
                }
            )
        payload = {
            "id": unit.id,
            "ordinal": unit.ordinal,
            "object_type": unit.object_type,
            "object_id": unit.object_id,
            "revision_id": unit.revision_id,
            "group_id": unit.group_id,
            "split": unit.split,
            "status": unit.status,
            "sender_id": message.sender_id,
            "sent_at": message.sent_at.isoformat(),
            "text": revision.text,
            "text_hash": revision.text_hash,
            "annotations": annotations,
        }
        if not hide_strata:
            payload["strata"] = unit.strata
        return payload

    def _judgment_payload(self, judgment: GoldTaskJudgment) -> dict[str, Any]:
        links = list(
            self.session.scalars(
                select(GoldJudgmentAnnotation).where(
                    GoldJudgmentAnnotation.judgment_id == judgment.id
                )
            )
        )
        annotations = [
            annotation
            for link in links
            if (annotation := self.session.get(Annotation, link.annotation_id)) is not None
        ]
        return {
            "id": judgment.id,
            "task": judgment.task,
            "slot": judgment.slot,
            "stage": judgment.stage,
            "status": judgment.status,
            "annotator": judgment.annotator,
            "submitted_at": judgment.submitted_at.isoformat() if judgment.submitted_at else None,
            "annotations": [
                {
                    "id": annotation.id,
                    "kind": annotation.kind,
                    "value": annotation.value,
                    "evidence": annotation.evidence,
                    "status": annotation.status,
                }
                for annotation in annotations
            ],
        }

    def _refresh_unit_status(self, unit: AnnotationUnit) -> None:
        judgments = list(
            self.session.scalars(
                select(GoldTaskJudgment).where(GoldTaskJudgment.unit_id == unit.id)
            )
        )
        final = [judgment for judgment in judgments if judgment.slot == "FINAL"]
        independent = [judgment for judgment in judgments if judgment.slot in {"A", "B"}]
        if final and all(judgment.status != "NOT_ANNOTATED" for judgment in final):
            unit.status = "reviewed"
        elif any(judgment.status != "NOT_ANNOTATED" for judgment in independent):
            unit.status = "annotated"
        else:
            unit.status = "pending"

    def _confirmed_annotations(self, annotation_set_id: str, unit_id: str) -> list[Annotation]:
        links = self.session.scalars(
            select(AnnotationSetAnnotation).where(
                AnnotationSetAnnotation.annotation_set_id == annotation_set_id,
                AnnotationSetAnnotation.unit_id == unit_id,
            )
        )
        confirmed: list[Annotation] = []
        for link in links:
            annotation = self.session.get(Annotation, link.annotation_id)
            if annotation is None or annotation.superseded_by:
                continue
            latest = self.session.scalar(
                select(AnnotationReview)
                .where(AnnotationReview.annotation_id == annotation.id)
                .order_by(AnnotationReview.reviewed_at.desc(), AnnotationReview.id.desc())
            )
            if latest and latest.decision == "confirmed":
                confirmed.append(annotation)
        return confirmed

    def _annotation_belongs_to_unit(self, annotation_id: str, unit_id: str) -> bool:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(AnnotationSetAnnotation)
                .where(
                    AnnotationSetAnnotation.annotation_id == annotation_id,
                    AnnotationSetAnnotation.unit_id == unit_id,
                )
            )
            or 0
        ) > 0

    def _set(self, annotation_set_id: str) -> AnnotationSet:
        annotation_set = self.session.get(AnnotationSet, annotation_set_id)
        if annotation_set is None:
            raise LookupError("annotation set not found")
        return annotation_set

    @staticmethod
    def _require_split_policy_frozen(annotation_set: AnnotationSet) -> None:
        if annotation_set.sampling_spec.get("split_policy_required") and (
            annotation_set.sampling_spec.get("split_policy_state") != "frozen"
        ):
            raise ValueError(
                "this task-specific reference requires a frozen SplitUnitPolicy before annotation"
            )

    def snapshot_inherited_split_unit_policies(
        self,
        annotation_set_id: str,
    ) -> list[SplitUnitPolicy]:
        """Record an existing frozen split without changing any historical membership."""
        annotation_set = self._set(annotation_set_id)
        if annotation_set.status != "frozen":
            raise ValueError("inherited split policies require an already frozen reference set")
        if annotation_set.sampling_spec.get("split_policy_required"):
            policies = list(
                self.session.scalars(
                    select(SplitUnitPolicy).where(
                        SplitUnitPolicy.annotation_set_id == annotation_set.id
                    )
                )
            )
            if not policies:
                raise RuntimeError("required SplitUnitPolicy rows are missing")
            return policies
        existing = list(
            self.session.scalars(
                select(SplitUnitPolicy).where(
                    SplitUnitPolicy.annotation_set_id == annotation_set.id
                )
            )
        )
        if existing:
            return existing
        units = list(
            self.session.scalars(
                select(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                .order_by(AnnotationUnit.ordinal)
            )
        )
        if not units:
            raise ValueError("cannot snapshot a split policy without annotation units")
        by_group: dict[str, list[AnnotationUnit]] = defaultdict(list)
        for unit in units:
            by_group[unit.group_id].append(unit)
        connected_groups: list[dict[str, Any]] = []
        group_to_split: dict[str, str] = {}
        for group_id, group_units in sorted(by_group.items()):
            splits = {unit.split for unit in group_units}
            if len(splits) != 1:
                raise ValueError("existing frozen group spans multiple splits")
            split = splits.pop()
            component_id = hashlib.sha256(
                json.dumps(
                    {
                        "frozen_group_id": group_id,
                        "unit_ids": sorted(unit.id for unit in group_units),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            group_to_split[component_id] = split
            connected_groups.append(
                {
                    "component_id": component_id,
                    "unit_ids": sorted(unit.id for unit in group_units),
                    "grouping_tokens": [f"frozen_group_id:{group_id}"],
                    "split": split,
                }
            )
        frozen_at = self._now()
        tasks = list(annotation_set.sampling_spec.get("required_tasks", GOLD_TASKS))
        policies: list[SplitUnitPolicy] = []
        for task in tasks:
            payload = {
                "annotation_set_id": annotation_set.id,
                "task": task,
                "policy_version": "split-unit-policy@0.1.0",
                "generalization_target": "frozen_reference_holdout",
                "independence_unit": "inherited_frozen_group",
                "grouping_keys": ["frozen_group_id"],
                "connected_groups": connected_groups,
                "group_to_split": group_to_split,
                "source_versions": {
                    "snapshot_id": annotation_set.snapshot_id,
                    "annotation_set_manifest_hash": annotation_set.manifest_hash,
                    "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
                },
                "identity_versions": {},
                "claim_scope": "inherited_reference_split_only",
                "limitation": (
                    "historical split preserved exactly; task-specific grouping constraints "
                    "were not retroactively re-derived"
                ),
            }
            manifest_hash = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            policy = SplitUnitPolicy(
                id=new_id(),
                annotation_set_id=annotation_set.id,
                task=task,
                policy_version="split-unit-policy@0.1.0",
                generalization_target="frozen_reference_holdout",
                independence_unit="inherited_frozen_group",
                grouping_keys=["frozen_group_id"],
                connected_groups=connected_groups,
                group_to_split=group_to_split,
                source_versions=payload["source_versions"],
                identity_versions={},
                claim_scope="inherited_reference_split_only",
                limitation=payload["limitation"],
                manifest_hash=manifest_hash,
                frozen_at=frozen_at,
            )
            self.session.add(policy)
            policies.append(policy)
        self.session.commit()
        return policies

    @staticmethod
    def _evidence(revision: MessageRevision, spans: list[dict[str, int]]) -> list[dict[str, Any]]:
        if not spans:
            raise ValueError("at least one evidence span is required")
        output: list[dict[str, Any]] = []
        for span in spans:
            start = span["start_codepoint"]
            end = span["end_codepoint"]
            if start < 0 or end <= start or end > len(revision.text):
                raise ValueError("evidence span is outside the source revision")
            exact = revision.text[start:end]
            output.append(
                {
                    "object_type": "revision",
                    "object_id": revision.id,
                    "revision_id": revision.id,
                    "start_codepoint": start,
                    "end_codepoint": end,
                    "exact_text_hash": text_hash(exact),
                }
            )
        return output

    def freeze_split_unit_policies(
        self,
        annotation_set_id: str,
        specs: list[dict[str, Any]],
    ) -> list[SplitUnitPolicy]:
        annotation_set = self._set(annotation_set_id)
        if annotation_set.status != "draft":
            raise ValueError("split policies must be frozen while the reference set is draft")
        if not annotation_set.sampling_spec.get("split_policy_required"):
            raise ValueError("this reference set uses its inherited frozen split contract")
        existing = list(
            self.session.scalars(
                select(SplitUnitPolicy).where(
                    SplitUnitPolicy.annotation_set_id == annotation_set.id
                )
            )
        )
        if existing:
            if annotation_set.sampling_spec.get("split_policy_state") != "frozen":
                raise RuntimeError("split policy rows exist without a frozen manifest state")
            return existing
        submitted = (
            self.session.scalar(
                select(func.count())
                .select_from(GoldTaskJudgment)
                .where(
                    GoldTaskJudgment.annotation_set_id == annotation_set.id,
                    GoldTaskJudgment.status != "NOT_ANNOTATED",
                )
            )
            or 0
        )
        linked_annotations = (
            self.session.scalar(
                select(func.count())
                .select_from(AnnotationSetAnnotation)
                .where(AnnotationSetAnnotation.annotation_set_id == annotation_set.id)
            )
            or 0
        )
        if submitted or linked_annotations:
            raise ValueError("split policies must be frozen before annotation acquisition")
        units = list(
            self.session.scalars(
                select(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                .order_by(AnnotationUnit.ordinal)
            )
        )
        if not units:
            raise ValueError("cannot freeze a split policy without annotation units")
        required_tasks = list(annotation_set.sampling_spec.get("required_tasks", []))
        spec_by_task = {str(spec.get("task")): spec for spec in specs}
        if set(spec_by_task) != set(required_tasks) or len(spec_by_task) != len(specs):
            raise ValueError("split policy specs must cover every required task exactly once")

        unit_by_id = {unit.id: unit for unit in units}
        unit_ids = set(unit_by_id)
        message_by_unit: dict[str, Message] = {}
        for unit in units:
            message = self.session.get(Message, unit.object_id)
            if message is None:
                raise RuntimeError("split policy source message is missing")
            message_by_unit[unit.id] = message
        segmentation_run_id = annotation_set.sampling_spec.get("segmentation_run_id")
        session_by_revision: dict[str, str] = {}
        if segmentation_run_id:
            session_by_revision = dict(
                self.session.execute(
                    select(
                        SegmentationMembership.revision_id,
                        SegmentationMembership.session_id,
                    ).where(
                        SegmentationMembership.segmentation_run_id == segmentation_run_id,
                        SegmentationMembership.revision_id.in_(
                            [unit.revision_id for unit in units]
                        ),
                    )
                ).all()
            )
        tokens_by_unit: dict[str, set[str]] = {
            unit.id: {f"message_id:{unit.object_id}", f"revision_id:{unit.revision_id}"}
            for unit in units
        }
        explicit_assignments: list[dict[str, str]] = []
        normalized_specs: dict[str, dict[str, Any]] = {}
        for task in required_tasks:
            spec = spec_by_task[task]
            grouping_keys = [str(value).strip() for value in spec.get("grouping_keys", [])]
            if not grouping_keys or any(not value for value in grouping_keys):
                raise ValueError(f"split policy {task} requires explicit grouping keys")
            generalization_target = str(spec.get("generalization_target", "")).strip()
            if not generalization_target:
                raise ValueError(f"split policy {task} requires a generalization target")
            independence_unit = str(spec.get("independence_unit", "")).strip()
            if not independence_unit:
                raise ValueError(f"split policy {task} requires an independence unit")
            claim_scope = str(spec.get("claim_scope", "")).strip()
            if not claim_scope:
                raise ValueError(f"split policy {task} requires an explicit claim scope")
            source_versions = spec.get("source_versions")
            if not isinstance(source_versions, dict) or not source_versions:
                raise ValueError(f"split policy {task} requires frozen source versions")
            identity_versions = spec.get("identity_versions") or {}
            if not isinstance(identity_versions, dict):
                raise ValueError(f"split policy {task} identity versions must be an object")
            self._validate_split_policy_semantics(
                task=task,
                generalization_target=generalization_target,
                independence_unit=independence_unit,
                grouping_keys=grouping_keys,
                identity_versions=identity_versions,
                claim_scope=claim_scope,
            )
            unit_groups = spec.get("unit_groups")
            if not isinstance(unit_groups, dict) or set(unit_groups) != unit_ids:
                raise ValueError(f"split policy {task} must group every selected unit")
            normalized_groups: dict[str, dict[str, list[str]]] = {}
            for unit_id, groups in unit_groups.items():
                if not isinstance(groups, dict) or set(groups) != set(grouping_keys):
                    raise ValueError(
                        f"split policy {task} must provide every grouping key for every unit"
                    )
                normalized_groups[unit_id] = {}
                for key in grouping_keys:
                    values = groups[key]
                    if not isinstance(values, list) or not values:
                        raise ValueError(
                            f"split policy {task} grouping values must be non-empty lists"
                        )
                    clean_values = sorted(
                        {str(value).strip() for value in values if str(value).strip()}
                    )
                    if not clean_values:
                        raise ValueError(
                            f"split policy {task} grouping values cannot be blank"
                        )
                    source_expected: str | None = None
                    if key == "conversation_id":
                        source_expected = message_by_unit[unit_id].conversation_id
                    elif key == "participant_id":
                        source_expected = message_by_unit[unit_id].sender_id or "UNRESOLVED"
                    elif key == "message_id":
                        source_expected = message_by_unit[unit_id].id
                    elif key == "revision_id":
                        source_expected = unit_by_id[unit_id].revision_id
                    elif key == "session_id":
                        source_unit = unit_by_id[unit_id]
                        source_expected = session_by_revision.get(source_unit.revision_id)
                        if source_expected is None:
                            raise ValueError(
                                f"split policy {task} session_id cannot be verified against "
                                "the frozen segmentation run"
                            )
                    if source_expected is not None and clean_values != [source_expected]:
                        raise ValueError(
                            f"split policy {task} {key} does not match the frozen source identity"
                        )
                    normalized_groups[unit_id][key] = clean_values
                    tokens_by_unit[unit_id].update(f"{key}:{value}" for value in clean_values)
            assignments = spec.get("unit_split_assignments")
            if assignments is not None:
                if not isinstance(assignments, dict) or set(assignments) != unit_ids:
                    raise ValueError(
                        f"split policy {task} explicit assignments must cover every unit"
                    )
                normalized_assignment = {str(key): str(value) for key, value in assignments.items()}
                if set(normalized_assignment.values()) - {"train", "development", "test"}:
                    raise ValueError("split assignments must be train, development, or test")
                explicit_assignments.append(normalized_assignment)
            normalized_specs[task] = {
                **spec,
                "grouping_keys": grouping_keys,
                "unit_groups": normalized_groups,
                "source_versions": source_versions,
                "identity_versions": identity_versions,
            }

        if explicit_assignments and len(explicit_assignments) != len(required_tasks):
            raise ValueError("explicit split assignments must be supplied for every task or none")
        if explicit_assignments and any(
            assignment != explicit_assignments[0] for assignment in explicit_assignments[1:]
        ):
            raise ValueError("task split assignments disagree for the same reference population")

        parent = {unit.id: unit.id for unit in units}

        def find(unit_id: str) -> str:
            while parent[unit_id] != unit_id:
                parent[unit_id] = parent[parent[unit_id]]
                unit_id = parent[unit_id]
            return unit_id

        def union(left: str, right: str) -> None:
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parent[max(left_root, right_root)] = min(left_root, right_root)

        units_by_token: dict[str, list[str]] = defaultdict(list)
        for unit_id, tokens in tokens_by_unit.items():
            for token in tokens:
                units_by_token[token].append(unit_id)
        for token_units in units_by_token.values():
            first = token_units[0]
            for unit_id in token_units[1:]:
                union(first, unit_id)
        components: dict[str, list[str]] = defaultdict(list)
        for unit in units:
            components[find(unit.id)].append(unit.id)

        seed = str(annotation_set.sampling_spec.get("seed", annotation_set.id))
        if explicit_assignments:
            unit_to_split = explicit_assignments[0]
            for component_units in components.values():
                component_splits = {unit_to_split[unit_id] for unit_id in component_units}
                if len(component_splits) != 1:
                    raise ValueError("cross-split connected-group leakage is not allowed")
        else:
            unit_to_split = self._assign_connected_components(
                components,
                total_units=len(units),
                seed=seed,
                split_ratio=annotation_set.sampling_spec.get("split_ratio", {}),
            )

        for unit in units:
            unit.split = unit_to_split[unit.id]
        component_records: list[dict[str, Any]] = []
        group_to_split: dict[str, str] = {}
        for component_units in sorted(components.values(), key=lambda values: sorted(values)):
            sorted_units = sorted(component_units)
            component_tokens = sorted(
                set().union(*(tokens_by_unit[unit_id] for unit_id in sorted_units))
            )
            component_id = hashlib.sha256(
                json.dumps(
                    {"units": sorted_units, "tokens": component_tokens},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            split = unit_to_split[sorted_units[0]]
            group_to_split[component_id] = split
            component_records.append(
                {
                    "component_id": component_id,
                    "unit_ids": sorted_units,
                    "grouping_tokens": component_tokens,
                    "split": split,
                }
            )
        requested_splits = [
            split
            for split, ratio in annotation_set.sampling_spec.get("split_ratio", {}).items()
            if ratio
        ]
        limitation = (
            "insufficient_independent_groups_for_requested_split; generalization_claim_withheld"
            if len(components) < len(requested_splits)
            else None
        )
        frozen_at = self._now()
        policies: list[SplitUnitPolicy] = []
        for task in required_tasks:
            spec = normalized_specs[task]
            payload = {
                "annotation_set_id": annotation_set.id,
                "task": task,
                "policy_version": "split-unit-policy@0.1.0",
                "generalization_target": str(spec["generalization_target"]).strip(),
                "independence_unit": str(spec["independence_unit"]).strip(),
                "grouping_keys": spec["grouping_keys"],
                "connected_groups": component_records,
                "group_to_split": group_to_split,
                "source_versions": {
                    **spec["source_versions"],
                    "snapshot_id": annotation_set.snapshot_id,
                    "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
                },
                "identity_versions": spec["identity_versions"],
                "claim_scope": str(spec["claim_scope"]).strip(),
                "limitation": limitation,
            }
            manifest_hash = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            policy = SplitUnitPolicy(
                id=new_id(),
                annotation_set_id=annotation_set.id,
                manifest_hash=manifest_hash,
                frozen_at=frozen_at,
                **{key: value for key, value in payload.items() if key != "annotation_set_id"},
            )
            self.session.add(policy)
            policies.append(policy)
        self.session.flush()
        split_counts = Counter(unit.split for unit in units)
        annotation_set.sampling_spec = {
            **annotation_set.sampling_spec,
            "split_policy_state": "frozen",
            "split_strategy": "typed-connected-groups-v1",
            "split_unit_policy_ids": [policy.id for policy in policies],
            "split_unit_policy_hashes": [policy.manifest_hash for policy in policies],
            "independent_group_count": len(components),
            "split_limitation": limitation,
            "actual_split_counts": dict(split_counts),
        }
        self.session.commit()
        return policies

    @staticmethod
    def _validate_split_policy_semantics(
        *,
        task: str,
        generalization_target: str,
        independence_unit: str,
        grouping_keys: list[str],
        identity_versions: dict[str, Any],
        claim_scope: str,
    ) -> None:
        keys = set(grouping_keys)
        target = generalization_target.casefold()
        independence = independence_unit.casefold()
        scope = claim_scope.casefold()

        if keys & IDENTITY_DERIVED_GROUPING_KEYS and not identity_versions:
            raise ValueError(
                f"split policy {task} identity-derived grouping requires frozen identity versions"
            )

        if task in CONVERSATION_GRAPH_TASKS:
            if independence == "conversation":
                if "conversation_id" not in keys:
                    raise ValueError(
                        f"split policy {task} conversation independence requires conversation_id"
                    )
            elif independence == "session":
                if "session_id" not in keys:
                    raise ValueError(
                        f"split policy {task} session independence requires session_id"
                    )
                if "unseen_conversation" in target or "unseen_conversation" in scope:
                    raise ValueError(
                        f"split policy {task} session grouping cannot claim unseen-conversation "
                        "generalization"
                    )
                if "within_conversation" not in target and "within_conversation" not in scope:
                    raise ValueError(
                        f"split policy {task} session grouping must be labeled within-conversation"
                    )
            else:
                raise ValueError(
                    f"split policy {task} must use conversation or explicitly within-conversation "
                    "session independence"
                )

        if task == "stance":
            if "conversation_id" not in keys:
                raise ValueError("stance split policy must group conversation context")
            target_keys = {
                "target_proposition_id",
                "target_cluster_id",
                "proposition_cluster_id",
            }
            if not keys & target_keys:
                raise ValueError("stance split policy must group target proposition or cluster")
            if not identity_versions:
                raise ValueError("stance split policy requires frozen target identity versions")

        if task in {"semantic_identity", "proposition_identity"}:
            if "conversation_id" not in keys:
                raise ValueError("semantic-identity split policy must group conversation context")
            if not keys & {"concept_family", "semantic_family"}:
                raise ValueError("semantic-identity split policy must group concept families")
            if not identity_versions:
                raise ValueError("semantic-identity split policy requires frozen identity versions")

        participant_policy = (
            "participant_id" in keys
            or independence in {"participant", "whole_corpus", "corpus"}
        )
        if participant_policy and not (
            "participant" in target or "whole_corpus" in target or "whole-corpus" in target
        ):
            raise ValueError(
                f"split policy {task} participant grouping must declare participant-held-out "
                "or whole-corpus generalization"
            )

        forecasting_policy = "forecast" in task.casefold() or "forecast" in target
        if forecasting_policy:
            if independence not in {"forward_chronological_block", "chronological_block"}:
                raise ValueError("forecast split policy must use forward chronological blocks")
            if not keys & {"chronological_block", "forward_chronological_block"}:
                raise ValueError("forecast split policy must freeze chronological block groups")

    @staticmethod
    def _assign_connected_components(
        components: dict[str, list[str]],
        *,
        total_units: int,
        seed: str,
        split_ratio: dict[str, Any],
    ) -> dict[str, str]:
        ratios = {
            split: float(split_ratio.get(split, 0))
            for split in ("train", "development", "test")
        }
        if any(value < 0 for value in ratios.values()) or abs(sum(ratios.values()) - 1) > 1e-9:
            raise ValueError("split ratios must be non-negative and sum to one")
        targets = {
            "train": round(total_units * ratios["train"]),
            "development": round(total_units * ratios["development"]),
        }
        targets["test"] = total_units - targets["train"] - targets["development"]
        assigned = {split: 0 for split in targets}
        unit_to_split: dict[str, str] = {}
        ordered = sorted(
            components.values(),
            key=lambda unit_ids: (
                -len(unit_ids),
                hashlib.sha256(f"{seed}:{':'.join(sorted(unit_ids))}".encode()).hexdigest(),
            ),
        )
        for unit_ids in ordered:
            size = len(unit_ids)
            destination = min(
                targets,
                key=lambda split: (
                    (assigned[split] + size - targets[split]) ** 2
                    - (assigned[split] - targets[split]) ** 2,
                    split,
                ),
            )
            for unit_id in unit_ids:
                unit_to_split[unit_id] = destination
            assigned[destination] += size
        return unit_to_split

    def _rebalance_splits(self, annotation_set: AnnotationSet) -> None:
        units = list(
            self.session.scalars(
                select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == annotation_set.id)
            )
        )
        grouped: dict[str, list[AnnotationUnit]] = defaultdict(list)
        for unit in units:
            grouped[unit.group_id].append(unit)
        total = len(units)
        targets = {
            "train": round(total * 0.6),
            "development": round(total * 0.2),
            "test": total - round(total * 0.6) - round(total * 0.2),
        }
        assigned = {split: 0 for split in targets}
        seed = str(annotation_set.sampling_spec.get("seed", "gold-ru-v0"))
        groups = sorted(
            grouped.items(),
            key=lambda item: (
                -len(item[1]),
                hashlib.sha256(f"{seed}:{item[0]}".encode()).hexdigest(),
            ),
        )
        for _group_id, members in groups:
            size = len(members)
            destination = min(
                targets,
                key=lambda split: (
                    (assigned[split] + size - targets[split]) ** 2
                    - (assigned[split] - targets[split]) ** 2,
                    split,
                ),
            )
            for unit in members:
                unit.split = destination
            assigned[destination] += size
        annotation_set.sampling_spec = {
            **annotation_set.sampling_spec,
            "split_strategy": "deterministic-group-balanced-v2",
            "actual_split_counts": assigned,
        }

    def _assign_double_annotation(self, annotation_set: AnnotationSet) -> None:
        units = list(
            self.session.scalars(
                select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == annotation_set.id)
            )
        )
        fraction = float(annotation_set.sampling_spec.get("double_annotation_fraction", 0))
        required = round(len(units) * fraction)
        seed = str(annotation_set.sampling_spec.get("seed", "gold-ru-v0"))
        ranked = sorted(
            units,
            key=lambda unit: hashlib.sha256(
                f"{seed}:double-annotation:{unit.object_id}".encode()
            ).hexdigest(),
        )
        selected = {unit.id for unit in ranked[:required]}
        for unit in units:
            unit.strata = {
                **unit.strata,
                "double_annotation_required": unit.id in selected,
            }
        annotation_set.sampling_spec = {
            **annotation_set.sampling_spec,
            "double_annotation_required": required,
        }

    def _create_task_judgments(self, annotation_set: AnnotationSet) -> None:
        protocol = annotation_set.sampling_spec.get("judgment_protocol")
        if protocol not in {"blind_ab_final_v1", "single_final_reference_v1", CENSUS_PROTOCOL}:
            return
        tasks = list(annotation_set.sampling_spec.get("required_tasks", GOLD_TASKS))
        units = list(
            self.session.scalars(
                select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == annotation_set.id)
            )
        )
        existing = set(
            self.session.execute(
                select(
                    GoldTaskJudgment.unit_id,
                    GoldTaskJudgment.task,
                    GoldTaskJudgment.slot,
                ).where(
                    GoldTaskJudgment.annotation_set_id == annotation_set.id,
                )
            )
        )
        for unit in units:
            slots = ["FINAL"] if protocol in FINAL_ONLY_PROTOCOLS else ["A", "FINAL"]
            if protocol == "blind_ab_final_v1" and unit.strata.get("double_annotation_required"):
                slots.insert(1, "B")
            for task in tasks:
                for slot in slots:
                    key = (unit.id, task, slot)
                    if key in existing:
                        continue
                    self.session.add(
                        GoldTaskJudgment(
                            id=new_id(),
                            annotation_set_id=annotation_set.id,
                            unit_id=unit.id,
                            task=task,
                            slot=slot,
                            stage="adjudicated" if slot == "FINAL" else "independent",
                            status="NOT_ANNOTATED",
                            provenance={
                                "snapshot_id": annotation_set.snapshot_id,
                                "codebook_key": annotation_set.codebook_key,
                                "codebook_version": annotation_set.codebook_version,
                                "codebook_artifact_hash": annotation_set.codebook_artifact_hash,
                                "judgment_protocol": protocol,
                            },
                        )
                    )

    @staticmethod
    def _is_difficult(message: Message, revision: MessageRevision) -> bool:
        return bool(
            message.reply_to_external_id
            or "?" in revision.text
            or len(revision.text) > 180
            or revision.text.count(".") > 1
        )

    @classmethod
    def _strata(cls, message: Message, revision: MessageRevision) -> dict[str, Any]:
        length = len(revision.text)
        return {
            "length_bucket": "short" if length < 60 else "medium" if length < 180 else "long",
            "has_explicit_reply": bool(message.reply_to_external_id),
            "contains_question": "?" in revision.text,
            "difficult": cls._is_difficult(message, revision),
        }
