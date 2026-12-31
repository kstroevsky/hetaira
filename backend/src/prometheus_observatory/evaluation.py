from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from statistics import mean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    AnalysisRun,
    Annotation,
    AnnotationReview,
    AnnotationSet,
    AnnotationSetAnnotation,
    AnnotationUnit,
    ChronologicalEvaluationManifest,
    ChronologicalEvaluationResult,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    PopulationManifest,
    ReferenceDriftCheck,
    ReferenceDriftProtocol,
    ReferencePromotionManifest,
    ReferencePromotionResult,
    SnapshotMessageRevision,
    SplitUnitPolicy,
    new_id,
)
from .split_policies import validate_split_policy_integrity

PROMOTION_EVALUATION_VERSION = "reference-promotion@0.1.0"
CHRONOLOGICAL_EVALUATION_VERSION = "chronological-evaluation@0.2.0"
DOMAIN_HOLDOUT_SELECTOR = "reference_domain_holdout"
PROMOTION_TASK_FLOORS = {
    "SIMPLE_CLASSIFICATION": 0.80,
    "DIFFICULT_SPAN_RELATION": 0.70,
}
PROMOTION_TASK_DIFFICULTY = {
    "dialogue_act": "SIMPLE_CLASSIFICATION",
    "proposition": "DIFFICULT_SPAN_RELATION",
    "stance": "DIFFICULT_SPAN_RELATION",
    "epistemic_state": "DIFFICULT_SPAN_RELATION",
    "grounding": "DIFFICULT_SPAN_RELATION",
    "argumentation": "DIFFICULT_SPAN_RELATION",
}
PROMOTION_NONINFERIORITY_MARGIN = 0.05
RETRIEVAL_MIN_RUSSIAN_QUERIES = 300
RETRIEVAL_MIN_RECALL_AT_20 = 0.90
RESERVED_CHALLENGE_SETS = [
    "challenge-ru-stance-target-v1",
    "challenge-ru-epistemic-attribution-v1",
    "challenge-ru-grounding-repair-v1",
    "challenge-ru-argument-relations-v1",
]


def annotation_label(annotation: Annotation) -> str:
    value = annotation.value
    return str(
        value.get("label")
        or value.get("position")
        or value.get("type")
        or value.get("text")
        or annotation.kind
    )


def first_span(annotation: Annotation) -> tuple[int, int] | None:
    for evidence in annotation.evidence:
        start = evidence.get("start_codepoint")
        end = evidence.get("end_codepoint")
        if isinstance(start, int) and isinstance(end, int):
            return start, end
    return None


def span_overlap_f1(left: tuple[int, int] | None, right: tuple[int, int] | None) -> float:
    if left is None or right is None:
        return 0
    overlap = max(0, min(left[1], right[1]) - max(left[0], right[0]))
    if overlap == 0:
        return 0
    precision = overlap / max(right[1] - right[0], 1)
    recall = overlap / max(left[1] - left[0], 1)
    return 2 * precision * recall / (precision + recall)


