from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.evaluation import (
    create_reference_promotion_manifest,
    evaluate_reference_promotion_manifest,
)
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import AnalysisRun, Annotation, Corpus, Message
from prometheus_observatory.object_store import ContentAddressedStore


def _task_value(task: str) -> dict[str, str]:
    return {
        "dialogue_act": {"label": "ASSERT"},
        "proposition": {"type": "claim"},
        "stance": {
            "holder_id": "participant-a",
            "target_id": "proposition-1",
            "target_type": "proposition",
            "position": "support",
        },
        "epistemic_state": {
            "holder_id": "participant-a",
            "target_id": "proposition-1",
            "label": "knows",
        },
        "grounding": {"target_id": "message-target", "label": "ACK"},
        "argumentation": {
            "source_id": "proposition-2",
            "target_id": "proposition-1",
            "relation_type": "SUPPORTS",
        },
    }[task]


def _promotion_fixture(
    session: Session,
    tmp_path: Path,
    *,
    name: str,
    double_annotation_fraction: float,
    probabilistic: bool = False,
    judgment_protocol: str = "blind_ab_final_v1",
):
    register_codebooks(session)
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    source_path = tmp_path / f"{name}.json"
    source_path.write_text(
        json.dumps(
            {
                "id": f"{name}-chat",
                "name": name,
                "messages": [
                    {
                        "id": index + 1,
                        "type": "message",
                        "date": f"2026-03-{index + 1:02d}T10:00:00+00:00",
                        "from": "Анна" if index % 2 == 0 else "Борис",
                        "from_id": "anna" if index % 2 == 0 else "boris",
                        "text": f"Русское сообщение {index + 1} с аргументом и контекстом",
                    }
                    for index in range(10)
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ContentAddressedStore(tmp_path / "objects")
    with source_path.open("rb") as source:
        stored = store.put_stream(source)
    imported = ImportService(session).import_object(
        corpus,
        stored,
        source_path.name,
        "application/json",
        "telegram",
    )
    workbench = AnnotationWorkbenchService(session)
    created = workbench.create_set(
        corpus_id=corpus.id,
        snapshot_id=imported.snapshot_id,
        name=f"{name}-reference",
        target_size=10,
        codebook_key="foundational-conversation-ru",
        codebook_version="0.1.0",
        seed=f"{name}-seed",
        double_annotation_fraction=double_annotation_fraction,
        judgment_protocol=judgment_protocol,
        split_policy_required=judgment_protocol != "blind_ab_final_v1",
        _legacy_frozen_split_contract=judgment_protocol == "blind_ab_final_v1",
    )
    units = workbench.list_units(created.id)
    if judgment_protocol == "blind_ab_final_v1":
        assert {unit["split"] for unit in units} == {"train", "development", "test"}
    else:
        conversation_by_unit = {
            unit["id"]: db_message.conversation_id
            for unit in units
            if (db_message := session.get(Message, unit["object_id"])) is not None
        }
        assert set(conversation_by_unit) == {unit["id"] for unit in units}
        workbench.freeze_split_unit_policies(
            created.id,
            [
                {
                    "task": task,
                    "generalization_target": "held_out_reference_context",
                    "independence_unit": (
                        "target_proposition_plus_conversation"
                        if task == "stance"
                        else "message_revision"
                    ),
                    "grouping_keys": (
                        ["conversation_id", "target_proposition_id"]
                        if task == "stance"
                        else ["message_id"]
                    ),
                    "unit_groups": {
                        unit["id"]: (
                            {
                                "conversation_id": [conversation_by_unit[unit["id"]]],
                                "target_proposition_id": ["promotion-fixture-target"],
                            }
                            if task == "stance"
                            else {"message_id": [unit["object_id"]]}
                        )
                        for unit in units
                    },
                    "source_versions": {"fixture": "promotion-v1"},
                    "identity_versions": (
                        {"target_identity": "promotion-fixture-v1"} if task == "stance" else {}
                    ),
                    "claim_scope": "diagnostic_task_specific_reference",
                }
                for task in created.sampling_spec["required_tasks"]
            ],
        )
    for unit in units:
        for task in created.sampling_spec["required_tasks"]:
            annotation = {
                "kind": task,
                "value": _task_value(task),
                "spans": [{"start_codepoint": 0, "end_codepoint": len(unit["text"])}],
            }
            if judgment_protocol == "blind_ab_final_v1":
                workbench.submit_task_judgment(
                    unit["id"],
                    task,
                    "A",
                    status="PRESENT",
                    annotator="trained-annotator-a",
                    annotations=[annotation],
                )
                if unit["strata"]["double_annotation_required"]:
                    workbench.submit_task_judgment(
                        unit["id"],
                        task,
                        "B",
                        status="PRESENT",
                        annotator="independent-annotator-b",
                        annotations=[annotation],
                    )
            workbench.submit_task_judgment(
                unit["id"],
                task,
                "FINAL",
                status="PRESENT",
                annotator="adjudicator-c",
                annotations=[annotation],
            )
    workbench.freeze(created.id)
    policies = workbench.snapshot_inherited_split_unit_policies(created.id)

    run = AnalysisRun(
        snapshot_id=created.snapshot_id,
        run_type="promotion-fixture",
        status="completed",
        progress=1,
        configuration={"producer": "promotion-fixture-v1"},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    session.add(run)
    session.flush()
    for unit in units:
        if unit["split"] != "test":
            continue
        for task in created.sampling_spec["required_tasks"]:
            session.add(
                Annotation(
                    snapshot_id=created.snapshot_id,
                    run_id=run.id,
                    object_type="anchor_message",
                    object_id=unit["object_id"],
                    kind=task,
                    value=_task_value(task),
                    evidence=[
                        {
                            "revision_id": unit["revision_id"],
                            "start_codepoint": 0,
                            "end_codepoint": len(unit["text"]),
                        }
                    ],
                    status="provisional",
                    raw_confidence=0.9 if probabilistic else None,
                    calibrated_confidence=0.9 if probabilistic else None,
                    provenance={},
                )
            )
    session.commit()
    return created, run, policies


def _manifest(
    session: Session,
    created,
    run: AnalysisRun,
    policies,
    *,
    model_kind: str = "DETERMINISTIC",
    promotion_scope: str = "PRIMITIVE_TASKS",
    retrieval_evidence: dict | None = None,
):
    operating_policy = (
        {
            "abstention_threshold": 0.65,
            "threshold_selected_on": "development",
        }
        if model_kind == "PROBABILISTIC"
        else {}
    )
    return create_reference_promotion_manifest(
        session,
        created.id,
        run.id,
        split_policy_ids=[policy.id for policy in policies],
        trained_annotator_identity="trained-annotator-a",
        trained_annotator_slot="A",
        uncertainty_procedure={
            "method": "paired_cluster_bootstrap",
            "selected_on": "development",
            "cluster_unit": "frozen_split_group",
        },
        model_kind=model_kind,
        promotion_scope=promotion_scope,
        operating_policy=operating_policy,
        retrieval_evidence=retrieval_evidence,
    )


def test_promotion_manifest_freezes_real_human_baseline_and_preserved_gates(
    db_session: Session, tmp_path: Path
) -> None:
    created, run, policies = _promotion_fixture(
        db_session,
        tmp_path,
        name="promotion-pass",
        double_annotation_fraction=0.3,
    )
    manifest = _manifest(db_session, created, run, policies)
    replay = _manifest(db_session, created, run, policies)

    assert replay.id == manifest.id
    assert manifest.trained_annotator_baseline["source"] == (
        "persisted_human_judgments_vs_FINAL"
    )
    assert manifest.trained_annotator_baseline["task_macro_f1"] == pytest.approx(1)
    assert manifest.reference_independence["fully_independent_reference"] is True
    assert manifest.reference_independence["complete_distinct_required_role_unit_tasks"] == (
        manifest.reference_independence["expected_unit_tasks"]
    )
    assert manifest.reference_independence[
        "complete_distinct_A_B_FINAL_double_unit_tasks"
    ] == manifest.reference_independence["expected_double_unit_tasks"]
    assert manifest.comparison_protocol["noninferiority_margin_macro_f1"] == 0.05
    assert manifest.comparison_protocol["task_floors"] == {
        "SIMPLE_CLASSIFICATION": 0.8,
        "DIFFICULT_SPAN_RELATION": 0.7,
    }
    assert manifest.comparison_protocol["task_difficulty"]["dialogue_act"] == (
        "SIMPLE_CLASSIFICATION"
    )
    assert manifest.comparison_protocol["task_difficulty"]["stance"] == (
        "DIFFICULT_SPAN_RELATION"
    )

    report = evaluate_reference_promotion_manifest(db_session, manifest.id)

    assert report["gate_summary"]["task_floors_passed"] is True
    assert report["gate_summary"]["noninferiority_point_estimate_passed"] is True
    assert report["gate_summary"]["independent_multi_human_reference"] is True
    assert report["gate_summary"]["preserved_point_gates_passed"] is True
    assert report["gate_summary"]["failed_tasks"] == []
    assert report["gate_summary"]["unqualified_composite_point_gate_passed"] is True
    assert report["gate_summary"]["unqualified_composite_gate_open"] is False
    assert report["gate_summary"]["promotion_disposition"] == "PROVISIONAL"
    assert report["gate_summary"]["scientific_promotion_activated"] is False
    assert report["noninferiority_gate"]["model_task_macro_f1"] == pytest.approx(1)
    assert report["noninferiority_gate"]["point_estimate_passed"] is True
    assert report["noninferiority_gate"]["statistical_noninferiority_established"] is False
    assert report["retrieval_gate"]["required"] is False
    assert report["selective_prediction"]["status"] == "NOT_APPLICABLE_DETERMINISTIC_MODEL"
    assert report["uncertainty_procedure"]["frozen_before_heldout_evaluation"] is True
    assert all(
        task["class_macro_f1"] == pytest.approx(1)
        for task in report["heldout_metrics"]["by_task"].values()
    )

    with pytest.raises(ValueError, match="immutable"):
        manifest.operating_policy = {"changed": True}
        db_session.commit()
    db_session.rollback()


def test_promotion_accepts_protocol_required_multi_human_reference_without_full_ab_coverage(
    db_session: Session, tmp_path: Path
) -> None:
    created, run, policies = _promotion_fixture(
        db_session,
        tmp_path,
        name="promotion-single-plus-final-reference",
        double_annotation_fraction=0,
    )
    manifest = _manifest(db_session, created, run, policies)
    report = evaluate_reference_promotion_manifest(db_session, manifest.id)

    assert manifest.reference_independence["expected_double_unit_tasks"] == 0
    assert manifest.reference_independence["fully_independent_reference"] is True
    assert report["gate_summary"]["independent_multi_human_reference"] is True
    assert report["gate_summary"]["preserved_point_gates_passed"] is True
    assert report["gate_summary"]["promotion_disposition"] == "PROVISIONAL"


def test_promotion_manifest_rejects_one_human_reference_protocol(
    db_session: Session, tmp_path: Path
) -> None:
    created, run, policies = _promotion_fixture(
        db_session,
        tmp_path,
        name="promotion-one-human-reference",
        double_annotation_fraction=0,
        judgment_protocol="single_final_reference_v1",
    )

    with pytest.raises(ValueError, match="blind A/B/FINAL task judgments"):
        _manifest(db_session, created, run, policies)


def test_probabilistic_promotion_requires_selective_prediction_evidence(
    db_session: Session, tmp_path: Path
) -> None:
    created, run, policies = _promotion_fixture(
        db_session,
        tmp_path,
        name="promotion-probabilistic",
        double_annotation_fraction=1,
        probabilistic=True,
    )
    manifest = _manifest(
        db_session,
        created,
        run,
        policies,
        model_kind="PROBABILISTIC",
    )
    report = evaluate_reference_promotion_manifest(db_session, manifest.id)

    assert report["calibration_gate"]["reported"] is True
    assert report["selective_prediction"]["status"] == "UNAVAILABLE"
    assert report["selective_prediction"]["test_time_threshold_selection_allowed"] is False
    assert report["gate_summary"]["probabilistic_requirements_passed"] is False
    assert report["gate_summary"]["preserved_point_gates_passed"] is False


def test_synthesis_gate_preserves_russian_query_count_and_recall_thresholds(
    db_session: Session, tmp_path: Path
) -> None:
    created, run, policies = _promotion_fixture(
        db_session,
        tmp_path,
        name="promotion-retrieval",
        double_annotation_fraction=1,
    )
    evidence = {
        "source_reference": "frozen-retrieval-evaluation-v1",
        "evidence_hash": "a" * 64,
        "query_population_hash": "b" * 64,
        "query_count": 299,
        "all_queries_russian": True,
        "recall_at_20": 0.95,
    }
    manifest = _manifest(
        db_session,
        created,
        run,
        policies,
        promotion_scope="SYNTHESIS",
        retrieval_evidence=evidence,
    )
    report = evaluate_reference_promotion_manifest(db_session, manifest.id)

    assert report["retrieval_gate"]["required"] is True
    assert report["retrieval_gate"]["minimum_russian_queries"] == 300
    assert report["retrieval_gate"]["minimum_recall_at_20"] == 0.9
    assert report["retrieval_gate"]["passed"] is False
    assert report["gate_summary"]["preserved_point_gates_passed"] is False


def test_promotion_manifest_detects_producer_mutation_before_evaluation(
    db_session: Session, tmp_path: Path
) -> None:
    created, run, policies = _promotion_fixture(
        db_session,
        tmp_path,
        name="promotion-producer-freeze",
        double_annotation_fraction=1,
    )
    manifest = _manifest(db_session, created, run, policies)
    run.configuration = {"producer": "changed-after-freeze"}
    db_session.commit()

    with pytest.raises(ValueError, match="producer identity changed"):
        evaluate_reference_promotion_manifest(db_session, manifest.id)
