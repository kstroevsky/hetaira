from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.api import router
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.evaluation import (
    create_chronological_evaluation_manifest,
    evaluate_chronological_manifest,
)
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    AnnotationSet,
    AnnotationUnit,
    Corpus,
    GoldTaskJudgment,
    Message,
    ReferenceDriftAssignment,
    ReferenceDriftCheck,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.reference_validity import ReferenceValidityService
from prometheus_observatory.schemas import (
    ChronologicalEvaluationManifestCreate,
    ReferenceDriftProtocolCreate,
    SplitUnitPolicyFreezeCreate,
)

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"
CHRONOLOGICAL_UNCERTAINTY = {
    "method": "connected_group_bootstrap_percentile",
    "repetitions": 40,
    "confidence_level": 0.95,
    "seed": 1701,
}


def _reference_set(
    session: Session,
    tmp_path: Path,
    *,
    name: str,
    target_size: int = 2,
    split_policy_required: bool = False,
    required_tasks: list[str] | None = None,
):
    register_codebooks(session)
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / name).put_stream(source)
    imported = ImportService(session).import_object(
        corpus,
        stored,
        FIXTURE.name,
        "application/json",
        "telegram",
    )
    created = AnnotationWorkbenchService(session).create_set(
        corpus_id=corpus.id,
        snapshot_id=imported.snapshot_id,
        name=name,
        target_size=target_size,
        codebook_key="foundational-conversation-ru",
        codebook_version="0.1.0",
        seed=name,
        required_tasks=required_tasks,
        judgment_protocol="blind_ab_final_v1",
        split_policy_required=split_policy_required,
        _legacy_frozen_split_contract=not split_policy_required,
    )
    return created


def _complete_and_freeze(
    service: AnnotationWorkbenchService,
    annotation_set_id: str,
    *,
    independent_annotator: str = "annotator-a",
) -> None:
    annotation_set = service._set(annotation_set_id)
    for unit in service.list_units(annotation_set.id):
        for task in annotation_set.sampling_spec["required_tasks"]:
            service.submit_task_judgment(
                unit["id"],
                task,
                "A",
                status="ABSENT",
                annotator=independent_annotator,
                annotations=[],
            )
            service.submit_task_judgment(
                unit["id"],
                task,
                "FINAL",
                status="ABSENT",
                annotator="adjudicator-c",
                annotations=[],
            )
    service.freeze(annotation_set.id)


def _policy_specs(service: AnnotationWorkbenchService, annotation_set_id: str):
    annotation_set = service._set(annotation_set_id)
    units = service.list_units(annotation_set.id)
    conversation_by_unit = {
        unit["id"]: service.session.get(Message, unit["object_id"]).conversation_id
        for unit in units
    }
    specs = []
    for task in annotation_set.sampling_spec["required_tasks"]:
        if task == "stance":
            grouping_keys = ["conversation_id", "target_proposition_id"]
            unit_groups = {
                unit["id"]: {
                    "conversation_id": [conversation_by_unit[unit["id"]]],
                    "target_proposition_id": ["target-proposition-1"],
                }
                for unit in units
            }
            independence_unit = "target_proposition_plus_conversation"
            generalization_target = "held_out_stance_target_context"
        else:
            grouping_keys = ["semantic_family"]
            unit_groups = {
                unit["id"]: {"semantic_family": ["family-1"]} for unit in units
            }
            independence_unit = "connected_semantic_family"
            generalization_target = "held_out_semantic_family"
        specs.append(
            {
                "task": task,
                "generalization_target": generalization_target,
                "independence_unit": independence_unit,
                "grouping_keys": grouping_keys,
                "unit_groups": unit_groups,
                "source_versions": {"fixture": "v1"},
                "identity_versions": {"semantic_identity": "fixture-v1"},
                "claim_scope": "diagnostic_task_specific_reference",
            }
        )
    return specs


def test_new_reference_requires_policy_and_connected_groups_cannot_leak(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="typed-split-reference",
        split_policy_required=True,
    )
    service = AnnotationWorkbenchService(db_session)
    units = service.list_units(created.id)
    assert {unit["split"] for unit in units} == {"pending"}

    with pytest.raises(ValueError, match="SplitUnitPolicy"):
        service.submit_task_judgment(
            units[0]["id"],
            "dialogue_act",
            "A",
            status="ABSENT",
            annotator="annotator-a",
            annotations=[],
        )

    missing_stance_target = _policy_specs(service, created.id)
    stance_spec = next(spec for spec in missing_stance_target if spec["task"] == "stance")
    stance_spec["grouping_keys"] = ["conversation_id"]
    stance_spec["unit_groups"] = {
        unit["id"]: {
            "conversation_id": [
                db_session.get(Message, unit["object_id"]).conversation_id
            ]
        }
        for unit in units
    }
    with pytest.raises(ValueError, match="stance split policy must group target"):
        service.freeze_split_unit_policies(created.id, missing_stance_target)

    wrong_source_identity = _policy_specs(service, created.id)
    stance_spec = next(spec for spec in wrong_source_identity if spec["task"] == "stance")
    for groups in stance_spec["unit_groups"].values():
        groups["conversation_id"] = ["wrong-conversation"]
    with pytest.raises(ValueError, match="does not match the frozen source identity"):
        service.freeze_split_unit_policies(created.id, wrong_source_identity)

    missing_identity_version = _policy_specs(service, created.id)
    stance_spec = next(spec for spec in missing_identity_version if spec["task"] == "stance")
    stance_spec["identity_versions"] = {}
    with pytest.raises(ValueError, match="identity-derived grouping requires frozen identity"):
        service.freeze_split_unit_policies(created.id, missing_identity_version)

    leaking_specs = _policy_specs(service, created.id)
    assignments = {
        units[0]["id"]: "train",
        units[1]["id"]: "test",
    }
    for spec in leaking_specs:
        spec["unit_split_assignments"] = assignments
    with pytest.raises(ValueError, match="cross-split connected-group leakage"):
        service.freeze_split_unit_policies(created.id, leaking_specs)

    policies = service.freeze_split_unit_policies(
        created.id,
        _policy_specs(service, created.id),
    )
    assert len(policies) == len(created.sampling_spec["required_tasks"])
    assert all(
        policy.limitation
        == "insufficient_independent_groups_for_requested_split; generalization_claim_withheld"
        for policy in policies
    )
    assigned_units = service.list_units(created.id)
    assert len({unit["split"] for unit in assigned_units}) == 1
    assert service._set(created.id).sampling_spec["split_strategy"] == "typed-connected-groups-v1"