def evaluate_frozen_set(
    session: Session, annotation_set_id: str, analysis_run_id: str
) -> dict[str, Any]:
    annotation_set = session.get(AnnotationSet, annotation_set_id)
    run = session.get(AnalysisRun, analysis_run_id)
    if annotation_set is None or run is None:
        raise LookupError("annotation set or analysis run not found")
    if annotation_set.status != "frozen":
        raise ValueError("evaluation requires a frozen annotation set")
    if run.snapshot_id != annotation_set.snapshot_id:
        raise ValueError("analysis run and gold set must use the same snapshot")
    if annotation_set.sampling_spec.get("split_policy_required"):
        validate_split_policy_integrity(session, annotation_set)
    if annotation_set.sampling_spec.get("judgment_protocol") == "blind_ab_final_v1":
        return evaluate_task_judgments(session, annotation_set, run)
    units = list(
        session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == annotation_set.id)
        )
    )
    revision_by_unit = {unit.id: unit.revision_id for unit in units}
    gold: dict[tuple[str, str, str], Annotation] = {}
    links = session.scalars(
        select(AnnotationSetAnnotation).where(
            AnnotationSetAnnotation.annotation_set_id == annotation_set.id
        )
    )
    for link in links:
        annotation = session.get(Annotation, link.annotation_id)
        if annotation is None or annotation.superseded_by:
            continue
        review = session.scalar(
            select(AnnotationReview)
            .where(AnnotationReview.annotation_id == annotation.id)
            .order_by(AnnotationReview.reviewed_at.desc(), AnnotationReview.id.desc())
        )
        if review is not None and review.decision == "confirmed":
            revision_id = revision_by_unit[link.unit_id]
            gold[(revision_id, annotation.kind, annotation_label(annotation))] = annotation
    allowed_revisions = set(revision_by_unit.values())
    predicted: dict[tuple[str, str, str], Annotation] = {}
    for annotation in session.scalars(
        select(Annotation).where(
            Annotation.run_id == run.id,
            Annotation.superseded_by.is_(None),
        )
    ):
        revision_id = next(
            (
                evidence.get("revision_id")
                for evidence in annotation.evidence
                if evidence.get("revision_id") in allowed_revisions
            ),
            None,
        )
        if revision_id:
            predicted[(revision_id, annotation.kind, annotation_label(annotation))] = annotation
    kinds = sorted({key[1] for key in gold} | {key[1] for key in predicted})
    by_kind: dict[str, dict[str, Any]] = {}
    probabilities: list[tuple[float, int]] = []
    overlap_scores: list[float] = []
    exact_spans = 0
    matched = 0
    totals = defaultdict(int)
    for kind in kinds:
        gold_keys = {key for key in gold if key[1] == kind}
        predicted_keys = {key for key in predicted if key[1] == kind}
        true_positive = len(gold_keys & predicted_keys)
        false_positive = len(predicted_keys - gold_keys)
        false_negative = len(gold_keys - predicted_keys)
        precision = true_positive / (true_positive + false_positive) if predicted_keys else 0
        recall = true_positive / (true_positive + false_negative) if gold_keys else 0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0
        by_kind[kind] = {
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
        totals["tp"] += true_positive
        totals["fp"] += false_positive
        totals["fn"] += false_negative
        for key in gold_keys & predicted_keys:
            gold_span = first_span(gold[key])
            predicted_span = first_span(predicted[key])
            overlap_scores.append(span_overlap_f1(gold_span, predicted_span))
            exact_spans += int(gold_span == predicted_span)
            matched += 1
    for key, annotation in predicted.items():
        if annotation.calibrated_confidence is not None:
            probabilities.append((annotation.calibrated_confidence, int(key in gold)))
    micro_precision = (
        totals["tp"] / (totals["tp"] + totals["fp"]) if totals["tp"] + totals["fp"] else 0
    )
    micro_recall = (
        totals["tp"] / (totals["tp"] + totals["fn"]) if totals["tp"] + totals["fn"] else 0
    )
    micro_f1 = (
        2 * micro_precision * micro_recall / (micro_precision + micro_recall)
        if micro_precision + micro_recall
        else 0
    )
    return {
        "schema": "hetaira.evaluation-report.v1",
        "annotation_set_id": annotation_set.id,
        "annotation_set_manifest_hash": annotation_set.manifest_hash,
        "analysis_run_id": run.id,
        "snapshot_id": run.snapshot_id,
        "gold_annotations": len(gold),
        "predicted_annotations": len(predicted),
        "macro_f1": mean(metric["f1"] for metric in by_kind.values()) if by_kind else 0,
        "micro_f1": micro_f1,
        "span_exact_match": exact_spans / matched if matched else 0,
        "span_overlap_f1": mean(overlap_scores) if overlap_scores else 0,
        "brier_score": (
            mean((probability - outcome) ** 2 for probability, outcome in probabilities)
            if probabilities
            else None
        ),
        "ece_10_bin": expected_calibration_error(probabilities),
        "calibration": {
            "status": "available" if probabilities else "unavailable",
            "probability_source": "annotation.calibrated_confidence" if probabilities else None,
            "sample_size": len(probabilities),
            "reason": None if probabilities else "no_calibrated_prediction_probabilities",
            "raw_confidence_policy": "uncalibrated_evidence_never_used_as_probability",
        },
        "by_kind": by_kind,
    }


class TaskEvaluator:
    task = ""

    def class_label(self, annotation: Annotation) -> str:
        return annotation_label(annotation)

    def match_score(self, gold: Annotation, predicted: Annotation) -> float:
        if self.class_label(gold).casefold() != self.class_label(predicted).casefold():
            return 0
        return span_overlap_f1(first_span(gold), first_span(predicted))


class DialogueActEvaluator(TaskEvaluator):
    task = "dialogue_act"


class PropositionSpanEvaluator(TaskEvaluator):
    task = "proposition"

    def class_label(self, annotation: Annotation) -> str:
        return str(annotation.value.get("type", "claim"))


def endpoint(value: dict[str, Any], *keys: str) -> tuple[str, str] | None:
    for key in keys:
        candidate = value.get(key)
        if isinstance(candidate, dict):
            identifier = candidate.get("id") or candidate.get("object_id")
            kind = candidate.get("type") or candidate.get("object_type") or key
            if identifier:
                return str(kind), str(identifier)
        if candidate is not None:
            if "proposition" in key:
                kind = "proposition"
            elif "message" in key:
                kind = "message"
            elif key == "holder_id":
                kind = "participant"
            elif key == "source_id":
                kind = str(value.get("source_type", "source"))
            elif key == "target_id":
                kind = str(value.get("target_type", "target"))
            else:
                kind = key
            return kind, str(candidate)
    return None


class StanceEvaluator(TaskEvaluator):
    task = "stance"

    def class_label(self, annotation: Annotation) -> str:
        return str(annotation.value.get("position", "unknown"))

    def match_score(self, gold: Annotation, predicted: Annotation) -> float:
        if self.class_label(gold).casefold() != self.class_label(predicted).casefold():
            return 0
        if endpoint(gold.value, "holder_id") != endpoint(predicted.value, "holder_id"):
            return 0
        if endpoint(
            gold.value, "target_id", "target_proposition_id", "target_message_id", "target"
        ) != endpoint(
            predicted.value,
            "target_id",
            "target_proposition_id",
            "target_message_id",
            "target",
        ):
            return 0
        return 1 + span_overlap_f1(first_span(gold), first_span(predicted))


class EpistemicEvaluator(TaskEvaluator):
    task = "epistemic_state"

    def class_label(self, annotation: Annotation) -> str:
        return str(annotation.value.get("label") or annotation.value.get("polarity") or "unknown")

    def match_score(self, gold: Annotation, predicted: Annotation) -> float:
        if self.class_label(gold).casefold() != self.class_label(predicted).casefold():
            return 0
        for keys in (("holder_id",), ("proposition_id", "target_id", "target")):
            if endpoint(gold.value, *keys) != endpoint(predicted.value, *keys):
                return 0
        return 1 + span_overlap_f1(first_span(gold), first_span(predicted))


class GroundingEvaluator(TaskEvaluator):
    task = "grounding"

    def match_score(self, gold: Annotation, predicted: Annotation) -> float:
        if self.class_label(gold).casefold() != self.class_label(predicted).casefold():
            return 0
        gold_target = endpoint(gold.value, "target_id", "target_message_id", "target")
        predicted_target = endpoint(predicted.value, "target_id", "target_message_id", "target")
        if (gold_target or predicted_target) and gold_target != predicted_target:
            return 0
        return 1 + span_overlap_f1(first_span(gold), first_span(predicted))


class ArgumentRelationEvaluator(TaskEvaluator):
    task = "argumentation"

    def class_label(self, annotation: Annotation) -> str:
        return str(
            annotation.value.get("relation_type") or annotation.value.get("label") or "unknown"
        )

    def match_score(self, gold: Annotation, predicted: Annotation) -> float:
        if self.class_label(gold).casefold() != self.class_label(predicted).casefold():
            return 0
        gold_source = endpoint(
            gold.value, "source_id", "source_proposition_id", "source_message_id", "source"
        )
        predicted_source = endpoint(
            predicted.value,
            "source_id",
            "source_proposition_id",
            "source_message_id",
            "source",
        )
        gold_target = endpoint(
            gold.value, "target_id", "target_proposition_id", "target_message_id", "target"
        )
        predicted_target = endpoint(
            predicted.value,
            "target_id",
            "target_proposition_id",
            "target_message_id",
            "target",
        )
        if gold_source != predicted_source or gold_target != predicted_target:
            return 0
        return 1 + span_overlap_f1(first_span(gold), first_span(predicted))


TASK_EVALUATORS: dict[str, TaskEvaluator] = {
    evaluator.task: evaluator
    for evaluator in (
        DialogueActEvaluator(),
        PropositionSpanEvaluator(),
        StanceEvaluator(),
        EpistemicEvaluator(),
        GroundingEvaluator(),
        ArgumentRelationEvaluator(),
    )
}


def greedy_matches(
    evaluator: TaskEvaluator,
    gold: list[Annotation],
    predicted: list[Annotation],
) -> list[tuple[int, int, float]]:
    candidates = sorted(
        (
            (gold_index, predicted_index, score)
            for gold_index, gold_annotation in enumerate(gold)
            for predicted_index, predicted_annotation in enumerate(predicted)
            if (score := evaluator.match_score(gold_annotation, predicted_annotation)) > 0
        ),
        key=lambda item: item[2],
        reverse=True,
    )
    matched_gold: set[int] = set()
    matched_predicted: set[int] = set()
    output = []
    for gold_index, predicted_index, score in candidates:
        if gold_index in matched_gold or predicted_index in matched_predicted:
            continue
        matched_gold.add(gold_index)
        matched_predicted.add(predicted_index)
        output.append((gold_index, predicted_index, score))
    return output


def _task_evaluation_inputs(
    session: Session,
    annotation_set: AnnotationSet,
    run: AnalysisRun,
    units: list[AnnotationUnit],
) -> tuple[
    list[str],
    dict[tuple[str, str], list[Annotation]],
    dict[tuple[str, str], str],
    dict[tuple[str, str], list[Annotation]],
]:
    unit_ids = [unit.id for unit in units]
    revision_by_unit = {unit.id: unit.revision_id for unit in units}
    unit_by_revision = {unit.revision_id: unit.id for unit in units}
    final_judgments = (
        list(
            session.scalars(
                select(GoldTaskJudgment).where(
                    GoldTaskJudgment.annotation_set_id == annotation_set.id,
                    GoldTaskJudgment.unit_id.in_(unit_ids),
                    GoldTaskJudgment.slot == "FINAL",
                )
            )
        )
        if unit_ids
        else []
    )
    if any(judgment.status == "NOT_ANNOTATED" for judgment in final_judgments):
        raise ValueError("frozen judgment set contains incomplete FINAL tasks")
    links = (
        list(
            session.scalars(
                select(GoldJudgmentAnnotation).where(
                    GoldJudgmentAnnotation.judgment_id.in_(
                        [judgment.id for judgment in final_judgments]
                    )
                )
            )
        )
        if final_judgments
        else []
    )
    annotations_by_judgment: dict[str, list[Annotation]] = defaultdict(list)
    for link in links:
        annotation = session.get(Annotation, link.annotation_id)
        if annotation is not None:
            annotations_by_judgment[link.judgment_id].append(annotation)
    gold_by_task_revision: dict[tuple[str, str], list[Annotation]] = defaultdict(list)
    judgment_status_by_task_revision: dict[tuple[str, str], str] = {}
    for judgment in final_judgments:
        revision_id = revision_by_unit[judgment.unit_id]
        judgment_status_by_task_revision[(judgment.task, revision_id)] = judgment.status
        gold_by_task_revision[(judgment.task, revision_id)].extend(
            annotations_by_judgment[judgment.id]
        )
    predicted_by_task_revision: dict[tuple[str, str], list[Annotation]] = defaultdict(list)
    for annotation in session.scalars(
        select(Annotation).where(
            Annotation.run_id == run.id,
            Annotation.superseded_by.is_(None),
        )
    ):
        revision_id = next(
            (
                evidence.get("revision_id")
                for evidence in annotation.evidence
                if evidence.get("revision_id") in unit_by_revision
            ),
            None,
        )
        if revision_id and annotation.kind in TASK_EVALUATORS:
            predicted_by_task_revision[(annotation.kind, revision_id)].append(annotation)
    required_tasks = list(annotation_set.sampling_spec.get("required_tasks", TASK_EVALUATORS))
    return (
        required_tasks,
        gold_by_task_revision,
        judgment_status_by_task_revision,
        predicted_by_task_revision,
    )


def evaluate_task_judgments(
    session: Session,
    annotation_set: AnnotationSet,
    run: AnalysisRun,
    *,
    units: list[AnnotationUnit] | None = None,
) -> dict[str, Any]:
    units = (
        list(
            session.scalars(
                select(AnnotationUnit).where(
                    AnnotationUnit.annotation_set_id == annotation_set.id
                )
            )
        )
        if units is None
        else list(units)
    )
    (
        required_tasks,
        gold_by_task_revision,
        judgment_status_by_task_revision,
        predicted_by_task_revision,
    ) = _task_evaluation_inputs(session, annotation_set, run, units)
    task_results: dict[str, dict[str, Any]] = {}
    total_tp = total_fp = total_fn = 0
    probabilities: list[tuple[float, int]] = []
    all_overlap: list[float] = []
    exact_spans = matched_spans = 0
    for task in required_tasks:
        evaluator = TASK_EVALUATORS[task]
        task_tp = task_fp = task_fn = 0
        gold_abstain = 0
        explicit_absent = 0
        absent_correct = 0
        evaluated_units = 0
        exact_units = 0
        endpoint_support = 0
        class_counts: dict[str, Counter[str]] = defaultdict(Counter)
        gold_class_support: Counter[str] = Counter()
        task_probabilities: list[tuple[float, int]] = []
        for unit in units:
            revision_id = unit.revision_id
            status = judgment_status_by_task_revision.get((task, revision_id))
            if status is None:
                raise ValueError("frozen judgment set is missing a FINAL task judgment")
            gold = gold_by_task_revision[(task, revision_id)]
            predicted = predicted_by_task_revision[(task, revision_id)]
            if status == "ABSTAIN":
                gold_abstain += 1
                continue
            evaluated_units += 1
            if status == "ABSENT":
                explicit_absent += 1
                absent_correct += int(not predicted)
                gold_class_support["__ABSENT__"] += 1
            matches = greedy_matches(evaluator, gold, predicted)
            matched_gold = {item[0] for item in matches}
            matched_predicted = {item[1] for item in matches}
            if status == "PRESENT":
                endpoint_support += len(gold)
                for annotation in gold:
                    gold_class_support[evaluator.class_label(annotation)] += 1
            task_tp += len(matches)
            task_fn += len(gold) - len(matches)
            task_fp += len(predicted) - len(matches)
            exact_units += int(
                (status == "ABSENT" and not predicted)
                or (
                    status == "PRESENT"
                    and len(matches) == len(gold)
                    and len(matches) == len(predicted)
                )
            )
            for gold_index, predicted_index, _score in matches:
                label = evaluator.class_label(gold[gold_index])
                class_counts[label]["tp"] += 1
                overlap = span_overlap_f1(
                    first_span(gold[gold_index]), first_span(predicted[predicted_index])
                )
                all_overlap.append(overlap)
                exact_spans += int(
                    first_span(gold[gold_index]) == first_span(predicted[predicted_index])
                )
                matched_spans += 1
            for index, annotation in enumerate(gold):
                if index not in matched_gold:
                    class_counts[evaluator.class_label(annotation)]["fn"] += 1
            for index, annotation in enumerate(predicted):
                matched = index in matched_predicted
                if not matched:
                    class_counts[evaluator.class_label(annotation)]["fp"] += 1
                if annotation.calibrated_confidence is not None:
                    probability = (annotation.calibrated_confidence, int(matched))
                    probabilities.append(probability)
                    task_probabilities.append(probability)
        has_positive_evaluation = bool(task_tp + task_fp + task_fn)
        precision = task_tp / (task_tp + task_fp) if task_tp + task_fp else 0 if task_fn else None
        recall = task_tp / (task_tp + task_fn) if task_tp + task_fn else 0 if task_fp else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if has_positive_evaluation
            and precision is not None
            and recall is not None
            and precision + recall
            else 0
            if has_positive_evaluation
            else None
        )
        by_class = {}
        for label, counts in class_counts.items():
            class_precision = (
                counts["tp"] / (counts["tp"] + counts["fp"]) if counts["tp"] + counts["fp"] else 0
            )
            class_recall = (
                counts["tp"] / (counts["tp"] + counts["fn"]) if counts["tp"] + counts["fn"] else 0
            )
            by_class[label] = {
                "true_positive": counts["tp"],
                "false_positive": counts["fp"],
                "false_negative": counts["fn"],
                "precision": class_precision,
                "recall": class_recall,
                "f1": 2 * class_precision * class_recall / (class_precision + class_recall)
                if class_precision + class_recall
                else 0,
            }
        task_results[task] = {
            "evaluator": type(evaluator).__name__,
            "true_positive": task_tp,
            "false_positive": task_fp,
            "false_negative": task_fn,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "gold_abstain_units": gold_abstain,
            "sample_support": {
                "total_units": len(units),
                "evaluated_units": evaluated_units,
                "reference_abstain_units": gold_abstain,
            },
            "endpoint_support": endpoint_support,
            "class_support": dict(sorted(gold_class_support.items())),
            "accuracy": exact_units / evaluated_units if evaluated_units else None,
            "error_rate": 1 - (exact_units / evaluated_units) if evaluated_units else None,
            "explicit_absent_units": explicit_absent,
            "absence_accuracy": (absent_correct / explicit_absent if explicit_absent else None),
            "coverage": {
                "status": "unavailable",
                "accepted_predictions": None,
                "abstained_predictions": None,
                "coverage": None,
                "reason": "prediction_abstention_decisions_are_not_persisted_per_eligible_unit",
            },
            "calibration": {
                "status": "available" if task_probabilities else "unavailable",
                "probability_source": (
                    "annotation.calibrated_confidence" if task_probabilities else None
                ),
                "sample_size": len(task_probabilities),
                "brier_score": (
                    mean(
                        (probability - outcome) ** 2
                        for probability, outcome in task_probabilities
                    )
                    if task_probabilities
                    else None
                ),
                "ece_10_bin": expected_calibration_error(task_probabilities),
                "reason": (
                    None
                    if task_probabilities
                    else "no_calibrated_prediction_probabilities"
                ),
            },
            "by_class": by_class,
            "class_macro_f1": (
                mean(result["f1"] for result in by_class.values()) if by_class else None
            ),
            "class_micro_f1": f1,
        }
        total_tp += task_tp
        total_fp += task_fp
        total_fn += task_fn
    micro_precision = total_tp / (total_tp + total_fp) if total_tp + total_fp else 0
    micro_recall = total_tp / (total_tp + total_fn) if total_tp + total_fn else 0
    return {
        "schema": "hetaira.evaluation-report.v2",
        "annotation_set_id": annotation_set.id,
        "annotation_set_manifest_hash": annotation_set.manifest_hash,
        "analysis_run_id": run.id,
        "snapshot_id": run.snapshot_id,
        "gold_source": "FINAL_adjudicated_task_judgments",
        "sample_units": len(units),
        "task_macro_f1": (
            mean(result["f1"] for result in task_results.values() if result["f1"] is not None)
            if any(result["f1"] is not None for result in task_results.values())
            else None
        ),
        "micro_precision": micro_precision,
        "micro_recall": micro_recall,
        "micro_f1": 2 * micro_precision * micro_recall / (micro_precision + micro_recall)
        if micro_precision + micro_recall
        else 0,
        "span_exact_match": exact_spans / matched_spans if matched_spans else 0,
        "span_overlap_f1": mean(all_overlap) if all_overlap else 0,
        "brier_score": mean((probability - outcome) ** 2 for probability, outcome in probabilities)
        if probabilities
        else None,
        "ece_10_bin": expected_calibration_error(probabilities),
        "calibration": {
            "status": "available" if probabilities else "unavailable",
            "probability_source": "annotation.calibrated_confidence" if probabilities else None,
            "sample_size": len(probabilities),
            "reason": None if probabilities else "no_calibrated_prediction_probabilities",
            "raw_confidence_policy": "uncalibrated_evidence_never_used_as_probability",
        },
        "by_task": task_results,
    }


