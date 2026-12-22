from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import AnnotationUnit, Corpus
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.reference_acquisition import ReferenceAcquisitionService


def _reference_set(
    session: Session, tmp_path: Path, *, freeze_split_policy: bool = True
) -> tuple[object, ContentAddressedStore]:
    register_codebooks(session)
    corpus = Corpus(name="Reference acquisition", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    source_path = tmp_path / "reference-acquisition.json"
    source_path.write_text(
        json.dumps(
            {
                "id": "reference-acquisition-chat",
                "name": "Reference acquisition",
                "messages": [
                    {
                        "id": index + 1,
                        "type": "message",
                        "date": f"2026-01-{index + 1:02d}T10:00:00+00:00",
                        "from": "Анна" if index % 2 == 0 else "Борис",
                        "from_id": "anna" if index % 2 == 0 else "boris",
                        "text": f"Русское сообщение номер {index + 1} с аргументом и контекстом",
                    }
                    for index in range(15)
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
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    workbench = AnnotationWorkbenchService(session)
    created = workbench.create_set(
        corpus_id=corpus.id,
        snapshot_id=imported.snapshot_id,
        name="reference-acquisition-source-v1",
        target_size=15,
        codebook_key="foundational-conversation-ru",
        codebook_version="0.1.0",
        seed="reference-acquisition-test",
        double_annotation_fraction=1,
        required_tasks=["dialogue_act"],
        judgment_protocol="blind_ab_final_v1",
        split_policy_required=True,
    )
    if freeze_split_policy:
        units = workbench.list_units(created.id)
        workbench.freeze_split_unit_policies(
            created.id,
            [
                {
                    "task": "dialogue_act",
                    "generalization_target": "held_out_reference_units",
                    "independence_unit": "message_revision",
                    "grouping_keys": ["fixture_group"],
                    "unit_groups": {
                        unit["id"]: {"fixture_group": [unit["id"]]} for unit in units
                    },
                    "source_versions": {"fixture": "reference-acquisition-v1"},
                    "identity_versions": {},
                    "claim_scope": "diagnostic_task_specific_reference",
                }
            ],
        )
    return created, store


def _signal(unit_id: str, score: float) -> dict[str, object]:
    return {
        "unit_id": unit_id,
        "lexical_encoder_disagreement": score,
        "discourse_disagreement": 1.0 - score,
        "uncertainty": score,
    }


SIGNAL_PROVENANCE = {
    "lexical_encoder_disagreement": "conversation-graph lexical-vs-encoder rank comparison",
    "discourse_disagreement": "conversation-graph discourse relation comparison",
    "uncertainty": "reference uncertainty triage v1",
}


def test_active_learning_membership_is_deterministic_immutable_and_signal_blind(
    db_session: Session, tmp_path: Path
) -> None:
    created, store = _reference_set(db_session, tmp_path)
    workbench = AnnotationWorkbenchService(db_session)
    units = workbench.list_units(created.id)
    candidates = [unit for unit in units if unit["split"] in {"train", "development"}]
    assert len(candidates) >= 3

    service = ReferenceAcquisitionService(db_session, store)
    signals = [
        _signal(unit["id"], score)
        for unit, score in zip(candidates[:3], (0.9, 0.6, 0.2), strict=True)
    ]
    first = service.create_active_learning_queue(
        created.id,
        manifest_role="DEVELOPMENT",
        target_size=2,
        seed="queue-seed",
        signals=signals,
        signal_provenance=SIGNAL_PROVENANCE,
    )
    second = service.create_active_learning_queue(
        created.id,
        manifest_role="DEVELOPMENT",
        target_size=2,
        seed="queue-seed",
        signals=list(reversed(signals)),
        signal_provenance=SIGNAL_PROVENANCE,
    )
    members = service.population_service.page_members(first.id, limit=10)["items"]

    assert second.id == first.id
    assert [member["object_id"] for member in members] == [
        candidates[0]["object_id"],
        candidates[1]["object_id"],
    ]
    metadata = first.source_lineage["selector_metadata"]
    assert metadata["manifest_role"] == "DEVELOPMENT"
    assert metadata["reserved_splits"] == ["test"]
    assert metadata["annotator_payload_policy"] == "signal_blind"
    assert metadata["disagreement_policy"] == "retain_components_no_forced_consensus"
    assert len(metadata["split_policy_ids"]) == 1
    assert len(metadata["split_policy_hashes"]) == 1
    assert metadata["split_policy_versions"] == ["split-unit-policy@0.1.0"]

    with store.open(metadata["signal_object_hash"]) as stream:
        signal_records = [json.loads(line) for line in stream]
    assert signal_records[0]["signals"]
    assert "lexical_encoder_disagreement" in {
        name for record in signal_records for name in record["signals"]
    }

    payload = service.next_blind_item(first.id, annotator="annotator-a")
    assert payload is not None
    assert payload["unit_id"] in {candidates[0]["id"], candidates[1]["id"]}
    assert "split" not in payload
    assert "strata" not in payload
    assert "signal_object_hash" not in payload
    assert not any(name in json.dumps(payload) for name in SIGNAL_PROVENANCE)

    db_session.commit()
    first.status = "invalidated"
    with pytest.raises(ValueError, match="PopulationManifest is immutable"):
        db_session.commit()
    db_session.rollback()


def test_active_learning_requires_frozen_split_policy_before_selection(
    db_session: Session, tmp_path: Path
) -> None:
    created, store = _reference_set(
        db_session,
        tmp_path,
        freeze_split_policy=False,
    )
    unit = AnnotationWorkbenchService(db_session).list_units(created.id)[0]
    with pytest.raises(ValueError, match="SplitUnitPolicy must be frozen"):
        ReferenceAcquisitionService(db_session, store).create_active_learning_queue(
            created.id,
            manifest_role="DEVELOPMENT",
            target_size=1,
            seed="missing-split-policy",
            signals=[_signal(unit["id"], 0.5)],
            signal_provenance=SIGNAL_PROVENANCE,
        )


def test_active_learning_rejects_unit_split_drift_after_policy_freeze(
    db_session: Session, tmp_path: Path
) -> None:
    created, store = _reference_set(db_session, tmp_path)
    listed = AnnotationWorkbenchService(db_session).list_units(created.id)
    unit_payload = listed[0]
    unit = db_session.get(AnnotationUnit, unit_payload["id"])
    assert unit is not None
    unit.split = "test" if unit.split != "test" else "train"
    db_session.commit()

    with pytest.raises(ValueError, match="no longer matches frozen SplitUnitPolicy"):
        ReferenceAcquisitionService(db_session, store).create_active_learning_queue(
            created.id,
            manifest_role="DEVELOPMENT",
            target_size=1,
            seed="split-drift",
            signals=[_signal(unit.id, 0.5)],
            signal_provenance=SIGNAL_PROVENANCE,
        )


def test_active_learning_cannot_contaminate_test_and_frozen_test_ignores_scores(
    db_session: Session, tmp_path: Path
) -> None:
    created, store = _reference_set(db_session, tmp_path)
    workbench = AnnotationWorkbenchService(db_session)
    units = workbench.list_units(created.id)
    test_unit = next(unit for unit in units if unit["split"] == "test")
    candidates = [unit for unit in units if unit["split"] in {"train", "development"}]
    assert len(candidates) >= 2

    service = ReferenceAcquisitionService(db_session, store)
    frozen_before = service.create_frozen_test_manifest(created.id)
    frozen_members_before = service.population_service.page_members(
        frozen_before.id, limit=100
    )["items"]
    assert frozen_before.source_lineage["selector_metadata"]["manifest_role"] == (
        "FROZEN_EVALUATION"
    )
    assert frozen_before.source_lineage["selector_metadata"]["signal_object_hash"] is None

    with pytest.raises(ValueError, match="reserved frozen evaluation/test"):
        service.create_active_learning_queue(
            created.id,
            manifest_role="DEVELOPMENT",
            target_size=1,
            seed="contamination",
            signals=[_signal(test_unit["id"], 0.9)],
            signal_provenance=SIGNAL_PROVENANCE,
        )
    with pytest.raises(ValueError, match="DEVELOPMENT or explicit CHALLENGE"):
        service.create_active_learning_queue(
            created.id,
            manifest_role="FROZEN_EVALUATION",
            target_size=1,
            seed="wrong-role",
            signals=[_signal(candidates[0]["id"], 0.9)],
            signal_provenance=SIGNAL_PROVENANCE,
        )

    service.create_active_learning_queue(
        created.id,
        manifest_role="CHALLENGE",
        target_size=1,
        seed="challenge",
        signals=[_signal(candidates[0]["id"], 0.9), _signal(candidates[1]["id"], 0.1)],
        signal_provenance=SIGNAL_PROVENANCE,
    )
    service.create_active_learning_queue(
        created.id,
        manifest_role="CHALLENGE",
        target_size=1,
        seed="challenge",
        signals=[_signal(candidates[0]["id"], 0.1), _signal(candidates[1]["id"], 0.9)],
        signal_provenance=SIGNAL_PROVENANCE,
    )
    frozen_after = service.create_frozen_test_manifest(created.id)
    frozen_members_after = service.population_service.page_members(
        frozen_after.id, limit=100
    )["items"]

    assert frozen_after.id == frozen_before.id
    assert frozen_after.population_hash == frozen_before.population_hash
    assert frozen_members_after == frozen_members_before