def test_foundation_split_policy_adapter_preserves_frozen_membership(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(db_session, tmp_path, name="foundation-preserved")
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    before = {unit["id"]: unit["split"] for unit in service.list_units(created.id)}
    manifest_hash = service._set(created.id).manifest_hash

    policies = service.snapshot_inherited_split_unit_policies(created.id)

    after = {unit["id"]: unit["split"] for unit in service.list_units(created.id)}
    assert after == before
    assert service._set(created.id).manifest_hash == manifest_hash
    assert {policy.claim_scope for policy in policies} == {"inherited_reference_split_only"}
    assert all("not retroactively" in (policy.limitation or "") for policy in policies)


def test_reference_drift_repeat_is_hidden_immutable_and_not_extra_gold(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="drift-source",
        target_size=1,
    )
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    source_manifest_hash = service._set(created.id).manifest_hash
    source_judgment_count = db_session.scalar(
        select(func.count())
        .select_from(GoldTaskJudgment)
        .where(GoldTaskJudgment.annotation_set_id == created.id)
    )
    originals = list(
        db_session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == created.id,
                GoldTaskJudgment.slot == "A",
            )
        )
    )
    latest_original = max(
        judgment.submitted_at for judgment in originals if judgment.submitted_at is not None
    )
    first_repeat_after = service._utc(latest_original) + timedelta(hours=2)
    protocol = service.create_reference_drift_protocol(
        created.id,
        original_slot="A",
        sample_size=1,
        seed="sentinel-v1",
        washout_period_seconds=3600,
        cadence_seconds=86400,
        first_repeat_after=first_repeat_after,
    )
    entry = protocol.sentinel_manifest[0]
    assert entry["source_split"] != "test"
    first_pair = entry["judgment_pairs"][0]
    repeat_set = db_session.get(AnnotationSet, protocol.repeat_annotation_set_id)
    assert repeat_set is not None
    repeat_run = db_session.get(AnalysisRun, repeat_set.analysis_run_id)
    assert repeat_run is not None
    preflight = repeat_run.configuration["resource_preflight"]
    assert preflight["estimated_input"]["units"] == 1
    assert preflight["estimated_input"]["unit"] == "annotation_unit_annotator_groups"

    assert service.next_blind_reference_item(
        created.id,
        annotator="annotator-a",
        at=first_repeat_after - timedelta(seconds=1),
    ) is None
    with pytest.raises(ValueError, match="remain hidden"):
        service.reference_drift_pair(protocol.id, first_pair["repeat_judgment_id"])

    queue_item = service.next_blind_reference_item(
        created.id,
        annotator="annotator-a",
        at=first_repeat_after,
    )
    assert queue_item is not None
    assert queue_item["blind"] is True
    assert queue_item["anchor_revision_id"] == entry["source_revision_id"]
    assert "annotation_set_id" not in queue_item
    assert "split" not in queue_item
    assert "sentinel" not in queue_item
    assert "original_judgment" not in queue_item

    service = AnnotationWorkbenchService(
        db_session,
        now=lambda: first_repeat_after + timedelta(seconds=1),
    )
    for pair in entry["judgment_pairs"]:
        repeated = db_session.get(GoldTaskJudgment, pair["repeat_judgment_id"])
        assert repeated is not None
        service.submit_task_judgment(
            repeated.unit_id,
            repeated.task,
            repeated.slot,
            status="ABSENT",
            annotator="annotator-a",
            annotations=[],
        )
    pair = service.reference_drift_pair(protocol.id, first_pair["repeat_judgment_id"])
    assert pair["eligibility_status"] == "ELIGIBLE"
    assert pair["cycle_index"] == 0
    assert pair["scheduled_repeat_after"] == first_repeat_after
    assert pair["scheduled_repeat_before"] == first_repeat_after + timedelta(days=1)
    assert pair["exact_match"] is True
    check = service.finalize_reference_drift_check(
        protocol.id,
        first_pair["repeat_judgment_id"],
        disagreement_reason=None,
    )
    assert check.cycle_index == 0
    assert service._utc(check.scheduled_repeat_after) == first_repeat_after
    assert service._utc(check.scheduled_repeat_before) == first_repeat_after + timedelta(days=1)
    assert check.eligibility_reasons == []
    submitted_repeat = db_session.get(
        GoldTaskJudgment, first_pair["repeat_judgment_id"]
    )
    assert submitted_repeat is not None
    with pytest.raises(ValueError, match="submitted judgments are immutable"):
        service.submit_task_judgment(
            submitted_repeat.unit_id,
            submitted_repeat.task,
            submitted_repeat.slot,
            status="ABSTAIN",
            annotator="annotator-a",
            annotations=[],
        )
    summary = service.reference_drift_summary(protocol.id)
    assert summary["eligible_repeated_units"] == 1
    assert summary["within_annotator_within_codebook"]["eligible_repeated_units"] == 1
    assert summary["within_annotator_within_codebook"]["eligible_repeated_judgments"] == 1
    assert summary["counts_as_second_independent_human"] is False
    assert summary["counts_as_extra_gold"] is False
    assert summary["counts_as_scientific_validation"] is False
    assert summary["held_out_test_population_used"] is False
    assert service._set(created.id).manifest_hash == source_manifest_hash
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(GoldTaskJudgment)
            .where(GoldTaskJudgment.annotation_set_id == created.id)
        )
        == source_judgment_count
    )

    check.eligibility_status = "INELIGIBLE"
    with pytest.raises(ValueError, match="ReferenceDriftCheck is immutable"):
        db_session.flush()
    db_session.rollback()