def create_reference_promotion_manifest(
    session: Session,
    annotation_set_id: str,
    analysis_run_id: str,
    *,
    split_policy_ids: list[str],
    trained_annotator_identity: str,
    trained_annotator_slot: str,
    uncertainty_procedure: dict[str, Any],
    model_kind: str,
    promotion_scope: str,
    operating_policy: dict[str, Any],
    retrieval_evidence: dict[str, Any] | None = None,
) -> ReferencePromotionManifest:
    annotation_set = session.get(AnnotationSet, annotation_set_id)
    run = session.get(AnalysisRun, analysis_run_id)
    if annotation_set is None or run is None:
        raise LookupError("annotation set or analysis run not found")
    if annotation_set.status != "frozen":
        raise ValueError("promotion evaluation requires a frozen reference set")
    if run.snapshot_id != annotation_set.snapshot_id:
        raise ValueError("analysis run and promotion reference must use the same snapshot")
    if annotation_set.sampling_spec.get("judgment_protocol") != "blind_ab_final_v1":
        raise ValueError("promotion evaluation requires blind A/B/FINAL task judgments")

    required_tasks = set(annotation_set.sampling_spec.get("required_tasks", []))
    if not required_tasks:
        raise ValueError("promotion reference has no required tasks")
    policies = _promotion_split_policies(
        session,
        annotation_set,
        split_policy_ids,
        required_tasks,
    )
    normalized_difficulty = _promotion_task_difficulty(required_tasks)
    normalized_uncertainty = _promotion_uncertainty_procedure(uncertainty_procedure)
    normalized_operating = _promotion_operating_policy(model_kind, operating_policy)
    normalized_retrieval = _promotion_retrieval_evidence(
        promotion_scope,
        retrieval_evidence,
    )
    if promotion_scope not in {"PRIMITIVE_TASKS", "SYNTHESIS"}:
        raise ValueError("promotion_scope must be PRIMITIVE_TASKS or SYNTHESIS")
    if trained_annotator_slot not in {"A", "B"}:
        raise ValueError("trained annotator baseline slot must be A or B")
    trained_annotator_identity = trained_annotator_identity.strip()
    if not trained_annotator_identity:
        raise ValueError("trained annotator baseline requires a real annotator identity")

    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == annotation_set.id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    development_units = [unit for unit in units if unit.split == "development"]
    heldout_units = [unit for unit in units if unit.split == "test"]
    if not development_units or not heldout_units:
        raise ValueError(
            "promotion evaluation requires non-empty frozen development and test populations"
        )
    development_population_hash = _promotion_population_hash(
        annotation_set,
        development_units,
    )
    heldout_population_hash = _promotion_population_hash(annotation_set, heldout_units)
    baseline = _trained_annotator_baseline(
        session,
        annotation_set,
        heldout_units,
        trained_annotator_identity,
        trained_annotator_slot,
    )
    reference_independence = _heldout_reference_independence(
        session,
        annotation_set,
        heldout_units,
    )
    producer_identity = _producer_identity(run)
    producer_hash = _canonical_hash(producer_identity)
    codebook_identity = {
        "key": annotation_set.codebook_key,
        "version": annotation_set.codebook_version,
        "artifact_hash": annotation_set.codebook_artifact_hash,
    }
    comparison_protocol = {
        "protocol": "ref-02-preserved-promotion-gates-v1",
        "promotion_scope": promotion_scope,
        "noninferiority_margin_macro_f1": PROMOTION_NONINFERIORITY_MARGIN,
        "noninferiority_metric": "task_macro_f1",
        "task_floors": PROMOTION_TASK_FLOORS,
        "task_difficulty": normalized_difficulty,
        "span_metrics": ["span_exact_match", "span_overlap_f1"],
        "task_metrics": [
            "task_macro_f1",
            "micro_f1",
            "class_macro_f1",
            "class_micro_f1",
        ],
        "endpoint_aware_tasks": [
            "stance",
            "epistemic_state",
            "grounding",
            "argumentation",
        ],
        "duplicate_same_label_instances_are_distinct": True,
        "failed_task_policy": "provisional_and_excluded_from_unqualified_composite",
        "probabilistic_calibration_metrics": ["ece_10_bin", "brier_score"],
        "raw_confidence_is_probability": False,
        "development_split": "development",
        "heldout_split": "test",
        "split_policy_hashes": sorted(policy.manifest_hash for policy in policies),
    }
    payload = {
        "annotation_set_id": annotation_set.id,
        "annotation_set_manifest_hash": annotation_set.manifest_hash,
        "analysis_run_id": run.id,
        "evaluation_version": PROMOTION_EVALUATION_VERSION,
        "split_policy_ids": sorted(split_policy_ids),
        "development_population_hash": development_population_hash,
        "heldout_population_hash": heldout_population_hash,
        "producer_identity": producer_identity,
        "producer_hash": producer_hash,
        "codebook_identity": codebook_identity,
        "comparison_protocol": comparison_protocol,
        "uncertainty_procedure": normalized_uncertainty,
        "trained_annotator_baseline": baseline,
        "reference_independence": reference_independence,
        "operating_policy": normalized_operating,
        "retrieval_evidence": normalized_retrieval,
    }
    manifest_hash = _canonical_hash(payload)
    existing = session.scalar(
        select(ReferencePromotionManifest).where(
            ReferencePromotionManifest.manifest_hash == manifest_hash
        )
    )
    if existing is not None:
        return existing
    manifest = ReferencePromotionManifest(
        id=new_id(),
        annotation_set_id=annotation_set.id,
        analysis_run_id=run.id,
        evaluation_version=PROMOTION_EVALUATION_VERSION,
        split_policy_ids=sorted(split_policy_ids),
        development_population_hash=development_population_hash,
        heldout_population_hash=heldout_population_hash,
        producer_identity=producer_identity,
        producer_hash=producer_hash,
        codebook_identity=codebook_identity,
        comparison_protocol=comparison_protocol,
        uncertainty_procedure=normalized_uncertainty,
        trained_annotator_baseline=baseline,
        reference_independence=reference_independence,
        operating_policy=normalized_operating,
        retrieval_evidence=normalized_retrieval,
        manifest_hash=manifest_hash,
        frozen_at=datetime.now(UTC),
    )
    session.add(manifest)
    session.commit()
    return manifest


