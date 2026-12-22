from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

import prometheus_observatory.payload_storage as payload_storage_module
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Corpus,
    CorpusSnapshot,
    MessageFeature,
    new_id,
)
from prometheus_observatory.payload_storage import ImmutablePayloadStorage


def payload_context(db_session: Session) -> tuple[CorpusSnapshot, AnalysisRun]:
    corpus = Corpus(name="payload storage", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=2,
        label="payload-test",
    )
    db_session.add(snapshot)
    db_session.commit()
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="payload-test",
        status="running",
        progress=0,
        configuration={},
    )
    db_session.add(run)
    db_session.commit()
    return snapshot, run


def feature_for_chunk(
    snapshot: CorpusSnapshot,
    run: AnalysisRun,
    chunk_id: str,
    revision_id: str,
    row_index: int,
) -> MessageFeature:
    return MessageFeature(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_id=run.id,
        message_id=new_id(),
        revision_id=revision_id,
        feature_type="sentence_embedding",
        producer_hash="c" * 64,
        dimensions=2,
        values=[],
        payload_chunk_id=chunk_id,
        payload_row_index=row_index,
        truncated=False,
    )


def test_dense_payload_round_trip_uses_ordered_revision_row_map(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    chunk = storage.write_dense_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="sentence_embedding",
        revision_ids=["revision-a", "revision-b"],
        vectors=[[1.25, -2.5], [3.0, 4.5]],
    )
    features = [
        feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0),
        feature_for_chunk(snapshot, run, chunk.id, "revision-b", 1),
    ]

    vectors = storage.read_feature_vectors(features)

    assert chunk.revision_ids == ["revision-a", "revision-b"]
    assert chunk.row_count == 2
    assert chunk.dimensions == 2
    assert chunk.dtype == "float32"
    assert chunk.metadata_json["retention_lineage"] == "snapshot_revision_membership"
    assert vectors["revision-a"] == pytest.approx([1.25, -2.5])
    assert vectors["revision-b"] == pytest.approx([3.0, 4.5])
    assert storage.store.verify(chunk.object_hash).size_bytes == chunk.object_size_bytes


def test_dense_payload_reader_keeps_legacy_json_compatible(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    legacy = MessageFeature(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_id=run.id,
        message_id=new_id(),
        revision_id="legacy-revision",
        feature_type="sentence_embedding",
        producer_hash="d" * 64,
        dimensions=2,
        values=[0.5, 0.25],
        truncated=False,
    )

    assert storage.read_feature_vectors([legacy]) == {
        "legacy-revision": [0.5, 0.25]
    }


def test_dense_payload_binary_fallback_round_trip_without_analytics_extra(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot, run = payload_context(db_session)
    monkeypatch.setattr(payload_storage_module, "_pyarrow_modules", lambda: None)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    chunk = storage.write_dense_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="sentence_embedding",
        revision_ids=["revision-a"],
        vectors=[[0.125, -0.75]],
    )
    feature = feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0)

    assert chunk.storage_format == "dense-f32le-v1"
    assert chunk.metadata_json["parquet_available"] is False
    assert storage.read_feature_vectors([feature])["revision-a"] == pytest.approx(
        [0.125, -0.75]
    )


def test_payload_reader_rejects_corruption_and_row_map_drift(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    chunk = storage.write_dense_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="sentence_embedding",
        revision_ids=["revision-a"],
        vectors=[[1.0, 2.0]],
    )
    wrong_row = feature_for_chunk(snapshot, run, chunk.id, "revision-other", 0)
    with pytest.raises(ValueError, match="row map"):
        storage.read_feature_vectors([wrong_row])

    feature = feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0)
    storage.store.path_for_hash(chunk.object_hash).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum mismatch"):
        storage.read_feature_vectors([feature])