def test_missed_reference_drift_cycle_is_retained_as_incomplete(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="drift-missed",
        target_size=1,
    )
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    latest_original = max(
        judgment.submitted_at
        for judgment in db_session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == created.id,
                GoldTaskJudgment.slot == "A",
            )
        )
        if judgment.submitted_at is not None
    )
    first_repeat_after = service._utc(latest_original) + timedelta(hours=2)
    protocol = service.create_reference_drift_protocol(
        created.id,
        original_slot="A",
        sample_size=1,
        seed="missed-v1",
        washout_period_seconds=3600,
        cadence_seconds=7200,
        first_repeat_after=first_repeat_after,
    )

    checks = service.record_missed_reference_drift_checks(
        protocol.id,
        at=first_repeat_after + timedelta(seconds=7201),
    )
    assert len(checks) == len(created.sampling_spec["required_tasks"])
    assert {check.eligibility_status for check in checks} == {"INCOMPLETE"}
    assert {check.cycle_index for check in checks} == {0}
    assert all(check.repeated_judgment_id is not None for check in checks)
    assert {tuple(check.eligibility_reasons or []) for check in checks} == {
        ("scheduled_repetition_missed",)
    }
    assert service.record_missed_reference_drift_checks(
        protocol.id,
        at=first_repeat_after + timedelta(seconds=7202),
    ) == []
    summary = service.reference_drift_summary(protocol.id)
    assert summary["incomplete_checks"] == len(checks)
    assert summary["eligible_checks"] == 0
    assert summary["completed_checks"] == 0
    assert summary["cycle_coverage"][0]["incomplete_checks"] == len(checks)


def test_reference_drift_recurs_by_cycle_without_serving_stale_work(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="drift-recurring",
        target_size=1,
    )
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    latest_original = max(
        judgment.submitted_at
        for judgment in db_session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == created.id,
                GoldTaskJudgment.slot == "A",
            )
        )
        if judgment.submitted_at is not None
    )
    cadence = timedelta(hours=2)
    first_repeat_after = service._utc(latest_original) + timedelta(hours=2)
    protocol = service.create_reference_drift_protocol(
        created.id,
        original_slot="A",
        sample_size=1,
        seed="recurring-v1",
        washout_period_seconds=3600,
        cadence_seconds=int(cadence.total_seconds()),
        first_repeat_after=first_repeat_after,
    )
    task_count = len(created.sampling_spec["required_tasks"])
    cycle_zero = service._reference_drift_assignments(protocol.id, 0)
    assert len(cycle_zero) == task_count

    cycle_one_time = first_repeat_after + cadence + timedelta(seconds=1)
    advanced = service.advance_reference_drift_protocol(protocol.id, at=cycle_one_time)
    assert advanced["cycle_index"] == 1
    assert advanced["missed_checks_created"] == task_count
    assert advanced["assignments_created"] == task_count
    cycle_one = service._reference_drift_assignments(protocol.id, 1)
    assert len(cycle_one) == task_count

    repeated_advance = service.advance_reference_drift_protocol(protocol.id, at=cycle_one_time)
    assert repeated_advance["missed_checks_created"] == 0
    assert repeated_advance["assignments_created"] == 0
    assert repeated_advance["assignments_available"] == task_count
    assert len(service._reference_drift_assignments(protocol.id, 1)) == task_count

    first_cycle_one = cycle_one[0]
    original = db_session.get(GoldTaskJudgment, first_cycle_one.original_judgment_id)
    repeat_unit = db_session.get(AnnotationUnit, first_cycle_one.repeat_unit_id)
    source_unit = db_session.get(AnnotationUnit, original.unit_id if original else "")
    repeat_set = db_session.get(AnnotationSet, first_cycle_one.repeat_annotation_set_id)
    source_set = db_session.get(AnnotationSet, created.id)
    assert original is not None
    assert repeat_unit is not None
    assert source_unit is not None
    assert repeat_set is not None
    assert source_set is not None
    assert (
        repeat_unit.object_type,
        repeat_unit.object_id,
        repeat_unit.revision_id,
        repeat_unit.group_id,
    ) == (
        source_unit.object_type,
        source_unit.object_id,
        source_unit.revision_id,
        source_unit.group_id,
    )
    assert repeat_set.sampling_spec["context_policy"] == source_set.sampling_spec["context_policy"]

    queue_item = service.next_blind_reference_item(
        created.id,
        annotator="annotator-a",
        at=cycle_one_time,
        unit_ids=[source_unit.id],
    )
    assert queue_item is not None
    assert queue_item["unit_id"] in {assignment.repeat_unit_id for assignment in cycle_one}
    assert queue_item["unit_id"] not in {assignment.repeat_unit_id for assignment in cycle_zero}
    assert queue_item["anchor_revision_id"] == source_unit.revision_id

    submission_time = first_repeat_after + cadence + timedelta(seconds=2)
    service = AnnotationWorkbenchService(db_session, now=lambda: submission_time)
    for assignment in cycle_one:
        repeated = db_session.get(GoldTaskJudgment, assignment.repeated_judgment_id)
        assert repeated is not None
        service.submit_task_judgment(
            repeated.unit_id,
            repeated.task,
            repeated.slot,
            status="ABSENT",
            annotator="annotator-a",
            annotations=[],
        )
    pair = service.reference_drift_pair(protocol.id, first_cycle_one.repeated_judgment_id)
    assert pair["cycle_index"] == 1
    assert pair["scheduled_repeat_after"] == first_repeat_after + cadence
    assert pair["scheduled_repeat_before"] == first_repeat_after + cadence * 2
    assert pair["eligibility_status"] == "ELIGIBLE"
    check = service.finalize_reference_drift_check(
        protocol.id,
        first_cycle_one.repeated_judgment_id,
        disagreement_reason=None,
    )
    assert check.cycle_index == 1
    summary = service.reference_drift_summary(protocol.id)
    cycle_one_summary = next(
        row for row in summary["cycle_coverage"] if row["cycle_index"] == 1
    )
    assert cycle_one_summary["eligible_checks"] == 1
    assert cycle_one_summary["scheduled_assignments"] == task_count