def evaluate_reference_promotion_manifest(
    session: Session,
    manifest_id: str,
) -> dict[str, Any]:
    manifest = session.get(ReferencePromotionManifest, manifest_id)
    if manifest is None:
        raise LookupError("reference promotion manifest not found")
    existing = session.scalar(
        select(ReferencePromotionResult).where(
            ReferencePromotionResult.manifest_id == manifest.id
        )
    )
    if existing is not None:
        return existing.report
    annotation_set = session.get(AnnotationSet, manifest.annotation_set_id)
    run = session.get(AnalysisRun, manifest.analysis_run_id)
    if annotation_set is None or run is None:
        raise RuntimeError("promotion evaluation dependencies are missing")
    if annotation_set.status != "frozen":
        raise ValueError("promotion reference set is no longer frozen")
    if _canonical_hash(_producer_identity(run)) != manifest.producer_hash:
        raise ValueError("analysis producer identity changed after promotion manifest freeze")
    current_codebook = {
        "key": annotation_set.codebook_key,
        "version": annotation_set.codebook_version,
        "artifact_hash": annotation_set.codebook_artifact_hash,
    }
    if current_codebook != manifest.codebook_identity:
        raise ValueError("codebook identity changed after promotion manifest freeze")

    required_tasks = set(annotation_set.sampling_spec.get("required_tasks", []))
    policies = _promotion_split_policies(
        session,
        annotation_set,
        manifest.split_policy_ids,
        required_tasks,
    )
    expected_policy_hashes = sorted(
        manifest.comparison_protocol.get("split_policy_hashes", [])
    )
    if sorted(policy.manifest_hash for policy in policies) != expected_policy_hashes:
        raise ValueError("SplitUnitPolicy identity changed after promotion manifest freeze")
    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == annotation_set.id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    development_units = [unit for unit in units if unit.split == "development"]
    heldout_units = [unit for unit in units if unit.split == "test"]
    if (
        _promotion_population_hash(annotation_set, development_units)
        != manifest.development_population_hash
        or _promotion_population_hash(annotation_set, heldout_units)
        != manifest.heldout_population_hash
    ):
        raise ValueError("frozen promotion population membership changed")

    baseline = _trained_annotator_baseline(
        session,
        annotation_set,
        heldout_units,
        str(manifest.trained_annotator_baseline["annotator_identity"]),
        str(manifest.trained_annotator_baseline["slot"]),
    )
    if baseline["evidence_hash"] != manifest.trained_annotator_baseline.get("evidence_hash"):
        raise ValueError("trained annotator baseline changed after promotion manifest freeze")
    reference_independence = _heldout_reference_independence(
        session,
        annotation_set,
        heldout_units,
    )
    if reference_independence["evidence_hash"] != manifest.reference_independence.get(
        "evidence_hash"
    ):
        raise ValueError("reference independence evidence changed after promotion manifest freeze")

    metrics = evaluate_task_judgments(
        session,
        annotation_set,
        run,
        units=heldout_units,
    )
    task_difficulty = manifest.comparison_protocol["task_difficulty"]
    task_gates: dict[str, dict[str, Any]] = {}
    numeric_task_f1: list[float] = []
    for task in sorted(required_tasks):
        f1 = metrics["by_task"][task]["f1"]
        difficulty = str(task_difficulty[task])
        floor = PROMOTION_TASK_FLOORS[difficulty]
        passed = isinstance(f1, (int, float)) and not isinstance(f1, bool) and f1 >= floor
        if isinstance(f1, (int, float)) and not isinstance(f1, bool):
            numeric_task_f1.append(float(f1))
        task_gates[task] = {
            "difficulty": difficulty,
            "f1": f1,
            "floor": floor,
            "passed": passed,
            "class_metrics": metrics["by_task"][task]["by_class"],
            "class_support": metrics["by_task"][task]["class_support"],
        }
    complete_task_macro = (
        mean(numeric_task_f1) if len(numeric_task_f1) == len(required_tasks) else None
    )
    baseline_macro = float(manifest.trained_annotator_baseline["task_macro_f1"])
    noninferiority_threshold = max(
        0.0,
        baseline_macro - PROMOTION_NONINFERIORITY_MARGIN,
    )
    noninferiority_passed = (
        complete_task_macro is not None and complete_task_macro >= noninferiority_threshold
    )

    model_kind = str(manifest.operating_policy["model_kind"])
    probabilistic = model_kind == "PROBABILISTIC"
    calibration_reported = bool(
        metrics["calibration"]["status"] == "available"
        and metrics["brier_score"] is not None
        and metrics["ece_10_bin"] is not None
    )
    coverage_available = all(
        metrics["by_task"][task]["coverage"]["status"] == "available"
        for task in required_tasks
    )
    selective_prediction = (
        {
            "status": "AVAILABLE" if coverage_available else "UNAVAILABLE",
            "required_for_model_kind": True,
            "operating_policy": manifest.operating_policy,
            "reason": (
                None
                if coverage_available
                else "prediction_abstention_decisions_are_not_persisted_per_eligible_unit"
            ),
            "test_time_threshold_selection_allowed": False,
            "universal_coverage_target": None,
        }
        if probabilistic
        else {
            "status": "NOT_APPLICABLE_DETERMINISTIC_MODEL",
            "required_for_model_kind": False,
            "test_time_threshold_selection_allowed": False,
            "universal_coverage_target": None,
        }
    )
    retrieval_gate = _retrieval_gate(
        str(manifest.comparison_protocol.get("promotion_scope", "PRIMITIVE_TASKS")),
        manifest.retrieval_evidence,
    )
    task_floors_passed = all(item["passed"] for item in task_gates.values())
    preserved_point_gates_passed = bool(
        task_floors_passed
        and noninferiority_passed
        and reference_independence["fully_independent_reference"]
        and (not probabilistic or calibration_reported)
        and (not probabilistic or coverage_available)
        and retrieval_gate["passed"]
    )
    report = {
        "schema": "hetaira.reference-promotion-report.v1",
        "manifest_id": manifest.id,
        "manifest_hash": manifest.manifest_hash,
        "annotation_set_id": annotation_set.id,
        "annotation_set_manifest_hash": annotation_set.manifest_hash,
        "analysis_run_id": run.id,
        "producer_identity": manifest.producer_identity,
        "producer_hash": manifest.producer_hash,
        "codebook_identity": manifest.codebook_identity,
        "development_population_hash": manifest.development_population_hash,
        "heldout_population_hash": manifest.heldout_population_hash,
        "split_unit_policies": [
            {
                "id": policy.id,
                "task": policy.task,
                "manifest_hash": policy.manifest_hash,
                "generalization_target": policy.generalization_target,
                "claim_scope": policy.claim_scope,
                "limitation": policy.limitation,
            }
            for policy in sorted(policies, key=lambda item: item.task)
        ],
        "comparison_protocol": manifest.comparison_protocol,
        "uncertainty_procedure": {
            **manifest.uncertainty_procedure,
            "frozen_before_heldout_evaluation": True,
            "execution_status": "NOT_EXECUTED_BY_REFERENCE_PROMOTION_GATE",
            "role": "complements_preserved_gates_without_weakening_them",
        },
        "trained_annotator_baseline": manifest.trained_annotator_baseline,
        "reference_independence": reference_independence,
        "heldout_metrics": metrics,
        "task_gates": task_gates,
        "noninferiority_gate": {
            "metric": "task_macro_f1",
            "model_task_macro_f1": complete_task_macro,
            "trained_annotator_task_macro_f1": baseline_macro,
            "margin": PROMOTION_NONINFERIORITY_MARGIN,
            "minimum_acceptable_macro_f1": noninferiority_threshold,
            "point_estimate_passed": noninferiority_passed,
            "statistical_noninferiority_established": False,
            "reason": "frozen_uncertainty_procedure_not_executed_by_this_gate",
            "incomplete_task_metrics_fail_closed": complete_task_macro is None,
        },
        "calibration_gate": {
            "model_kind": model_kind,
            "required": probabilistic,
            "reported": calibration_reported if probabilistic else None,
            "brier_score": metrics["brier_score"] if probabilistic else None,
            "ece_10_bin": metrics["ece_10_bin"] if probabilistic else None,
            "raw_confidence_is_probability": False,
        },
        "selective_prediction": selective_prediction,
        "retrieval_gate": retrieval_gate,
        "reserved_challenge_sets": [
            {
                "name": name,
                "status": "RESERVED_NOT_ESTABLISHED_BY_THIS_EVALUATION",
            }
            for name in RESERVED_CHALLENGE_SETS
        ],
        "gate_summary": {
            "task_floors_passed": task_floors_passed,
            "noninferiority_point_estimate_passed": noninferiority_passed,
            "independent_multi_human_reference": reference_independence[
                "fully_independent_reference"
            ],
            "retrieval_gate_passed": retrieval_gate["passed"],
            "probabilistic_requirements_passed": (
                (calibration_reported and coverage_available) if probabilistic else True
            ),
            "preserved_point_gates_passed": preserved_point_gates_passed,
            "failed_tasks": sorted(
                task for task, result in task_gates.items() if not result["passed"]
            ),
            "unqualified_composite_point_gate_passed": preserved_point_gates_passed,
            "unqualified_composite_gate_open": False,
            "promotion_disposition": "PROVISIONAL",
            "scientific_promotion_activated": False,
            "reason": (
                "REF-02 evaluates frozen point gates but does not execute the frozen uncertainty "
                "procedure or itself promote a delivered method"
            ),
        },
        "downstream_claim_guards": {
            "forecasting_requires_forward_time_evaluation": True,
            "pivotalness_requires_calibrated_prospectively_validated_forecaster": True,
            "requirements_satisfied_by_this_report": False,
        },
    }
    result = ReferencePromotionResult(
        id=new_id(),
        manifest_id=manifest.id,
        report=report,
        content_hash=_canonical_hash(report),
    )
    session.add(result)
    session.commit()
    return report


def _promotion_split_policies(
    session: Session,
    annotation_set: AnnotationSet,
    split_policy_ids: list[str],
    required_tasks: set[str],
) -> list[SplitUnitPolicy]:
    if not split_policy_ids:
        raise ValueError("promotion evaluation requires typed SplitUnitPolicy identities")
    policies = list(
        session.scalars(select(SplitUnitPolicy).where(SplitUnitPolicy.id.in_(split_policy_ids)))
    )
    if len(policies) != len(set(split_policy_ids)):
        raise ValueError("one or more SplitUnitPolicy identities are missing")
    if any(policy.annotation_set_id != annotation_set.id for policy in policies):
        raise ValueError("SplitUnitPolicy belongs to a different promotion reference")
    if {policy.task for policy in policies} != required_tasks:
        raise ValueError("SplitUnitPolicy identities must cover every promotion task exactly once")
    return validate_split_policy_integrity(
        session,
        annotation_set,
        policies=policies,
    )


def _promotion_task_difficulty(required_tasks: set[str]) -> dict[str, str]:
    unknown = required_tasks - set(PROMOTION_TASK_DIFFICULTY)
    if unknown:
        raise ValueError(
            f"promotion task difficulty is not registered for tasks: {sorted(unknown)}"
        )
    return {task: PROMOTION_TASK_DIFFICULTY[task] for task in sorted(required_tasks)}


def _promotion_uncertainty_procedure(procedure: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(procedure, dict) or not procedure:
        raise ValueError("promotion evaluation requires an explicit uncertainty procedure")
    method = str(procedure.get("method", "")).strip()
    if not method:
        raise ValueError("uncertainty procedure requires a named method")
    if procedure.get("selected_on") != "development":
        raise ValueError("uncertainty procedure must be selected on development data")
    return {**procedure, "method": method, "selected_on": "development"}


def _promotion_operating_policy(model_kind: str, policy: dict[str, Any]) -> dict[str, Any]:
    if model_kind not in {"DETERMINISTIC", "PROBABILISTIC"}:
        raise ValueError("model_kind must be DETERMINISTIC or PROBABILISTIC")
    if not isinstance(policy, dict):
        raise ValueError("promotion operating policy must be an explicit object")
    threshold = policy.get("abstention_threshold")
    selected_on = policy.get("threshold_selected_on")
    if model_kind == "PROBABILISTIC":
        if not isinstance(threshold, (int, float)) or isinstance(threshold, bool):
            raise ValueError("probabilistic promotion requires a frozen abstention threshold")
        if not 0 <= float(threshold) <= 1:
            raise ValueError("abstention threshold must be between 0 and 1")
        if selected_on != "development":
            raise ValueError("abstention threshold must be selected on development data")
    elif threshold is not None or selected_on not in {None, "not_applicable"}:
        raise ValueError("deterministic promotion cannot invent an abstention threshold")
    if policy.get("test_time_retuning_allowed") is True:
        raise ValueError("promotion operating policy cannot allow test-time threshold retuning")
    return {
        **policy,
        "model_kind": model_kind,
        "abstention_threshold": float(threshold) if threshold is not None else None,
        "threshold_selected_on": selected_on or "not_applicable",
        "test_time_retuning_allowed": False,
    }


def _promotion_retrieval_evidence(
    promotion_scope: str,
    evidence: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if promotion_scope == "SYNTHESIS" and evidence is None:
        raise ValueError("synthesis promotion requires frozen retrieval evaluation evidence")
    if evidence is None:
        return None
    required = {
        "source_reference",
        "evidence_hash",
        "query_population_hash",
        "query_count",
        "all_queries_russian",
        "recall_at_20",
    }
    if set(evidence) != required:
        raise ValueError("retrieval evidence must contain the complete frozen REF-02 contract")
    if not str(evidence["source_reference"]).strip():
        raise ValueError("retrieval evidence requires a source reference")
    for key in ("evidence_hash", "query_population_hash"):
        value = str(evidence[key])
        if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
            raise ValueError(f"{key} must be a lowercase SHA-256 hash")
    query_count = evidence["query_count"]
    if not isinstance(query_count, int) or isinstance(query_count, bool) or query_count < 0:
        raise ValueError("retrieval query_count must be a non-negative integer")
    recall = evidence["recall_at_20"]
    if not isinstance(recall, (int, float)) or isinstance(recall, bool) or not 0 <= recall <= 1:
        raise ValueError("retrieval recall_at_20 must be between 0 and 1")
    if not isinstance(evidence["all_queries_russian"], bool):
        raise ValueError("all_queries_russian must be boolean")
    return {
        **evidence,
        "source_reference": str(evidence["source_reference"]).strip(),
        "evidence_hash": str(evidence["evidence_hash"]),
        "query_population_hash": str(evidence["query_population_hash"]),
        "recall_at_20": float(recall),
    }


def _promotion_population_hash(
    annotation_set: AnnotationSet,
    units: list[AnnotationUnit],
) -> str:
    return _canonical_hash(
        {
            "annotation_set_id": annotation_set.id,
            "annotation_set_manifest_hash": annotation_set.manifest_hash,
            "members": [
                {
                    "unit_id": unit.id,
                    "object_id": unit.object_id,
                    "revision_id": unit.revision_id,
                    "group_id": unit.group_id,
                    "split": unit.split,
                }
                for unit in sorted(units, key=lambda item: (item.ordinal, item.id))
            ],
        }
    )


def _trained_annotator_baseline(
    session: Session,
    annotation_set: AnnotationSet,
    units: list[AnnotationUnit],
    annotator_identity: str,
    slot: str,
) -> dict[str, Any]:
    required_tasks = sorted(annotation_set.sampling_spec.get("required_tasks", []))
    unit_ids = [unit.id for unit in units]
    judgments = list(
        session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == annotation_set.id,
                GoldTaskJudgment.unit_id.in_(unit_ids),
                GoldTaskJudgment.slot.in_([slot, "FINAL"]),
            )
        )
    )
    by_key_slot = {(item.unit_id, item.task, item.slot): item for item in judgments}
    annotation_links = list(
        session.scalars(
            select(GoldJudgmentAnnotation).where(
                GoldJudgmentAnnotation.judgment_id.in_([item.id for item in judgments])
            )
        )
    )
    annotations_by_judgment: dict[str, list[Annotation]] = defaultdict(list)
    for link in annotation_links:
        annotation = session.get(Annotation, link.annotation_id)
        if annotation is not None:
            annotations_by_judgment[link.judgment_id].append(annotation)

    by_task: dict[str, dict[str, Any]] = {}
    evidence_rows: list[dict[str, Any]] = []
    for task in required_tasks:
        evaluator = TASK_EVALUATORS[task]
        tp = fp = fn = 0
        compared_units = 0
        for unit in units:
            final = by_key_slot.get((unit.id, task, "FINAL"))
            human = by_key_slot.get((unit.id, task, slot))
            if final is None or final.status == "NOT_ANNOTATED":
                raise ValueError("trained annotator baseline requires complete FINAL judgments")
            if human is None or human.status == "NOT_ANNOTATED":
                raise ValueError("trained annotator baseline does not cover every held-out task")
            if human.annotator != annotator_identity:
                raise ValueError(
                    "trained annotator baseline must use one real annotator across held-out tasks"
                )
            if human.status == "ABSTAIN" and final.status != "ABSTAIN":
                raise ValueError(
                    "trained annotator baseline requires complete non-abstaining "
                    "comparator coverage"
                )
            human_annotations = annotations_by_judgment[human.id]
            final_annotations = annotations_by_judgment[final.id]
            evidence_rows.extend(
                [
                    _judgment_evidence_row(human, human_annotations),
                    _judgment_evidence_row(final, final_annotations),
                ]
            )
            if final.status == "ABSTAIN":
                continue
            compared_units += 1
            matches = greedy_matches(evaluator, final_annotations, human_annotations)
            tp += len(matches)
            fn += len(final_annotations) - len(matches)
            fp += len(human_annotations) - len(matches)
        precision = tp / (tp + fp) if tp + fp else 0 if fn else None
        recall = tp / (tp + fn) if tp + fn else 0 if fp else None
        has_positive = bool(tp + fp + fn)
        f1 = (
            2 * precision * recall / (precision + recall)
            if has_positive
            and precision is not None
            and recall is not None
            and precision + recall
            else 0
            if has_positive
            else None
        )
        by_task[task] = {
            "true_positive": tp,
            "false_positive": fp,
            "false_negative": fn,
            "f1": f1,
            "compared_units": compared_units,
        }
    numeric_f1 = [float(result["f1"]) for result in by_task.values() if result["f1"] is not None]
    task_macro_f1 = mean(numeric_f1) if numeric_f1 else None
    if task_macro_f1 is None:
        raise ValueError("trained annotator baseline has no measurable positive task support")
    return {
        "annotator_identity": annotator_identity,
        "slot": slot,
        "task_macro_f1": task_macro_f1,
        "by_task": by_task,
        "heldout_population_hash": _promotion_population_hash(annotation_set, units),
        "evidence_hash": _canonical_hash(sorted(evidence_rows, key=lambda row: row["id"])),
        "source": "persisted_human_judgments_vs_FINAL",
    }


