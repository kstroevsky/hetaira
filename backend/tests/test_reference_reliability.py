from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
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
    AnnotationSet,
    AnnotationUnit,
    Corpus,
    GoldTaskJudgment,
    Message,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.schemas import (
    ChronologicalEvaluationManifestCreate,
    ReferenceDriftProtocolCreate,
    SplitUnitPolicyFreezeCreate,
)

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def _reference_set(
    session: Session,
    tmp_path: Path,
    *,
    name: str,
    target_size: int = 2,
    split_policy_required: bool = False,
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
        judgment_protocol="blind_ab_final_v1",
        split_policy_required=split_policy_required,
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
    unit_groups = {
        unit["id"]: {"semantic_family": ["family-1"]}
        for unit in units
    }
    return [
        {
            "task": task,
            "generalization_target": "held_out_semantic_family",
            "independence_unit": "connected_semantic_family",
            "grouping_keys": ["semantic_family"],
            "unit_groups": unit_groups,
            "source_versions": {"fixture": "v1"},
            "identity_versions": {"semantic_identity": "fixture-v1"},
            "claim_scope": "diagnostic_task_specific_reference",
        }
        for task in annotation_set.sampling_spec["required_tasks"]
    ]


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
    assert pair["exact_match"] is True
    check = service.finalize_reference_drift_check(
        protocol.id,
        first_pair["repeat_judgment_id"],
        disagreement_reason=None,
    )
    summary = service.reference_drift_summary(protocol.id)
    assert summary["within_annotator_within_codebook"]["eligible_repeated_units"] == 1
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
    summary = service.reference_drift_summary(protocol.id)
    assert summary["incomplete_checks"] == len(checks)
    assert summary["eligible_checks"] == 0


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
            operating_policy={},
        )
    policies = service.snapshot_inherited_split_unit_policies(created.id)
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
    } <= set(chronological_schema["required"])

    paths = {route.path for route in router.routes}
    assert "/api/annotation-sets/{annotation_set_id}/split-unit-policies" in paths
    assert "/api/annotation-sets/{annotation_set_id}/blind-queue/next" in paths
    assert "/api/reference-drift-protocols/{protocol_id}/summary" in paths
    assert (
        "/api/annotation-sets/{annotation_set_id}/evaluations/{analysis_run_id}/"
        "chronological-manifests"
    ) in paths
    assert "/api/chronological-evaluation-manifests/{manifest_id}/evaluate" in paths