def test_reference_drift_legacy_cycle_zero_remains_readable_before_backfill(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="drift-legacy-cycle-zero",
        target_size=1,
    )
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    originals = list(
        db_session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == created.id,
                GoldTaskJudgment.slot == "A",
            )
        )
    )
    latest_original = max(
        judgment.submitted_at for judgment in originals if judgment.submitted_at is not None
    )
    first_repeat_after = service._utc(latest_original) + timedelta(hours=2)
    protocol = service.create_reference_drift_protocol(
        created.id,
        original_slot="A",
        sample_size=1,
        seed="legacy-cycle-zero-v1",
        washout_period_seconds=3600,
        cadence_seconds=7200,
        first_repeat_after=first_repeat_after,
    )
    entry = protocol.sentinel_manifest[0]
    first_pair = entry["judgment_pairs"][0]
    db_session.execute(
        delete(ReferenceDriftAssignment).where(
            ReferenceDriftAssignment.protocol_id == protocol.id
        )
    )
    db_session.commit()
    assert service._reference_drift_assignments(protocol.id, 0) == []

    queue_item = service.next_blind_reference_item(
        created.id,
        annotator="annotator-a",
        at=first_repeat_after,
    )
    assert queue_item is not None
    assert queue_item["unit_id"] == entry["repeat_unit_id"]

    submission_time = first_repeat_after + timedelta(seconds=1)
    service = AnnotationWorkbenchService(db_session, now=lambda: submission_time)
    repeated = db_session.get(GoldTaskJudgment, first_pair["repeat_judgment_id"])
    assert repeated is not None
    service.submit_task_judgment(
        repeated.unit_id,
        repeated.task,
        repeated.slot,
        status="ABSENT",
        annotator="annotator-a",
        annotations=[],
    )
    pair = service.reference_drift_pair(protocol.id, repeated.id)
    assert pair["cycle_index"] == 0
    assert pair["scheduled_repeat_after"] == first_repeat_after
    assert pair["eligibility_status"] == "ELIGIBLE"

    advanced = service.advance_reference_drift_protocol(
        protocol.id,
        at=submission_time,
    )
    assert advanced["cycle_index"] == 0
    assert advanced["assignments_available"] == len(
        created.sampling_spec["required_tasks"]
    )
    assert len(service._reference_drift_assignments(protocol.id, 0)) == len(
        created.sampling_spec["required_tasks"]
    )