def _heldout_reference_independence(
    session: Session,
    annotation_set: AnnotationSet,
    units: list[AnnotationUnit],
) -> dict[str, Any]:
    required_tasks = sorted(annotation_set.sampling_spec.get("required_tasks", []))
    unit_ids = [unit.id for unit in units]
    judgments = list(
        session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == annotation_set.id,
                GoldTaskJudgment.unit_id.in_(unit_ids),
                GoldTaskJudgment.slot.in_(["A", "B", "FINAL"]),
            )
        )
    )
    by_key_slot = {(item.unit_id, item.task, item.slot): item for item in judgments}
    complete_required_roles = 0
    expected_double_unit_tasks = 0
    complete_double_unit_tasks = 0
    failures: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    for unit in units:
        double_required = bool(unit.strata.get("double_annotation_required"))
        for task in required_tasks:
            required_slots = ["A", "FINAL"]
            if double_required:
                required_slots.insert(1, "B")
                expected_double_unit_tasks += 1
            judgments_for_task = {
                slot: by_key_slot.get((unit.id, task, slot))
                for slot in ("A", "B", "FINAL")
            }
            complete = all(
                (judgment := judgments_for_task[slot]) is not None
                and judgment.status != "NOT_ANNOTATED"
                and bool(judgment.annotator)
                for slot in required_slots
            )
            identities = {
                judgments_for_task[slot].annotator
                for slot in required_slots
                if judgments_for_task[slot] is not None
                and judgments_for_task[slot].annotator
            }
            independent = complete and len(identities) == len(required_slots)
            if independent:
                complete_required_roles += 1
                if double_required:
                    complete_double_unit_tasks += 1
            else:
                failures.append(
                    {
                        "unit_id": unit.id,
                        "task": task,
                        "required_slots": required_slots,
                        "reason": "requires_distinct_complete_protocol_required_human_judgments",
                    }
                )
            for judgment in judgments_for_task.values():
                if judgment is not None:
                    evidence_rows.append(
                        {
                            "id": judgment.id,
                            "unit_id": judgment.unit_id,
                            "task": judgment.task,
                            "slot": judgment.slot,
                            "status": judgment.status,
                            "annotator": judgment.annotator,
                            "submitted_at": (
                                judgment.submitted_at.isoformat()
                                if judgment.submitted_at is not None
                                else None
                            ),
                        }
                    )
    expected = len(units) * len(required_tasks)
    return {
        "expected_unit_tasks": expected,
        "complete_distinct_required_role_unit_tasks": complete_required_roles,
        "expected_double_unit_tasks": expected_double_unit_tasks,
        "complete_distinct_A_B_FINAL_double_unit_tasks": complete_double_unit_tasks,
        "fully_independent_reference": complete_required_roles == expected and expected > 0,
        "single_units_require": ["A", "FINAL"],
        "double_units_require": ["A", "B", "FINAL"],
        "failures": failures,
        "evidence_hash": _canonical_hash(sorted(evidence_rows, key=lambda row: row["id"])),
        "one_human_reference_can_promote": False,
    }


def _judgment_evidence_row(
    judgment: GoldTaskJudgment,
    annotations: list[Annotation],
) -> dict[str, Any]:
    return {
        "id": judgment.id,
        "unit_id": judgment.unit_id,
        "task": judgment.task,
        "slot": judgment.slot,
        "status": judgment.status,
        "annotator": judgment.annotator,
        "submitted_at": (
            judgment.submitted_at.isoformat() if judgment.submitted_at is not None else None
        ),
        "annotations": sorted(
            [
                {
                    "id": annotation.id,
                    "kind": annotation.kind,
                    "value": annotation.value,
                    "evidence": annotation.evidence,
                }
                for annotation in annotations
            ],
            key=lambda item: item["id"],
        ),
    }


def _retrieval_gate(
    promotion_scope: str,
    evidence: dict[str, Any] | None,
) -> dict[str, Any]:
    if promotion_scope != "SYNTHESIS":
        return {
            "required": False,
            "passed": True,
            "minimum_russian_queries": RETRIEVAL_MIN_RUSSIAN_QUERIES,
            "minimum_recall_at_20": RETRIEVAL_MIN_RECALL_AT_20,
            "evidence": None,
        }
    if evidence is None:
        return {
            "required": True,
            "passed": False,
            "minimum_russian_queries": RETRIEVAL_MIN_RUSSIAN_QUERIES,
            "minimum_recall_at_20": RETRIEVAL_MIN_RECALL_AT_20,
            "evidence": None,
        }
    passed = bool(
        evidence["all_queries_russian"]
        and int(evidence["query_count"]) >= RETRIEVAL_MIN_RUSSIAN_QUERIES
        and float(evidence["recall_at_20"]) >= RETRIEVAL_MIN_RECALL_AT_20
    )
    return {
        "required": True,
        "passed": passed,
        "minimum_russian_queries": RETRIEVAL_MIN_RUSSIAN_QUERIES,
        "minimum_recall_at_20": RETRIEVAL_MIN_RECALL_AT_20,
        "evidence": evidence,
    }


def create_chronological_evaluation_manifest(
    session: Session,
    annotation_set_id: str,
    analysis_run_id: str,
    *,
    split_policy_ids: list[str],
    slices: list[dict[str, Any]],
    minimum_support: dict[str, Any],
    evaluation_splits: list[str],
    uncertainty_procedure: dict[str, Any],
    whole_corpus_holdout_manifest_id: str | None = None,
    operating_policy: dict[str, Any],
) -> ChronologicalEvaluationManifest:
    annotation_set = session.get(AnnotationSet, annotation_set_id)
    run = session.get(AnalysisRun, analysis_run_id)
    if annotation_set is None or run is None:
        raise LookupError("annotation set or analysis run not found")
    if annotation_set.status != "frozen":
        raise ValueError("chronological evaluation requires a frozen reference set")
    if run.status != "completed" or run.completed_at is None:
        raise ValueError("chronological evaluation requires a completed analysis run")
    if run.snapshot_id != annotation_set.snapshot_id:
        raise ValueError("analysis run and reference set must use the same snapshot")
    if annotation_set.sampling_spec.get("judgment_protocol") != "blind_ab_final_v1":
        raise ValueError("chronological primitive evaluation requires FINAL task judgments")
    required_tasks = set(annotation_set.sampling_spec.get("required_tasks", []))
    if not split_policy_ids:
        raise ValueError("chronological evaluation requires typed SplitUnitPolicy identities")
    policies = list(
        session.scalars(
            select(SplitUnitPolicy).where(SplitUnitPolicy.id.in_(split_policy_ids))
        )
    )
    if len(policies) != len(set(split_policy_ids)):
        raise ValueError("one or more SplitUnitPolicy identities are missing")
    if any(policy.annotation_set_id != annotation_set.id for policy in policies):
        raise ValueError("SplitUnitPolicy belongs to a different reference population")
    if {policy.task for policy in policies} != required_tasks:
        raise ValueError("SplitUnitPolicy identities must cover every evaluated task exactly once")
    validate_split_policy_integrity(session, annotation_set, policies=policies)

    normalized_slices = _normalize_chronological_slices(slices)
    normalized_support = _validate_minimum_support(minimum_support, required_tasks)
    normalized_uncertainty = _chronological_uncertainty_procedure(uncertainty_procedure)
    normalized_splits = sorted(set(evaluation_splits))
    if not normalized_splits:
        raise ValueError("evaluation_splits must be chosen explicitly")
    if set(normalized_splits) - {"train", "development", "test"}:
        raise ValueError("evaluation_splits must use train, development, or test")
    whole_corpus_holdout = _whole_corpus_holdout_identity(
        session,
        annotation_set,
        whole_corpus_holdout_manifest_id,
    )
    if whole_corpus_holdout["status"] == "bound" and set(normalized_splits) != set(
        whole_corpus_holdout["annotation_set_splits"]
    ):
        raise ValueError(
            "whole-corpus holdout evaluation must include every frozen split in the reference"
        )

    producer_identity = _chronological_producer_identity(session, run)
    producer_hash = _canonical_hash(producer_identity)
    codebook_identity = {
        "key": annotation_set.codebook_key,
        "version": annotation_set.codebook_version,
        "artifact_hash": annotation_set.codebook_artifact_hash,
    }
    frozen_operating_policy = _chronological_operating_policy(
        operating_policy,
        evaluation_splits=normalized_splits,
        uncertainty_procedure=normalized_uncertainty,
        whole_corpus_holdout=whole_corpus_holdout,
    )
    payload = {
        "annotation_set_id": annotation_set.id,
        "annotation_set_manifest_hash": annotation_set.manifest_hash,
        "analysis_run_id": run.id,
        "evaluation_version": CHRONOLOGICAL_EVALUATION_VERSION,
        "split_policy_ids": sorted(split_policy_ids),
        "split_policy_hashes": sorted(policy.manifest_hash for policy in policies),
        "producer_identity": producer_identity,
        "producer_hash": producer_hash,
        "codebook_identity": codebook_identity,
        "slice_spec": normalized_slices,
        "minimum_support": normalized_support,
        "operating_policy": frozen_operating_policy,
    }
    manifest_hash = _canonical_hash(payload)
    existing = session.scalar(
        select(ChronologicalEvaluationManifest).where(
            ChronologicalEvaluationManifest.manifest_hash == manifest_hash
        )
    )
    if existing is not None:
        return existing
    manifest = ChronologicalEvaluationManifest(
        id=new_id(),
        annotation_set_id=annotation_set.id,
        analysis_run_id=run.id,
        evaluation_version=CHRONOLOGICAL_EVALUATION_VERSION,
        split_policy_ids=sorted(split_policy_ids),
        producer_identity=producer_identity,
        producer_hash=producer_hash,
        codebook_identity=codebook_identity,
        slice_spec=normalized_slices,
        minimum_support=normalized_support,
        operating_policy=frozen_operating_policy,
        manifest_hash=manifest_hash,
        frozen_at=datetime.now(UTC),
    )
    session.add(manifest)
    session.commit()
    return manifest


