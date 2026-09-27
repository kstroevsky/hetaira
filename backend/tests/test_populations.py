from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import (
    PopulationExclusion,
    PopulationManifestService,
    PopulationMember,
)


def import_population_fixture(
    session: Session, tmp_path: Path, *, count: int = 5
) -> tuple[Corpus, str, ContentAddressedStore]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    corpus = Corpus(name="Population", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    source_path = tmp_path / "population.json"
    source_path.write_text(
        json.dumps(
            {
                "id": "population-chat",
                "name": "Population",
                "messages": [
                    {
                        "id": index + 1,
                        "type": "message",
                        "date": f"2026-01-01T10:{index:02d}:00+00:00",
                        "from": "Анна" if index % 2 == 0 else "Борис",
                        "from_id": "anna" if index % 2 == 0 else "boris",
                        "text": f"Сообщение {index + 1}",
                    }
                    for index in range(count)
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ContentAddressedStore(tmp_path / "objects")
    with source_path.open("rb") as source:
        stored = store.put_stream(source)
    result = ImportService(session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    return corpus, result.snapshot_id, store


def test_snapshot_population_reconstructs_exact_membership_page_by_page(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, store = import_population_fixture(db_session, tmp_path)
    service = PopulationManifestService(db_session, store)

    manifest = service.build_snapshot_messages(
        corpus.id,
        snapshot_id=snapshot_id,
        resolved_dependency_runs={"segmentation": "segmentation-run-1"},
    )
    first = service.page_members(manifest.id, limit=2)
    second = service.page_members(
        manifest.id, after_ordinal=first["next_cursor"], limit=2
    )
    third = service.page_members(
        manifest.id, after_ordinal=second["next_cursor"], limit=2
    )
    verification = service.verify_snapshot_membership(manifest.id)

    assert [item["ordinal"] for item in first["items"]] == [0, 1]
    assert [item["ordinal"] for item in second["items"]] == [2, 3]
    assert [item["ordinal"] for item in third["items"]] == [4]
    assert third["next_cursor"] is None
    assert verification == {
        "matches": True,
        "expected_count": 5,
        "actual_count": 5,
        "population_hash_matches": True,
    }
    assert manifest.resolved_dependency_runs == {
        "segmentation": "segmentation-run-1"
    }
    assert manifest.source_lineage["snapshot_manifest_hash"]
    members = [
        PopulationMember(
            object_type=item["object_type"],
            object_id=item["object_id"],
            revision_id=item["revision_id"],
            conversation_id=item["conversation_id"],
        )
        for item in first["items"] + second["items"] + third["items"]
    ]
    integrity = service.verify_integrity(manifest.id, page_size=2)
    comparison = service.compare_membership(manifest.id, members, page_size=2)
    reordered = service.compare_membership(
        manifest.id,
        list(reversed(members)),
        page_size=2,
    )

    assert integrity["matches"] is True
    assert integrity["population_count"] == 5
    assert integrity["exclusion_count"] == 0
    assert comparison["matches"] is True
    assert comparison["page_by_page_matches"] is True
    assert reordered["matches"] is False
    assert reordered["page_by_page_matches"] is False


def test_same_population_inputs_reuse_one_immutable_manifest(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, store = import_population_fixture(db_session, tmp_path)
    service = PopulationManifestService(db_session, store)
    first = service.build_snapshot_messages(corpus.id, snapshot_id=snapshot_id)
    second = service.build_snapshot_messages(corpus.id, snapshot_id=snapshot_id)

    assert first.id == second.id
    assert first.content_hash == second.content_hash

    db_session.commit()
    first.status = "invalidated"
    with pytest.raises(ValueError, match="PopulationManifest is immutable"):
        db_session.commit()
    db_session.rollback()


def test_exclusions_are_content_addressed_and_keep_explicit_reasons(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot_id, store = import_population_fixture(
        db_session, tmp_path, count=1
    )
    service = PopulationManifestService(db_session, store)
    manifest = service.commit(
        snapshot_id=snapshot_id,
        selector="eligible_messages",
        selector_version="eligible-messages-v1",
        members=[],
        exclusions=[
            PopulationExclusion(
                object_type="message",
                object_id="unresolved-actor",
                reason="unresolved_sender_identity",
            )
        ],
    )

    page = service.page_exclusions(manifest.id)
    integrity = service.verify_integrity(manifest.id)
    assert manifest.population_count == 0
    assert manifest.exclusion_count == 1
    assert manifest.exclusion_object_hash is not None
    assert page["items"][0]["reason"] == "unresolved_sender_identity"
    assert integrity["matches"] is True


def test_population_rejects_revision_outside_selected_snapshot(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, first_snapshot_id, store = import_population_fixture(
        db_session, tmp_path, count=1
    )
    _corpus2, second_snapshot_id, _store2 = import_population_fixture(
        db_session, tmp_path / "other", count=1
    )
    other = PopulationManifestService(db_session, store).build_snapshot_messages(
        corpus.id, snapshot_id=first_snapshot_id
    )
    other_member = PopulationManifestService(db_session, store).page_members(
        other.id, limit=1
    )["items"][0]

    with pytest.raises(ValueError, match="outside the selected snapshot"):
        PopulationManifestService(db_session, store).commit(
            snapshot_id=second_snapshot_id,
            selector="invalid",
            selector_version="invalid-v1",
            members=[
                PopulationMember(
                    object_type="message_revision",
                    object_id=other_member["object_id"],
                    revision_id=other_member["revision_id"],
                )
            ],
            exclusions=[],
        )


def test_object_store_read_path_rejects_non_digest_traversal(tmp_path: Path) -> None:
    store = ContentAddressedStore(tmp_path / "objects")

    with pytest.raises(ValueError, match="lowercase SHA-256"):
        store.path_for_hash("../../etc/passwd")