def test_reference_drift_summary_separates_codebook_and_reviewer_changes(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="drift-summary-separation",
        target_size=1,
    )
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    original = db_session.scalar(
        select(GoldTaskJudgment).where(
            GoldTaskJudgment.annotation_set_id == created.id,
            GoldTaskJudgment.slot == "A",
        )
    )
    assert original is not None
    assert original.submitted_at is not None
    now = service._utc(original.submitted_at) + timedelta(minutes=30)
    protocol = service.create_reference_drift_protocol(
        created.id,
        original_slot="A",
        sample_size=1,
        seed="summary-separation-v1",
        washout_period_seconds=1,
        cadence_seconds=3600,
        first_repeat_after=service._utc(original.submitted_at) + timedelta(seconds=2),
    )
    assignment = service._reference_drift_assignments(protocol.id, 0)[0]
    repeated = db_session.get(GoldTaskJudgment, assignment.repeated_judgment_id)
    assert repeated is not None
    base = {
        "protocol_id": protocol.id,
        "original_judgment_id": assignment.original_judgment_id,
        "repeated_judgment_id": repeated.id,
        "cycle_index": 0,
        "scheduled_repeat_after": assignment.scheduled_repeat_after,
        "scheduled_repeat_before": assignment.scheduled_repeat_before,
        "washout_period_seconds": protocol.washout_period_seconds,
        "original_codebook_version": "foundational-conversation-ru@0.1.0",
        "exact_match": True,
        "endpoint_match": None,
        "eligibility_reasons": [],
        "disagreement_reason": None,
        "repeated_submitted_at": now,
    }
    db_session.add_all(
        [
            ReferenceDriftCheck(
                id="summary-codebook-revision",
                repeated_codebook_version="foundational-conversation-ru@0.2.0",
                original_annotator_identity="annotator-a",
                repeated_annotator_identity="annotator-a",
                eligibility_status="ELIGIBLE",
                content_hash="a" * 64,
                **base,
            ),
            ReferenceDriftCheck(
                id="summary-reviewer-change",
                repeated_codebook_version="foundational-conversation-ru@0.1.0",
                original_annotator_identity="annotator-a",
                repeated_annotator_identity="annotator-b",
                eligibility_status="INELIGIBLE",
                eligibility_reasons=["annotator_identity_changed"],
                content_hash="b" * 64,
                **{key: value for key, value in base.items() if key != "eligibility_reasons"},
            ),
        ]
    )
    db_session.commit()

    summary = service.reference_drift_summary(protocol.id)
    assert summary["within_annotator_within_codebook"]["eligible_repeated_units"] == 0
    assert (
        summary["within_annotator_before_after_codebook_revision"]["eligible_repeated_units"]
        == 1
    )
    assert summary["reviewer_changed"] == {
        "count": 1,
        "pooled_with_intra_rater_stability": False,
    }