def evaluate_chronological_manifest(
    session: Session,
    manifest_id: str,
) -> dict[str, Any]:
    manifest = session.get(ChronologicalEvaluationManifest, manifest_id)
    if manifest is None:
        raise LookupError("chronological evaluation manifest not found")
    existing = session.scalar(
        select(ChronologicalEvaluationResult).where(
            ChronologicalEvaluationResult.manifest_id == manifest.id
        )
    )
    if existing is not None:
        return existing.report
    annotation_set = session.get(AnnotationSet, manifest.annotation_set_id)
    run = session.get(AnalysisRun, manifest.analysis_run_id)
    if annotation_set is None or run is None:
        raise RuntimeError("chronological evaluation dependencies are missing")
    if annotation_set.status != "frozen":
        raise ValueError("reference set is no longer frozen")
    if manifest.evaluation_version == CHRONOLOGICAL_EVALUATION_VERSION:
        if run.status != "completed" or run.completed_at is None:
            raise ValueError("analysis run is no longer completed")
        current_producer_identity = _chronological_producer_identity(session, run)
    else:
        current_producer_identity = _producer_identity(run)
    if _canonical_hash(current_producer_identity) != manifest.producer_hash:
        raise ValueError("analysis producer identity changed after evaluation manifest freeze")
    current_codebook = {
        "key": annotation_set.codebook_key,
        "version": annotation_set.codebook_version,
        "artifact_hash": annotation_set.codebook_artifact_hash,
    }
    if current_codebook != manifest.codebook_identity:
        raise ValueError("codebook identity changed after evaluation manifest freeze")
    policies = list(
        session.scalars(
            select(SplitUnitPolicy).where(SplitUnitPolicy.id.in_(manifest.split_policy_ids))
        )
    )
    required_tasks = set(annotation_set.sampling_spec.get("required_tasks", []))
    if len(policies) != len(set(manifest.split_policy_ids)) or {
        policy.task for policy in policies
    } != required_tasks:
        raise ValueError("frozen SplitUnitPolicy identities are incomplete")
    if any(policy.annotation_set_id != annotation_set.id for policy in policies):
        raise ValueError("frozen SplitUnitPolicy points at another reference population")
    validate_split_policy_integrity(session, annotation_set, policies=policies)
    frozen_holdout = manifest.operating_policy.get("whole_corpus_holdout")
    if isinstance(frozen_holdout, dict) and frozen_holdout.get("status") == "bound":
        current_holdout = _whole_corpus_holdout_identity(
            session,
            annotation_set,
            str(frozen_holdout.get("manifest_id", "")),
        )
        if current_holdout != frozen_holdout:
            raise ValueError(
                "whole-corpus holdout identity changed after evaluation manifest freeze"
            )

    evaluation_splits = set(manifest.operating_policy.get("evaluation_splits", []))
    if not evaluation_splits:
        raise ValueError("frozen evaluation manifest has no evaluation split")
    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(
                AnnotationUnit.annotation_set_id == annotation_set.id,
                AnnotationUnit.split.in_(evaluation_splits),
            )
            .order_by(AnnotationUnit.ordinal)
        )
    )
    aggregate_metrics = evaluate_task_judgments(
        session,
        annotation_set,
        run,
        units=units,
    )
    aggregate_support = _support_assessment(aggregate_metrics, manifest.minimum_support)
    unit_rows = _evaluation_unit_rows(session, units)
    aggregate_composition, aggregate_sets = _composition_profile(unit_rows)
    uncertainty_procedure = manifest.operating_policy.get("uncertainty_procedure")
    aggregate_uncertainty = _chronological_uncertainty_report(
        session,
        annotation_set,
        run,
        units,
        policies,
        uncertainty_procedure,
        scope_key="aggregate",
    )

    slice_results: list[dict[str, Any]] = []
    previous_sets: dict[str, set[str]] | None = None
    for slice_spec in manifest.slice_spec:
        start = _parse_frozen_datetime(str(slice_spec["start_at"]))
        end = _parse_frozen_datetime(str(slice_spec["end_at"]))
        slice_unit_ids = {
            row["unit_id"]
            for row in unit_rows
            if start <= row["resolved_timestamp"] < end
        }
        slice_units = [unit for unit in units if unit.id in slice_unit_ids]
        metrics = evaluate_task_judgments(
            session,
            annotation_set,
            run,
            units=slice_units,
        )
        support = _support_assessment(metrics, manifest.minimum_support)
        slice_rows = [row for row in unit_rows if row["unit_id"] in slice_unit_ids]
        composition, composition_sets = _composition_profile(slice_rows)
        composition_change = _composition_change(previous_sets, composition_sets)
        aggregate_composition_difference = _composition_change(
            aggregate_sets,
            composition_sets,
        )
        probabilistic_tasks = sorted(
            task
            for task, task_result in metrics["by_task"].items()
            if task_result["calibration"]["status"] == "available"
        )
        slice_uncertainty = _chronological_uncertainty_report(
            session,
            annotation_set,
            run,
            slice_units,
            policies,
            uncertainty_procedure,
            scope_key=f"slice:{slice_spec['key']}",
        )
        slice_results.append(
            {
                "slice": slice_spec,
                "evidence_status": (
                    "SUPPORTED" if support["sufficient"] else "INSUFFICIENT_SUPPORT"
                ),
                "support": support,
                "metrics": metrics,
                "uncertainty": {
                    "probabilistic_tasks": probabilistic_tasks,
                    "calibration_reported_in_task_metrics": bool(probabilistic_tasks),
                    "sampling_intervals": slice_uncertainty,
                },
                "composition": composition,
                "composition_change_from_previous_slice": composition_change,
                "composition_difference_from_aggregate": aggregate_composition_difference,
            }
        )
        previous_sets = composition_sets

    reference_drift = _reference_drift_context(session, annotation_set.id)
    report = {
        "schema": "hetaira.chronological-evaluation-report.v1",
        "evaluation_version": manifest.evaluation_version,
        "manifest_id": manifest.id,
        "manifest_hash": manifest.manifest_hash,
        "annotation_set_id": annotation_set.id,
        "annotation_set_manifest_hash": annotation_set.manifest_hash,
        "analysis_run_id": run.id,
        "producer_identity": manifest.producer_identity,
        "producer_hash": manifest.producer_hash,
        "codebook_identity": manifest.codebook_identity,
        "split_unit_policies": [
            {
                "id": policy.id,
                "task": policy.task,
                "manifest_hash": policy.manifest_hash,
                "generalization_target": policy.generalization_target,
                "claim_scope": policy.claim_scope,
                "limitation": policy.limitation,
            }
            for policy in sorted(policies, key=lambda item: item.task)
        ],
        "operating_policy": manifest.operating_policy,
        "whole_corpus_holdout": manifest.operating_policy.get(
            "whole_corpus_holdout",
            {"status": "not_bound"},
        ),
        "minimum_support": manifest.minimum_support,
        "aggregate_holdout": {
            "scope": manifest.operating_policy.get("whole_corpus_holdout", {}).get(
                "claim_scope",
                "selected_frozen_splits_only",
            ),
            "evaluation_splits": sorted(evaluation_splits),
            "evidence_status": (
                "SUPPORTED"
                if aggregate_support["sufficient"]
                else "INSUFFICIENT_SUPPORT"
            ),
            "support": aggregate_support,
            "metrics": aggregate_metrics,
            "uncertainty": aggregate_uncertainty,
            "composition": aggregate_composition,
        },
        "chronological_slices": slice_results,
        "reference_and_codebook_drift": reference_drift,
        "interpretation": {
            "performance_change_and_reference_drift_are_separate": True,
            "performance_change_is_not_attributed_to_one_cause": True,
            "retrospective_fixed_producer_report": True,
            "prospective_performance_proof": False,
            "later_slices_may_retune_earlier_model_or_threshold": False,
            "whole_corpus_holdout_evidence": bool(
                manifest.operating_policy.get("whole_corpus_holdout", {}).get("status")
                == "bound"
            ),
            "independent_external_holdout_evidence": bool(
                manifest.operating_policy.get("whole_corpus_holdout", {}).get(
                    "independent_external_evidence"
                )
            ),
            "obs_03_fit_and_feature_availability_boundary": {
                "status": "NOT_ESTABLISHED_BY_REF_05",
                "reason": (
                    "prospective claims require producer-level fitting and feature-availability "
                    "evidence outside this retrospective report"
                ),
            },
            "activates_supervised_training": False,
            "activates_forecasting": False,
            "activates_scientific_promotion": False,
        },
    }
    content_hash = _canonical_hash(report)
    result = ChronologicalEvaluationResult(
        id=new_id(),
        manifest_id=manifest.id,
        report=report,
        content_hash=content_hash,
    )
    session.add(result)
    session.commit()
    return report


def _producer_identity(run: AnalysisRun) -> dict[str, Any]:
    return {
        "analysis_run_id": run.id,
        "run_type": run.run_type,
        "snapshot_id": run.snapshot_id,
        "configuration": run.configuration,
    }


def _chronological_producer_identity(
    session: Session,
    run: AnalysisRun,
) -> dict[str, Any]:
    identity = _producer_identity(run)
    annotations = list(
        session.scalars(
            select(Annotation)
            .where(Annotation.run_id == run.id)
            .order_by(Annotation.id)
        )
    )
    prediction_records = [
        {
            "id": annotation.id,
            "snapshot_id": annotation.snapshot_id,
            "object_type": annotation.object_type,
            "object_id": annotation.object_id,
            "kind": annotation.kind,
            "value": annotation.value,
            "evidence": annotation.evidence,
            "status": annotation.status,
            "raw_confidence": annotation.raw_confidence,
            "calibrated_confidence": annotation.calibrated_confidence,
            "alternatives": annotation.alternatives,
            "provenance": annotation.provenance,
            "superseded_by": annotation.superseded_by,
            "payload_chunk_id": annotation.payload_chunk_id,
            "payload_row_index": annotation.payload_row_index,
        }
        for annotation in annotations
    ]
    return {
        **identity,
        "status": run.status,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "prediction_output": {
            "annotation_count": len(prediction_records),
            "content_hash": _canonical_hash(prediction_records),
        },
    }


