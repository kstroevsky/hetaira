from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus, CorpusSnapshot
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.reference_acquisition import ReferenceAcquisitionService
from prometheus_observatory.reference_validity import ReferenceValidityService

SIGNAL_PROVENANCE = {
    "lexical_encoder_disagreement": "conversation-graph lexical-vs-encoder rank comparison",
    "uncertainty": "reference uncertainty triage v1",
}


def _reference_set(
    session: Session, tmp_path: Path, *, name: str
) -> tuple[object, ContentAddressedStore]:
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
                        "date": f"2026-02-{index + 1:02d}T10:00:00+00:00",
                        "from": "Анна" if index % 2 == 0 else "Борис",
                        "from_id": "anna" if index % 2 == 0 else "boris",
                        "text": f"Русский технический контекст номер {index + 1}",
                    }
                    for index in range(12)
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
        name=f"{name}-reference-v1",
        target_size=12,
        codebook_key="foundational-conversation-ru",
        codebook_version="0.1.0",
        seed=f"{name}-seed",
        required_tasks=["dialogue_act"],
        judgment_protocol="blind_ab_final_v1",
        split_policy_required=True,
    )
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
                "source_versions": {"fixture": "reference-validity-v1"},
                "identity_versions": {},
                "claim_scope": "diagnostic_task_specific_reference",
            }
        ],
    )
    return created, store


def _coverage() -> dict[str, object]:
    return {
        "domains": ["technical"],
        "conversation_scales": ["dyadic", "high_volume"],
        "platforms": ["telegram"],
        "code_switched_russian": "UNKNOWN",
    }


def _signals(units: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {
            "unit_id": units[0]["id"],
            "lexical_encoder_disagreement": 0.8,
            "uncertainty": 0.7,
        },
        {
            "unit_id": units[1]["id"],
            "lexical_encoder_disagreement": 0.4,
            "uncertainty": 0.5,
        },
    ]


def test_domain_holdout_is_whole_corpus_immutable_and_blocks_active_acquisition(
    db_session: Session, tmp_path: Path
) -> None:
    created, store = _reference_set(db_session, tmp_path, name="domain-holdout")
    validity = ReferenceValidityService(db_session, store)
    holdout = validity.create_domain_holdout(
        created.corpus_id,
        snapshot_id=created.snapshot_id,
        coverage=_coverage(),
        independence_status="UNKNOWN",
    )
    payload = validity.domain_holdout_payload(holdout.id)
    snapshot = db_session.get(CorpusSnapshot, created.snapshot_id)

    assert snapshot is not None
    assert holdout.population_count == snapshot.message_count
    assert payload["verification"]["whole_corpus_matches_source"] is True
    assert payload["verification"]["active_learning_permitted"] is False
    metadata = holdout.source_lineage["selector_metadata"]
    assert metadata["held_out_whole_corpus"] is True
    assert metadata["coverage"] == _coverage()
    assert metadata["cross_corpus_readiness"] == "DEFERRED_INDEPENDENCE_NOT_ESTABLISHED"
    assert metadata["promotion_evidence_status"] == (
        "UNESTABLISHED_REQUIRES_INDEPENDENT_EVALUATION"
    )

    replay = validity.create_domain_holdout(
        created.corpus_id,
        snapshot_id=created.snapshot_id,
        coverage=_coverage(),
        independence_status="UNKNOWN",
    )
    assert replay.id == holdout.id

    with pytest.raises(ValueError, match="metadata is already frozen"):
        validity.create_domain_holdout(
            created.corpus_id,
            snapshot_id=created.snapshot_id,
            coverage={**_coverage(), "domains": ["social"]},
            independence_status="UNKNOWN",
        )

    units = [
        unit
        for unit in AnnotationWorkbenchService(db_session).list_units(created.id)
        if unit["split"] in {"train", "development"}
    ]
    with pytest.raises(ValueError, match="whole-corpus domain holdout"):
        ReferenceAcquisitionService(db_session, store).create_active_learning_queue(
            created.id,
            manifest_role="DEVELOPMENT",
            target_size=1,
            seed="blocked-by-domain-holdout",
            signals=_signals(units[:2]),
            signal_provenance=SIGNAL_PROVENANCE,
        )


def test_active_acquisition_prevents_retroactive_domain_holdout(
    db_session: Session, tmp_path: Path
) -> None:
    created, store = _reference_set(db_session, tmp_path, name="already-active")
    units = [
        unit
        for unit in AnnotationWorkbenchService(db_session).list_units(created.id)
        if unit["split"] in {"train", "development"}
    ]
    assert len(units) >= 2
    ReferenceAcquisitionService(db_session, store).create_active_learning_queue(
        created.id,
        manifest_role="DEVELOPMENT",
        target_size=1,
        seed="active-first",
        signals=_signals(units[:2]),
        signal_provenance=SIGNAL_PROVENANCE,
    )

    with pytest.raises(ValueError, match="cannot later become a whole-corpus holdout"):
        ReferenceValidityService(db_session, store).create_domain_holdout(
            created.corpus_id,
            snapshot_id=created.snapshot_id,
            coverage=_coverage(),
            independence_status="INDEPENDENT_EXTERNAL",
        )


def test_public_benchmark_contract_is_sanity_only_and_rejects_private_upload(
    db_session: Session, tmp_path: Path
) -> None:
    service = ReferenceValidityService(
        db_session, ContentAddressedStore(tmp_path / "objects")
    )
    contract = service.public_benchmark_contract(
        dataset_key="public-discourse-benchmark",
        dataset_version="2026-01",
        benchmark_kind="discourse",
        source_access="LOCAL_PUBLIC_COPY",
        contains_private_corpus_content=False,
    )

    assert contract["evaluation_role"] == "SANITY_CHECK_ONLY"
    assert contract["russian_promotion_evidence"] is False
    assert contract["cross_corpus_validation_evidence"] is False
    assert contract["private_corpus_upload_permitted"] is False
    assert len(contract["contract_hash"]) == 64

    with pytest.raises(ValueError, match="private corpus content cannot be uploaded"):
        service.public_benchmark_contract(
            dataset_key="public-disentanglement-benchmark",
            dataset_version="1",
            benchmark_kind="disentanglement",
            source_access="PUBLIC_DOWNLOAD",
            contains_private_corpus_content=True,
        )