def test_chronological_evaluation_freezes_design_and_keeps_unsupported_slices(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(db_session, tmp_path, name="chronological-reference")
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    policies = service.snapshot_inherited_split_unit_policies(created.id)
    units = list(
        db_session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == created.id)
            .order_by(AnnotationUnit.ordinal)
        )
    )
    evaluation_units = [unit for unit in units if unit.split == "test"]
    assert evaluation_units
    message = db_session.get(Message, evaluation_units[0].object_id)
    assert message is not None
    center = service._utc(message.resolved_timestamp)
    run = AnalysisRun(
        snapshot_id=created.snapshot_id,
        run_type="fixed-primitive-fixture",
        status="completed",
        progress=1,
        configuration={
            "producer": "fixture-v1",
            "operating_threshold_origin": "frozen_before_test",
        },
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.commit()
    slices = [
        {
            "key": "occupied",
            "start_at": center - timedelta(minutes=1),
            "end_at": center + timedelta(minutes=1),
        },
        {
            "key": "unsupported-empty",
            "start_at": center + timedelta(days=1),
            "end_at": center + timedelta(days=2),
        },
    ]
    manifest = create_chronological_evaluation_manifest(
        db_session,
        created.id,
        run.id,
        split_policy_ids=[policy.id for policy in policies],
        slices=slices,
        minimum_support={"sample_units": 1},
        evaluation_splits=["test"],
        uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
        operating_policy={"abstention_threshold": None, "threshold_retuning": "forbidden"},
    )
    second_manifest = create_chronological_evaluation_manifest(
        db_session,
        created.id,
        run.id,
        split_policy_ids=[policy.id for policy in policies],
        slices=slices,
        minimum_support={"sample_units": 1},
        evaluation_splits=["test"],
        uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
        operating_policy={
            "abstention_threshold": None,
            "threshold_retuning": "forbidden",
            "fixture_variant": "producer-integrity-check",
        },
    )

    report = evaluate_chronological_manifest(db_session, manifest.id)

    assert report["aggregate_holdout"]["support"]["sufficient"] is True
    assert report["chronological_slices"][0]["evidence_status"] == "SUPPORTED"
    assert report["chronological_slices"][1]["evidence_status"] == "INSUFFICIENT_SUPPORT"
    assert report["chronological_slices"][1]["metrics"]["sample_units"] == 0
    assert report["reference_and_codebook_drift"]["pooled_with_model_performance_change"] is False
    assert report["interpretation"]["prospective_performance_proof"] is False
    assert report["interpretation"]["later_slices_may_retune_earlier_model_or_threshold"] is False
    assert report["interpretation"]["activates_scientific_promotion"] is False

    run.configuration = {"producer": "changed-after-freeze"}
    db_session.commit()
    with pytest.raises(ValueError, match="producer identity changed"):
        evaluate_chronological_manifest(db_session, second_manifest.id)


def test_chronological_evaluation_binds_whole_corpus_holdout_and_group_uncertainty(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(
        db_session,
        tmp_path,
        name="chronological-whole-corpus",
        split_policy_required=True,
        required_tasks=["dialogue_act"],
    )
    service = AnnotationWorkbenchService(db_session)
    units = service.list_units(created.id)
    policies = service.freeze_split_unit_policies(
        created.id,
        [
            {
                "task": "dialogue_act",
                "generalization_target": "whole_corpus_holdout",
                "independence_unit": "message_revision",
                "grouping_keys": ["message_id"],
                "unit_groups": {
                    unit["id"]: {"message_id": [unit["object_id"]]} for unit in units
                },
                "source_versions": {"fixture": "chronological-whole-corpus-v1"},
                "identity_versions": {},
                "claim_scope": "whole_corpus_holdout_diagnostic",
            }
        ],
    )
    _complete_and_freeze(service, created.id)
    holdout = ReferenceValidityService(
        db_session,
        ContentAddressedStore(tmp_path / "whole-corpus-holdout-objects"),
    ).create_domain_holdout(
        created.corpus_id,
        snapshot_id=created.snapshot_id,
        coverage={
            "domains": ["unknown"],
            "conversation_scales": ["unknown"],
            "platforms": ["telegram"],
            "code_switched_russian": "UNKNOWN",
        },
        independence_status="UNKNOWN",
    )
    run = AnalysisRun(
        snapshot_id=created.snapshot_id,
        run_type="whole-corpus-fixture",
        status="completed",
        progress=1,
        configuration={"producer": "fixed-fixture-v1"},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.commit()
    frozen_units = service.list_units(created.id)
    evaluation_splits = sorted({unit["split"] for unit in frozen_units})
    manifest = create_chronological_evaluation_manifest(
        db_session,
        created.id,
        run.id,
        split_policy_ids=[policy.id for policy in policies],
        slices=[
            {
                "key": "whole-corpus-window",
                "start_at": datetime(2025, 1, 1, tzinfo=UTC),
                "end_at": datetime(2025, 1, 2, tzinfo=UTC),
            }
        ],
        minimum_support={"sample_units": 1},
        evaluation_splits=evaluation_splits,
        uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
        whole_corpus_holdout_manifest_id=holdout.id,
        operating_policy={"threshold_retuning": "forbidden"},
    )

    report = evaluate_chronological_manifest(db_session, manifest.id)

    assert manifest.evaluation_version == "chronological-evaluation@0.2.0"
    assert report["whole_corpus_holdout"]["status"] == "bound"
    assert report["whole_corpus_holdout"]["manifest_id"] == holdout.id
    assert report["interpretation"]["whole_corpus_holdout_evidence"] is True
    assert report["interpretation"]["independent_external_holdout_evidence"] is False
    uncertainty = report["aggregate_holdout"]["uncertainty"]
    assert uncertainty["status"] == "available"
    assert uncertainty["independent_group_count"] == 2
    accuracy_interval = uncertainty["metrics"]["by_task"]["dialogue_act"]["accuracy"]
    assert accuracy_interval["status"] == "available"
    assert accuracy_interval["lower"] == 1
    assert accuracy_interval["upper"] == 1
    assert accuracy_interval["degenerate"] is True
    assert report["interpretation"]["prospective_performance_proof"] is False


def test_chronological_manifest_pins_prediction_content_and_forbids_retuning(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(db_session, tmp_path, name="chronological-output-identity")
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    policies = service.snapshot_inherited_split_unit_policies(created.id)
    run = AnalysisRun(
        snapshot_id=created.snapshot_id,
        run_type="fixed-output-fixture",
        status="completed",
        progress=1,
        configuration={"producer": "fixed-output-v1"},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.commit()
    slice_spec = [
        {
            "key": "declared",
            "start_at": datetime(2025, 1, 1, tzinfo=UTC),
            "end_at": datetime(2025, 1, 2, tzinfo=UTC),
        }
    ]
    with pytest.raises(ValueError, match="cannot allow later-slice threshold retuning"):
        create_chronological_evaluation_manifest(
            db_session,
            created.id,
            run.id,
            split_policy_ids=[policy.id for policy in policies],
            slices=slice_spec,
            minimum_support={"sample_units": 1},
            evaluation_splits=["test"],
            uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
            operating_policy={"threshold_retuning": "allowed"},
        )
    with pytest.raises(ValueError, match="uncertainty method"):
        create_chronological_evaluation_manifest(
            db_session,
            created.id,
            run.id,
            split_policy_ids=[policy.id for policy in policies],
            slices=slice_spec,
            minimum_support={"sample_units": 1},
            evaluation_splits=["test"],
            uncertainty_procedure={
                "method": "unit_bootstrap",
                "repetitions": 10,
                "confidence_level": 0.95,
                "seed": 17,
            },
            operating_policy={},
        )
    manifest = create_chronological_evaluation_manifest(
        db_session,
        created.id,
        run.id,
        split_policy_ids=[policy.id for policy in policies],
        slices=slice_spec,
        minimum_support={"sample_units": 1},
        evaluation_splits=["test"],
        uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
        operating_policy={},
    )
    unit = db_session.scalar(
        select(AnnotationUnit)
        .where(AnnotationUnit.annotation_set_id == created.id)
        .order_by(AnnotationUnit.ordinal)
    )
    assert unit is not None
    db_session.add(
        Annotation(
            snapshot_id=created.snapshot_id,
            run_id=run.id,
            object_type="message_revision",
            object_id=unit.revision_id,
            kind="dialogue_act",
            value={"label": "statement"},
            evidence=[{"revision_id": unit.revision_id}],
            status="provisional",
            raw_confidence=None,
            calibrated_confidence=None,
            alternatives=[],
            provenance={"fixture": "added-after-freeze"},
        )
    )
    db_session.commit()

    with pytest.raises(ValueError, match="producer identity changed"):
        evaluate_chronological_manifest(db_session, manifest.id)


def test_chronological_manifest_rejects_missing_policy_and_invented_defaults(
    db_session: Session, tmp_path: Path
) -> None:
    created = _reference_set(db_session, tmp_path, name="chronological-contract")
    service = AnnotationWorkbenchService(db_session)
    _complete_and_freeze(service, created.id)
    run = AnalysisRun(
        snapshot_id=created.snapshot_id,
        run_type="contract-fixture",
        status="completed",
        progress=1,
        configuration={},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.commit()

    with pytest.raises(ValueError, match="SplitUnitPolicy"):
        create_chronological_evaluation_manifest(
            db_session,
            created.id,
            run.id,
            split_policy_ids=[],
            slices=[
                {
                    "key": "declared",
                    "start_at": datetime(2020, 1, 1, tzinfo=UTC),
                    "end_at": datetime(2021, 1, 1, tzinfo=UTC),
                }
            ],
            minimum_support={"sample_units": 1},
            evaluation_splits=["test"],
            uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
            operating_policy={},
        )
    policies = service.snapshot_inherited_split_unit_policies(created.id)
    incomplete_run = AnalysisRun(
        snapshot_id=created.snapshot_id,
        run_type="incomplete-chronological-fixture",
        status="running",
        progress=0.5,
        configuration={},
        started_at=datetime.now(UTC),
    )
    db_session.add(incomplete_run)
    db_session.commit()
    with pytest.raises(ValueError, match="completed analysis run"):
        create_chronological_evaluation_manifest(
            db_session,
            created.id,
            incomplete_run.id,
            split_policy_ids=[policy.id for policy in policies],
            slices=[
                {
                    "key": "declared",
                    "start_at": datetime(2020, 1, 1, tzinfo=UTC),
                    "end_at": datetime(2021, 1, 1, tzinfo=UTC),
                }
            ],
            minimum_support={"sample_units": 1},
            evaluation_splits=["test"],
            uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
            operating_policy={},
        )
    with pytest.raises(ValueError, match="minimum-support rules"):
        create_chronological_evaluation_manifest(
            db_session,
            created.id,
            run.id,
            split_policy_ids=[policy.id for policy in policies],
            slices=[
                {
                    "key": "declared",
                    "start_at": datetime(2020, 1, 1, tzinfo=UTC),
                    "end_at": datetime(2021, 1, 1, tzinfo=UTC),
                }
            ],
            minimum_support={},
            evaluation_splits=["test"],
            uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
            operating_policy={},
        )

    unit = db_session.scalar(
        select(AnnotationUnit)
        .where(AnnotationUnit.annotation_set_id == created.id)
        .order_by(AnnotationUnit.ordinal)
    )
    assert unit is not None
    unit.split = "test" if unit.split != "test" else "train"
    db_session.commit()
    with pytest.raises(ValueError, match="no longer matches frozen SplitUnitPolicy"):
        create_chronological_evaluation_manifest(
            db_session,
            created.id,
            run.id,
            split_policy_ids=[policy.id for policy in policies],
            slices=[
                {
                    "key": "declared",
                    "start_at": datetime(2020, 1, 1, tzinfo=UTC),
                    "end_at": datetime(2021, 1, 1, tzinfo=UTC),
                }
            ],
            minimum_support={"sample_units": 1},
            evaluation_splits=["test"],
            uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
            operating_policy={},
        )


def test_reference_reliability_api_contract_exposes_typed_frozen_inputs() -> None:
    split_schema = SplitUnitPolicyFreezeCreate.model_json_schema()
    drift_schema = ReferenceDriftProtocolCreate.model_json_schema()
    chronological_schema = ChronologicalEvaluationManifestCreate.model_json_schema()
    assert set(split_schema["required"]) == {"policies"}
    assert {
        "original_slot",
        "sample_size",
        "seed",
        "washout_period_seconds",
        "cadence_seconds",
        "first_repeat_after",
    } <= set(drift_schema["required"])
    assert {
        "split_policy_ids",
        "slices",
        "minimum_support",
        "evaluation_splits",
        "uncertainty_procedure",
    } <= set(chronological_schema["required"])

    paths = {route.path for route in router.routes}
    assert "/api/annotation-sets/{annotation_set_id}/split-unit-policies" in paths
    assert "/api/annotation-sets/{annotation_set_id}/blind-queue/next" in paths
    assert "/api/reference-drift-protocols/{protocol_id}/advance" in paths
    assert "/api/reference-drift-protocols/{protocol_id}/summary" in paths
    assert (
        "/api/annotation-sets/{annotation_set_id}/evaluations/{analysis_run_id}/"
        "chronological-manifests"
    ) in paths
    assert "/api/chronological-evaluation-manifests/{manifest_id}/evaluate" in paths
    assert "/api/annotation-sets/{annotation_set_id}/acquisition-manifests" in paths
    assert "/api/annotation-sets/{annotation_set_id}/reference-drift-protocols" in paths
    assert "/api/annotation-sets/{annotation_set_id}/chronological-manifests" in paths


def test_reference_list_endpoints_enforce_annotation_set_isolation_and_blind_safety(
    db_session: Session,
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    from prometheus_observatory.config import get_settings
    from prometheus_observatory.database import get_session
    from prometheus_observatory.main import app
    from prometheus_observatory.reference_acquisition import ReferenceAcquisitionService

    get_settings().object_store = tmp_path / "ref-list-objects"
    service = AnnotationWorkbenchService(db_session)
    set_a = _reference_set(
        db_session,
        tmp_path,
        name="ref-list-a",
        target_size=2,
    )
    set_b = _reference_set(
        db_session,
        tmp_path,
        name="ref-list-b",
        target_size=2,
    )
    units_a = list(
        db_session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == set_a.id)
            .order_by(AnnotationUnit.ordinal)
        )
    )
    units_a[0].group_id = "grp-train"
    units_a[0].split = "train"
    units_a[-1].group_id = "grp-test"
    units_a[-1].split = "test"
    db_session.commit()
    _complete_and_freeze(service, set_a.id, independent_annotator="annotator-a")
    _complete_and_freeze(service, set_b.id, independent_annotator="annotator-b")

    policies_a = service.snapshot_inherited_split_unit_policies(set_a.id)
    service.snapshot_inherited_split_unit_policies(set_b.id)

    # Create acquisition frozen-test manifest on set_a
    acq = ReferenceAcquisitionService(
        db_session, ContentAddressedStore(get_settings().object_store)
    )
    frozen_test_a = acq.create_frozen_test_manifest(set_a.id)

    # Create drift protocol on set_a
    protocol_a = service.create_reference_drift_protocol(
        set_a.id,
        original_slot="A",
        sample_size=1,
        seed="list-endpoint-seed",
        washout_period_seconds=3600,
        cadence_seconds=7200,
        first_repeat_after=datetime.now(UTC) + timedelta(hours=2),
    )

    # Create & evaluate chronological manifest on set_a
    run_a = AnalysisRun(
        snapshot_id=set_a.snapshot_id,
        run_type="deterministic-foundation",
        status="completed",
        progress=1.0,
        configuration={"producer": "foundation-test@0.1.0"},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    db_session.add(run_a)
    db_session.commit()
    chrono_a = create_chronological_evaluation_manifest(
        db_session,
        set_a.id,
        run_a.id,
        split_policy_ids=[policy.id for policy in policies_a],
        slices=[
            {
                "key": "2024-all",
                "start_at": datetime(2020, 1, 1, tzinfo=UTC),
                "end_at": datetime(2030, 1, 1, tzinfo=UTC),
            }
        ],
        minimum_support={"sample_units": 1},
        evaluation_splits=["test"],
        uncertainty_procedure=CHRONOLOGICAL_UNCERTAINTY,
        operating_policy={"fixed_threshold": True},
    )
    evaluate_chronological_manifest(db_session, chrono_a.id)

    def _override_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_session
    try:
        client = TestClient(app)
        # 404 on unknown annotation set
        assert (
            client.get("/api/annotation-sets/missing-set/acquisition-manifests").status_code == 404
        )
        assert (
            client.get("/api/annotation-sets/missing-set/reference-drift-protocols").status_code
            == 404
        )
        assert (
            client.get("/api/annotation-sets/missing-set/chronological-manifests").status_code
            == 404
        )

        # Set A sees its own artifacts; Set B sees ZERO of Set A's artifacts
        acq_a = client.get(f"/api/annotation-sets/{set_a.id}/acquisition-manifests")
        assert acq_a.status_code == 200
        assert [item["id"] for item in acq_a.json()] == [frozen_test_a.id]
        assert client.get(f"/api/annotation-sets/{set_b.id}/acquisition-manifests").json() == []

        drift_a = client.get(f"/api/annotation-sets/{set_a.id}/reference-drift-protocols")
        assert drift_a.status_code == 200
        drift_items = drift_a.json()
        assert len(drift_items) == 1
        assert drift_items[0]["id"] == protocol_a.id
        assert "summary" in drift_items[0]
        assert (
            client.get(f"/api/annotation-sets/{set_b.id}/reference-drift-protocols").json() == []
        )

        chrono_resp_a = client.get(f"/api/annotation-sets/{set_a.id}/chronological-manifests")
        assert chrono_resp_a.status_code == 200
        chrono_items = chrono_resp_a.json()
        assert len(chrono_items) == 1
        assert chrono_items[0]["id"] == chrono_a.id
        assert chrono_items[0]["latest_result"] is not None
        assert "chronological_slices" in chrono_items[0]["latest_result"]["report"]
        assert client.get(f"/api/annotation-sets/{set_b.id}/chronological-manifests").json() == []

        # Snapshot-filtered /api/runs isolates set_a's snapshot and conceals blind repeat runs
        runs_a = client.get(f"/api/runs?snapshot_id={set_a.snapshot_id}")
        assert runs_a.status_code == 200
        runs_payload = runs_a.json()
        assert all(item["snapshot_id"] == set_a.snapshot_id for item in runs_payload)
        assert all(item["run_type"] != "reference-drift-repeat" for item in runs_payload)
        assert any(item["id"] == run_a.id for item in runs_payload)

        # Hidden repeat annotation set IDs return 404 across all three list endpoints
        repeat_set_id = protocol_a.repeat_annotation_set_id
        assert (
            client.get(f"/api/annotation-sets/{repeat_set_id}/acquisition-manifests").status_code
            == 404
        )
        assert (
            client.get(
                f"/api/annotation-sets/{repeat_set_id}/reference-drift-protocols"
            ).status_code
            == 404
        )
        assert (
            client.get(f"/api/annotation-sets/{repeat_set_id}/chronological-manifests").status_code
            == 404
        )

        # Nullable selector_metadata in PopulationManifest.source_lineage never causes HTTP 500
        from prometheus_observatory.models import PopulationManifest

        malformed_manifest = PopulationManifest(
            snapshot_id=set_a.snapshot_id,
            selector="reference_frozen_test",
            selector_version="reference-acquisition-v1",
            population_count=0,
            exclusion_count=0,
            population_hash="0" * 64,
            membership_object_hash="1" * 64,
            exclusion_object_hash="2" * 64,
            resolved_dependency_runs={},
            source_lineage={"selector_metadata": None},
            content_hash="3" * 64,
        )
        db_session.add(malformed_manifest)
        db_session.commit()
        resilient_acq = client.get(f"/api/annotation-sets/{set_a.id}/acquisition-manifests")
        assert resilient_acq.status_code == 200
        assert [item["id"] for item in resilient_acq.json()] == [frozen_test_a.id]
    finally:
        app.dependency_overrides.clear()