def _chronological_operating_policy(
    policy: dict[str, Any],
    *,
    evaluation_splits: list[str],
    uncertainty_procedure: dict[str, Any],
    whole_corpus_holdout: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(policy, dict):
        raise ValueError("operating_policy must be an explicit object")
    if policy.get("test_time_retuning_allowed") not in {None, False}:
        raise ValueError("chronological evaluation cannot allow test-time retuning")
    threshold_retuning = policy.get("threshold_retuning")
    if threshold_retuning is not None and str(threshold_retuning).casefold() != "forbidden":
        raise ValueError("chronological evaluation cannot allow later-slice threshold retuning")
    if policy.get("later_slice_threshold_retuning_allowed") not in {None, False}:
        raise ValueError("chronological evaluation cannot allow later-slice threshold retuning")
    if policy.get("later_slice_model_refit_allowed") not in {None, False}:
        raise ValueError("chronological evaluation cannot allow later-slice model refitting")
    return {
        **policy,
        "evaluation_splits": evaluation_splits,
        "uncertainty_procedure": uncertainty_procedure,
        "whole_corpus_holdout": whole_corpus_holdout,
        "threshold_retuning": "forbidden",
        "test_time_retuning_allowed": False,
        "later_slice_threshold_retuning_allowed": False,
        "later_slice_model_refit_allowed": False,
    }


def _chronological_uncertainty_procedure(procedure: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(procedure, dict) or not procedure:
        raise ValueError("chronological evaluation requires an explicit uncertainty procedure")
    method = str(procedure.get("method", "")).strip()
    if method != "connected_group_bootstrap_percentile":
        raise ValueError(
            "chronological uncertainty method must be connected_group_bootstrap_percentile"
        )
    repetitions = procedure.get("repetitions")
    if not isinstance(repetitions, int) or isinstance(repetitions, bool) or repetitions < 2:
        raise ValueError("chronological bootstrap repetitions must be an integer of at least two")
    confidence_level = procedure.get("confidence_level")
    if (
        not isinstance(confidence_level, (int, float))
        or isinstance(confidence_level, bool)
        or not 0 < float(confidence_level) < 1
    ):
        raise ValueError("chronological bootstrap confidence_level must be between zero and one")
    seed = procedure.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("chronological bootstrap seed must be an explicit integer")
    return {
        **procedure,
        "method": method,
        "repetitions": repetitions,
        "confidence_level": float(confidence_level),
        "seed": seed,
        "resampling_unit": "frozen_split_connected_group",
        "frozen_before_evaluation": True,
    }


def _whole_corpus_holdout_identity(
    session: Session,
    annotation_set: AnnotationSet,
    manifest_id: str | None,
) -> dict[str, Any]:
    if manifest_id is None:
        return {
            "status": "not_bound",
            "manifest_id": None,
            "claim_scope": "selected_frozen_splits_only",
            "independent_external_evidence": False,
        }
    manifest_id = manifest_id.strip()
    if not manifest_id:
        raise ValueError("whole-corpus holdout manifest identity cannot be blank")
    manifest = session.get(PopulationManifest, manifest_id)
    if manifest is None or manifest.selector != DOMAIN_HOLDOUT_SELECTOR:
        raise ValueError("whole-corpus holdout manifest is missing or has the wrong selector")
    if manifest.status != "completed":
        raise ValueError("whole-corpus holdout manifest must be completed")
    if manifest.snapshot_id != annotation_set.snapshot_id:
        raise ValueError("whole-corpus holdout and reference set must use the same snapshot")
    metadata = manifest.source_lineage.get("selector_metadata", {})
    if (
        metadata.get("held_out_whole_corpus") is not True
        or metadata.get("selection_mode") != "WHOLE_CORPUS_HOLDOUT"
        or metadata.get("active_learning_permitted") is not False
    ):
        raise ValueError("population manifest is not a frozen whole-corpus holdout contract")

    snapshot_rows = list(
        session.execute(
            select(SnapshotMessageRevision, Message)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .where(SnapshotMessageRevision.snapshot_id == annotation_set.snapshot_id)
            .order_by(Message.conversation_id, Message.resolved_timestamp, Message.id)
        )
    )
    snapshot_records = [
        {
            "ordinal": ordinal,
            "object_type": "message_revision",
            "object_id": membership.message_id,
            "revision_id": membership.revision_id,
            "conversation_id": message.conversation_id,
        }
        for ordinal, (membership, message) in enumerate(snapshot_rows)
    ]
    snapshot_population_bytes = (
        (
            "\n".join(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                for record in snapshot_records
            )
            + "\n"
        ).encode()
        if snapshot_records
        else b""
    )
    expected_population_hash = hashlib.sha256(snapshot_population_bytes).hexdigest()
    if (
        manifest.population_count != len(snapshot_records)
        or manifest.population_hash != expected_population_hash
    ):
        raise ValueError("whole-corpus holdout no longer matches the frozen snapshot population")

    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == annotation_set.id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    unit_pairs = [(unit.object_id, unit.revision_id) for unit in units]
    snapshot_pairs = [
        (membership.message_id, membership.revision_id) for membership, _message in snapshot_rows
    ]
    if len(set(unit_pairs)) != len(unit_pairs) or set(unit_pairs) != set(snapshot_pairs):
        raise ValueError(
            "whole-corpus holdout evaluation requires reference judgments for every snapshot unit"
        )
    return {
        "status": "bound",
        "manifest_id": manifest.id,
        "selector_version": manifest.selector_version,
        "content_hash": manifest.content_hash,
        "population_hash": manifest.population_hash,
        "population_count": manifest.population_count,
        "independence_status": metadata.get("independence_status"),
        "independent_external_evidence": (
            metadata.get("independence_status") == "INDEPENDENT_EXTERNAL"
        ),
        "coverage": metadata.get("coverage"),
        "cross_corpus_readiness": metadata.get("cross_corpus_readiness"),
        "annotation_set_splits": sorted({unit.split for unit in units}),
        "claim_scope": "whole_corpus_holdout",
    }


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _normalize_chronological_slices(slices: list[dict[str, Any]]) -> list[dict[str, str]]:
    if not slices:
        raise ValueError("chronological slice boundaries must be predeclared explicitly")
    normalized: list[dict[str, str]] = []
    keys: set[str] = set()
    for slice_spec in slices:
        key = str(slice_spec.get("key", "")).strip()
        if not key or key in keys:
            raise ValueError("chronological slice keys must be unique and non-empty")
        keys.add(key)
        start = slice_spec.get("start_at")
        end = slice_spec.get("end_at")
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            raise ValueError("chronological slice boundaries must be datetimes")
        start = _aware_utc(start)
        end = _aware_utc(end)
        if end <= start:
            raise ValueError("chronological slice end must be after its start")
        normalized.append(
            {
                "key": key,
                "start_at": start.isoformat(),
                "end_at": end.isoformat(),
                "boundary_semantics": "start_inclusive_end_exclusive",
            }
        )
    normalized.sort(key=lambda item: (item["start_at"], item["end_at"], item["key"]))
    for previous, current in zip(normalized, normalized[1:], strict=False):
        if current["start_at"] < previous["end_at"]:
            raise ValueError("chronological slices must not overlap")
    return normalized


def _validate_minimum_support(
    rules: dict[str, Any], required_tasks: set[str]
) -> dict[str, Any]:
    if not isinstance(rules, dict) or not rules:
        raise ValueError("minimum-support rules must be chosen before evaluation")
    allowed = {"sample_units", "endpoint_instances", "class_instances"}
    if set(rules) - allowed:
        raise ValueError("unsupported minimum-support rule")
    normalized: dict[str, Any] = {}
    if "sample_units" in rules:
        value = rules["sample_units"]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError("sample_units minimum support must be a positive integer")
        normalized["sample_units"] = value
    if "endpoint_instances" in rules:
        endpoints = rules["endpoint_instances"]
        if not isinstance(endpoints, dict) or not endpoints:
            raise ValueError("endpoint_instances must contain explicit task thresholds")
        unknown = set(endpoints) - required_tasks
        if unknown:
            raise ValueError(f"minimum support references unknown tasks: {sorted(unknown)}")
        normalized["endpoint_instances"] = {}
        for task, value in endpoints.items():
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError("endpoint minimum support must be positive integers")
            normalized["endpoint_instances"][str(task)] = value
    if "class_instances" in rules:
        classes = rules["class_instances"]
        if not isinstance(classes, dict) or not classes:
            raise ValueError("class_instances must contain explicit task/class thresholds")
        unknown = set(classes) - required_tasks
        if unknown:
            raise ValueError(f"minimum support references unknown tasks: {sorted(unknown)}")
        normalized["class_instances"] = {}
        for task, task_classes in classes.items():
            if not isinstance(task_classes, dict) or not task_classes:
                raise ValueError("class support requires at least one named class")
            normalized["class_instances"][str(task)] = {}
            for label, value in task_classes.items():
                if not str(label).strip():
                    raise ValueError("class support labels cannot be blank")
                if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                    raise ValueError("class minimum support must be positive integers")
                normalized["class_instances"][str(task)][str(label)] = value
    return normalized


def _support_assessment(report: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    failures: list[dict[str, Any]] = []
    sample_units = int(report.get("sample_units", 0))
    if (minimum := rules.get("sample_units")) is not None and sample_units < minimum:
        failures.append(
            {
                "dimension": "sample_units",
                "observed": sample_units,
                "minimum": minimum,
            }
        )
    for task, minimum in rules.get("endpoint_instances", {}).items():
        observed = int(report["by_task"].get(task, {}).get("endpoint_support", 0))
        if observed < minimum:
            failures.append(
                {
                    "dimension": "endpoint_instances",
                    "task": task,
                    "observed": observed,
                    "minimum": minimum,
                }
            )
    for task, class_rules in rules.get("class_instances", {}).items():
        support = report["by_task"].get(task, {}).get("class_support", {})
        for label, minimum in class_rules.items():
            observed = int(support.get(label, 0))
            if observed < minimum:
                failures.append(
                    {
                        "dimension": "class_instances",
                        "task": task,
                        "class": label,
                        "observed": observed,
                        "minimum": minimum,
                    }
                )
    return {
        "sufficient": not failures,
        "failures": failures,
        "rules": rules,
        "unsupported_results_remain_visible": True,
    }


def _chronological_uncertainty_report(
    session: Session,
    annotation_set: AnnotationSet,
    run: AnalysisRun,
    units: list[AnnotationUnit],
    policies: list[SplitUnitPolicy],
    procedure: dict[str, Any] | None,
    *,
    scope_key: str,
) -> dict[str, Any]:
    if not isinstance(procedure, dict) or not procedure:
        return {
            "status": "unavailable",
            "method": None,
            "reason": "legacy_manifest_has_no_predeclared_interval_procedure",
        }
    normalized = _chronological_uncertainty_procedure(procedure)
    if not units:
        return {
            **normalized,
            "status": "unavailable",
            "independent_group_count": 0,
            "reason": "empty_evaluation_population",
            "metrics": {},
        }

    group_by_unit = _connected_group_by_unit(policies)
    selected_group_ids = sorted({group_by_unit[unit.id] for unit in units})
    if len(selected_group_ids) < 2:
        return {
            **normalized,
            "status": "unavailable",
            "independent_group_count": len(selected_group_ids),
            "reason": "fewer_than_2_frozen_independent_groups",
            "metrics": {},
        }

    contributions = _bootstrap_unit_contributions(session, annotation_set, run, units)
    group_stats: dict[str, dict[str, Counter[str]]] = {
        group_id: {
            task: Counter()
            for task in annotation_set.sampling_spec.get("required_tasks", TASK_EVALUATORS)
        }
        for group_id in selected_group_ids
    }
    for task, unit_contributions in contributions.items():
        for unit_id, contribution in unit_contributions.items():
            group_stats[group_by_unit[unit_id]][task].update(contribution)

    scope_offset = int.from_bytes(hashlib.sha256(scope_key.encode()).digest()[:8], "big")
    scope_seed = (normalized["seed"] + scope_offset) % (2**63 - 1)
    rng = random.Random(scope_seed)
    by_task_draws: dict[str, dict[str, list[float]]] = {
        task: {"accuracy": [], "error_rate": [], "f1": []}
        for task in annotation_set.sampling_spec.get("required_tasks", TASK_EVALUATORS)
    }
    macro_f1_draws: list[float] = []
    micro_f1_draws: list[float] = []
    repetitions = int(normalized["repetitions"])
    for _ in range(repetitions):
        sampled_groups = rng.choices(selected_group_ids, k=len(selected_group_ids))
        task_f1_values: list[float] = []
        total_tp = total_fp = total_fn = 0
        for task in by_task_draws:
            totals: Counter[str] = Counter()
            for group_id in sampled_groups:
                totals.update(group_stats[group_id][task])
            task_f1 = _f1_from_counts(totals["tp"], totals["fp"], totals["fn"])
            if task_f1 is not None:
                by_task_draws[task]["f1"].append(task_f1)
                task_f1_values.append(task_f1)
            if totals["evaluated_units"]:
                accuracy = totals["exact_units"] / totals["evaluated_units"]
                by_task_draws[task]["accuracy"].append(accuracy)
                by_task_draws[task]["error_rate"].append(1 - accuracy)
            total_tp += totals["tp"]
            total_fp += totals["fp"]
            total_fn += totals["fn"]
        if task_f1_values:
            macro_f1_draws.append(mean(task_f1_values))
        micro_f1 = _f1_from_counts(total_tp, total_fp, total_fn)
        if micro_f1 is not None:
            micro_f1_draws.append(micro_f1)

    confidence_level = float(normalized["confidence_level"])
    metric_intervals = {
        "task_macro_f1": _bootstrap_percentile_interval(
            macro_f1_draws,
            confidence_level,
            repetitions,
        ),
        "micro_f1": _bootstrap_percentile_interval(
            micro_f1_draws,
            confidence_level,
            repetitions,
        ),
        "by_task": {
            task: {
                metric: _bootstrap_percentile_interval(
                    draws,
                    confidence_level,
                    repetitions,
                )
                for metric, draws in task_draws.items()
            }
            for task, task_draws in by_task_draws.items()
        },
    }
    available_intervals = sum(
        interval["status"] == "available"
        for task_intervals in metric_intervals["by_task"].values()
        for interval in task_intervals.values()
    ) + sum(
        metric_intervals[metric]["status"] == "available"
        for metric in ("task_macro_f1", "micro_f1")
    )
    return {
        **normalized,
        "status": "available" if available_intervals else "unavailable",
        "reason": None if available_intervals else "no_defined_metric_bootstrap_distribution",
        "independent_group_count": len(selected_group_ids),
        "scope_seed": scope_seed,
        "metrics": metric_intervals,
        "calibration_interval_policy": (
            "point_calibration_metrics_are_reported_separately; this procedure resamples "
            "classification performance only"
        ),
    }


def _connected_group_by_unit(policies: list[SplitUnitPolicy]) -> dict[str, str]:
    canonical: dict[str, str] | None = None
    for policy in policies:
        current: dict[str, str] = {}
        for component in policy.connected_groups:
            component_id = str(component["component_id"])
            for unit_id in component["unit_ids"]:
                unit_id = str(unit_id)
                if unit_id in current:
                    raise ValueError("SplitUnitPolicy repeats a unit across connected groups")
                current[unit_id] = component_id
        if canonical is None:
            canonical = current
        elif current != canonical:
            raise ValueError(
                "chronological uncertainty requires one shared connected-group partition "
                "across task policies"
            )
    if not canonical:
        raise ValueError("chronological uncertainty requires frozen connected groups")
    return canonical


def _bootstrap_unit_contributions(
    session: Session,
    annotation_set: AnnotationSet,
    run: AnalysisRun,
    units: list[AnnotationUnit],
) -> dict[str, dict[str, Counter[str]]]:
    (
        required_tasks,
        gold_by_task_revision,
        status_by_task_revision,
        predicted_by_task_revision,
    ) = _task_evaluation_inputs(session, annotation_set, run, units)
    result: dict[str, dict[str, Counter[str]]] = {}
    for task in required_tasks:
        evaluator = TASK_EVALUATORS[task]
        by_unit: dict[str, Counter[str]] = {}
        for unit in units:
            status = status_by_task_revision.get((task, unit.revision_id))
            if status is None:
                raise ValueError("frozen judgment set is missing a FINAL task judgment")
            contribution: Counter[str] = Counter()
            if status == "ABSTAIN":
                by_unit[unit.id] = contribution
                continue
            gold = gold_by_task_revision[(task, unit.revision_id)]
            predicted = predicted_by_task_revision[(task, unit.revision_id)]
            matches = greedy_matches(evaluator, gold, predicted)
            contribution["evaluated_units"] = 1
            contribution["tp"] = len(matches)
            contribution["fn"] = len(gold) - len(matches)
            contribution["fp"] = len(predicted) - len(matches)
            contribution["exact_units"] = int(
                (status == "ABSENT" and not predicted)
                or (
                    status == "PRESENT"
                    and len(matches) == len(gold)
                    and len(matches) == len(predicted)
                )
            )
            by_unit[unit.id] = contribution
        result[task] = by_unit
    return result


def _f1_from_counts(tp: int, fp: int, fn: int) -> float | None:
    if not tp + fp + fn:
        return None
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def _bootstrap_percentile_interval(
    draws: list[float],
    confidence_level: float,
    requested_draws: int,
) -> dict[str, Any]:
    if len(draws) < 2:
        return {
            "status": "unavailable",
            "lower": None,
            "upper": None,
            "successful_draws": len(draws),
            "requested_draws": requested_draws,
            "reason": "fewer_than_2_defined_bootstrap_draws",
        }
    alpha = 1 - confidence_level
    lower = _percentile(draws, alpha / 2)
    upper = _percentile(draws, 1 - alpha / 2)
    return {
        "status": "available",
        "lower": lower,
        "upper": upper,
        "successful_draws": len(draws),
        "requested_draws": requested_draws,
        "degenerate": lower == upper,
        "reason": "bootstrap_distribution_degenerate" if lower == upper else None,
    }


def _percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower_index = int(position)
    upper_index = min(lower_index + 1, len(ordered) - 1)
    fraction = position - lower_index
    return ordered[lower_index] + (ordered[upper_index] - ordered[lower_index]) * fraction


def _evaluation_unit_rows(
    session: Session,
    units: list[AnnotationUnit],
) -> list[dict[str, Any]]:
    if not units:
        return []
    unit_by_id = {unit.id: unit for unit in units}
    rows = session.execute(
        select(AnnotationUnit.id, Message, MessageRevision)
        .join(Message, Message.id == AnnotationUnit.object_id)
        .join(MessageRevision, MessageRevision.id == AnnotationUnit.revision_id)
        .where(AnnotationUnit.id.in_(unit_by_id))
    )
    return [
        {
            "unit_id": unit_id,
            "participant_id": message.sender_id or "UNRESOLVED",
            "resolved_timestamp": _aware_utc(message.resolved_timestamp),
            "text": revision.text,
        }
        for unit_id, message, revision in rows
    ]


def _composition_profile(
    rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, set[str]]]:
    participant_counts: Counter[str] = Counter()
    terms: Counter[str] = Counter()
    for row in rows:
        participant_counts[str(row["participant_id"])] += 1
        terms.update(
            token.casefold()
            for token in re.findall(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", str(row["text"]), re.UNICODE)
        )
    public = {
        "sample_units": len(rows),
        "participant_count": len(participant_counts),
        "participant_message_counts": dict(sorted(participant_counts.items())),
        "terminology": {
            "token_count": sum(terms.values()),
            "unique_terms": len(terms),
            "top_terms": [
                {"term": term, "count": count}
                for term, count in sorted(terms.items(), key=lambda item: (-item[1], item[0]))[:20]
            ],
        },
    }
    return public, {
        "participants": set(participant_counts),
        "terms": set(terms),
    }


def _composition_change(
    baseline: dict[str, set[str]] | None,
    current: dict[str, set[str]],
) -> dict[str, Any]:
    if baseline is None:
        return {
            "status": "not_applicable_no_previous_slice",
            "participant_jaccard": None,
            "terminology_jaccard": None,
        }
    return {
        "status": "descriptive_only",
        "participant_jaccard": _jaccard(baseline["participants"], current["participants"]),
        "terminology_jaccard": _jaccard(baseline["terms"], current["terms"]),
        "causal_attribution": False,
    }


def _jaccard(left: set[str], right: set[str]) -> float | None:
    union = left | right
    if not union:
        return None
    return len(left & right) / len(union)


def _reference_drift_context(session: Session, annotation_set_id: str) -> dict[str, Any]:
    protocols = list(
        session.scalars(
            select(ReferenceDriftProtocol)
            .where(ReferenceDriftProtocol.source_annotation_set_id == annotation_set_id)
            .order_by(ReferenceDriftProtocol.frozen_at, ReferenceDriftProtocol.id)
        )
    )
    protocol_reports: list[dict[str, Any]] = []
    for protocol in protocols:
        checks = list(
            session.scalars(
                select(ReferenceDriftCheck).where(
                    ReferenceDriftCheck.protocol_id == protocol.id
                )
            )
        )
        protocol_reports.append(
            {
                "protocol_id": protocol.id,
                "manifest_hash": protocol.manifest_hash,
                "original_codebook": (
                    f"{protocol.original_codebook_key}@{protocol.original_codebook_version}"
                ),
                "repeated_codebook": (
                    f"{protocol.repeated_codebook_key}@{protocol.repeated_codebook_version}"
                ),
                "eligible_checks": sum(
                    check.eligibility_status == "ELIGIBLE" for check in checks
                ),
                "ineligible_checks": sum(
                    check.eligibility_status == "INELIGIBLE" for check in checks
                ),
                "incomplete_checks": sum(
                    check.eligibility_status == "INCOMPLETE" for check in checks
                ),
                "same_codebook_checks": sum(
                    check.eligibility_status == "ELIGIBLE"
                    and check.original_codebook_version == check.repeated_codebook_version
                    for check in checks
                ),
                "codebook_revision_checks": sum(
                    check.eligibility_status == "ELIGIBLE"
                    and check.original_codebook_version != check.repeated_codebook_version
                    for check in checks
                ),
            }
        )
    return {
        "status": "available" if protocol_reports else "unavailable",
        "protocols": protocol_reports,
        "pooled_with_model_performance_change": False,
        "causal_attribution": False,
        "reason": None if protocol_reports else "no_reference_drift_protocol_has_been_run",
    }


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_frozen_datetime(value: str) -> datetime:
    return _aware_utc(datetime.fromisoformat(value))


def expected_calibration_error(values: list[tuple[float, int]]) -> float | None:
    if not values:
        return None
    error = 0.0
    for lower in range(10):
        minimum = lower / 10
        maximum = (lower + 1) / 10
        bucket = [
            (probability, outcome)
            for probability, outcome in values
            if (
                minimum <= probability <= maximum
                if lower == 9
                else minimum <= probability < maximum
            )
        ]
        if bucket:
            confidence = mean(probability for probability, _outcome in bucket)
            accuracy = mean(outcome for _probability, outcome in bucket)
            error += len(bucket) / len(values) * abs(confidence - accuracy)
    return error