def test_dense_payload_reader_rejects_cross_linked_chunk_metadata(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    chunk = storage.write_dense_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="sentence_embedding",
        revision_ids=["revision-a"],
        vectors=[[1.0, 2.0]],
    )

    wrong_kind = feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0)
    wrong_kind.feature_type = "other_embedding"
    with pytest.raises(ValueError, match="payload kind"):
        storage.read_feature_vectors([wrong_kind])

    wrong_run = feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0)
    wrong_run.run_id = new_id()
    with pytest.raises(ValueError, match="producer run"):
        storage.read_feature_vectors([wrong_run])

    wrong_snapshot = feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0)
    wrong_snapshot.snapshot_id = new_id()
    with pytest.raises(ValueError, match="snapshot"):
        storage.read_feature_vectors([wrong_snapshot])

    chunk.row_map_hash = "0" * 64
    correct = feature_for_chunk(snapshot, run, chunk.id, "revision-a", 0)
    with pytest.raises(ValueError, match="row map checksum"):
        storage.read_feature_vectors([correct])


def test_structured_payload_round_trip_and_legacy_annotation_reader(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    payloads = [
        {"tokens": [{"text": "Привет", "start_codepoint": 0, "end_codepoint": 6}]},
        {"tokens": []},
    ]
    chunk = storage.write_json_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="linguistic_features",
        revision_ids=["revision-a", "revision-b"],
        payloads=payloads,
        schema="linguistic-features-payload.v1",
    )
    annotation = Annotation(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_id=run.id,
        object_type="message",
        object_id=new_id(),
        kind="linguistic_features",
        value={"storage": "immutable_payload_chunk"},
        evidence=[],
        status="provisional",
        raw_confidence=None,
        calibrated_confidence=None,
        alternatives=[],
        provenance={},
        payload_chunk_id=chunk.id,
        payload_row_index=0,
    )
    legacy = Annotation(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_id=run.id,
        object_type="message",
        object_id=new_id(),
        kind="legacy",
        value={"tokens": [{"text": "legacy"}]},
        evidence=[],
        status="provisional",
        raw_confidence=None,
        calibrated_confidence=None,
        alternatives=[],
        provenance={},
    )

    assert storage.read_annotation_value(annotation) == payloads[0]
    assert storage.read_annotation_value(legacy) == legacy.value
    assert chunk.metadata_json["retention_lineage"] == "snapshot_revision_membership"

    annotation.kind = "other_payload"
    with pytest.raises(ValueError, match="payload kind"):
        storage.read_annotation_value(annotation)


def test_payload_chunk_metadata_is_immutable_after_commit(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    chunk = storage.write_dense_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="sentence_embedding",
        revision_ids=["revision-a"],
        vectors=[[1.0, 2.0]],
    )
    db_session.commit()

    chunk.row_count = 2
    with pytest.raises(ValueError, match="ImmutablePayloadChunk is immutable"):
        db_session.commit()
    db_session.rollback()


def test_payload_chunk_identity_includes_ordered_revision_row_map(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    payload = [{"tokens": []}]
    first = storage.write_json_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="linguistic_features",
        revision_ids=["revision-a"],
        payloads=payload,
        schema="linguistic-features-payload.v1",
    )
    repeated = storage.write_json_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="linguistic_features",
        revision_ids=["revision-a"],
        payloads=payload,
        schema="linguistic-features-payload.v1",
    )
    second_row_map = storage.write_json_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="linguistic_features",
        revision_ids=["revision-b"],
        payloads=payload,
        schema="linguistic-features-payload.v1",
    )

    assert repeated.id == first.id
    assert second_row_map.id != first.id
    assert second_row_map.object_hash == first.object_hash
    assert second_row_map.row_map_hash != first.row_map_hash


def test_payload_chunk_identity_rejects_metadata_reinterpretation(
    db_session: Session, tmp_path: Path
) -> None:
    snapshot, run = payload_context(db_session)
    storage = ImmutablePayloadStorage(db_session, tmp_path / "objects")
    payload = [{"tokens": []}]
    storage.write_json_chunk(
        snapshot_id=snapshot.id,
        run_id=run.id,
        payload_kind="linguistic_features",
        revision_ids=["revision-a"],
        payloads=payload,
        schema="linguistic-features-payload.v1",
    )

    with pytest.raises(ValueError, match="identity conflicts"):
        storage.write_json_chunk(
            snapshot_id=snapshot.id,
            run_id=run.id,
            payload_kind="linguistic_features",
            revision_ids=["revision-a"],
            payloads=payload,
            schema="linguistic-features-payload.v2",
        )
