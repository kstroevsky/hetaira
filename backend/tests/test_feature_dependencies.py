from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.availability import (
    KNOWN,
    NOT_APPLICABLE,
    UNKNOWN,
    feature_available_at,
    revision_availability,
    utc,
)
from prometheus_observatory.feature_dependencies import (
    FeatureDependencyRegistry,
    FeatureRequirement,
)
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Corpus,
    CorpusSnapshot,
    MessageFeature,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.schemas import SemanticIdentityRunCreate, SemanticStateRunCreate
from prometheus_observatory.semantic_state import SemanticStateService


def feature_context(
    db_session: Session, tmp_path: Path
) -> tuple[Corpus, CorpusSnapshot, AnalysisRun, list[SnapshotMessageRevision]]:
    corpus = Corpus(name="Feature dependencies", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    source_path = tmp_path / "feature-dependencies.json"
    source_path.write_text(
        json.dumps(
            {
                "id": "feature-dependencies",
                "name": "Feature dependencies",
                "messages": [
                    {
                        "id": index + 1,
                        "type": "message",
                        "date": f"2026-01-{index + 1:02d}T10:00:00+00:00",
                        "from": "Анна" if index % 2 == 0 else "Борис",
                        "from_id": "anna" if index % 2 == 0 else "boris",
                        "text": f"Команда обсуждает релиз, пример {index}.",
                    }
                    for index in range(6)
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    assert snapshot is not None
    memberships = list(
        db_session.scalars(
            select(SnapshotMessageRevision)
            .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
            .order_by(SnapshotMessageRevision.revision_id)
        )
    )
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="test-features",
        status="completed",
        progress=1,
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    return corpus, snapshot, run, memberships


def add_feature(
    session: Session,
    snapshot: CorpusSnapshot,
    run: AnalysisRun,
    membership: SnapshotMessageRevision,
    producer_hash: str,
    values: list[float],
    *,
    force_unknown: bool = False,
    fit_status: str = NOT_APPLICABLE,
    force_known_available_at: bool = False,
    support_end_offset: timedelta | None = None,
    computed_at_offset: timedelta | None = None,
) -> None:
    source_availability = revision_availability(session, membership.revision_id)
    input_status = UNKNOWN if force_unknown else source_availability.status
    input_available_at = None if force_unknown else source_availability.evidence_available_at
    availability_status, available_at = feature_available_at(
        input_status=input_status,
        input_available_at=input_available_at,
        fit_status=fit_status,
        fit_available_at=None,
    )
    if force_known_available_at and input_available_at is not None:
        availability_status = KNOWN
        available_at = input_available_at
    support_end_at = source_availability.event_at + (support_end_offset or timedelta())
    computed_at = (
        available_at + computed_at_offset
        if computed_at_offset is not None and available_at is not None
        else run.created_at
    )
    session.add(
        MessageFeature(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_id=run.id,
            message_id=membership.message_id,
            revision_id=membership.revision_id,
            feature_type="sentence_embedding",
            producer_hash=producer_hash,
            dimensions=len(values),
            values=values,
            truncated=False,
            event_at=source_availability.event_at,
            input_available_at=input_available_at,
            input_availability_status=input_status,
            fit_available_at=None,
            fit_availability_status=fit_status,
            available_at=available_at,
            availability_status=availability_status,
            support_start_at=source_availability.event_at,
            support_end_at=support_end_at,
            computed_at=computed_at,
            availability_provenance={"input": source_availability.provenance},
        )
    )
    session.flush()


def commit_manifest(
    registry: FeatureDependencyRegistry,
    snapshot: CorpusSnapshot,
    run: AnalysisRun,
    producer: str,
    producer_hash: str,
    *,
    fit_population: dict | None = None,
):
    return registry.commit_feature_set(
        snapshot_id=snapshot.id,
        run_id=run.id,
        feature_type="sentence_embedding",
        producer=producer,
        model_revision="revision-1",
        producer_hash=producer_hash,
        configuration={"pooling": "mean", "normalized": True},
        normalization="l2",
        fit_population=fit_population,
    )


def test_registry_resolves_one_exact_completed_feature_set(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    registry = FeatureDependencyRegistry(db_session)
    manifest = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)

    resolution = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=manifest.id,
            producer="encoder-a",
            model_revision="revision-1",
        ),
    )

    assert resolution.status == "resolved"
    assert resolution.snapshot_id == snapshot.id
    assert resolution.feature_type == "sentence_embedding"
    assert resolution.content_hash == manifest.content_hash
    assert resolution.producer_hash == "a" * 64
    assert resolution.producer_run_ids == [run.id]
    assert resolution.configuration_hash == manifest.configuration_hash
    assert resolution.membership_hash == manifest.membership_hash
    assert resolution.coverage_count == 1
    assert resolution.missing_count == len(memberships) - 1
    assert resolution.dtype == "float64"
    assert resolution.normalization == "l2"
    assert resolution.truncation == {"truncated_revision_ids": []}
    assert resolution.language_routing == {}
    assert resolution.fit_population == {}


def test_registry_can_select_an_exact_feature_producer_run(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    registry = FeatureDependencyRegistry(db_session)
    manifest = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)

    matching = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_run_id=run.id,
        ),
    )
    missing = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_run_id=new_id(),
        ),
    )

    assert matching.status == "resolved"
    assert matching.manifest_id == manifest.id
    assert matching.producer_run_ids == [run.id]
    assert missing.status == "unavailable"
    assert missing.reason == "requested_feature_set_not_found"


def test_registry_refuses_manifest_until_all_producer_runs_complete(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    run.status = "running"
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    registry = FeatureDependencyRegistry(db_session)
    manifest = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)

    unresolved = registry.resolve(
        snapshot.id,
        FeatureRequirement(feature_type="sentence_embedding", feature_set_id=manifest.id),
    )
    assert unresolved.status == "unavailable"
    assert unresolved.reason == "feature_set_producer_run_not_completed"
    assert unresolved.candidate_manifest_ids == [manifest.id]

    run.status = "completed"
    resolved = registry.resolve(
        snapshot.id,
        FeatureRequirement(feature_type="sentence_embedding", feature_set_id=manifest.id),
    )
    assert resolved.status == "resolved"
    assert resolved.manifest_id == manifest.id


def test_manifest_records_input_fit_support_and_computation_availability(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    add_feature(db_session, snapshot, run, memberships[1], "a" * 64, [0.0, 1.0])

    manifest = commit_manifest(
        FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
    )

    rows = list(
        db_session.scalars(
            select(MessageFeature)
            .where(MessageFeature.run_id == run.id)
            .order_by(MessageFeature.event_at)
        )
    )
    assert manifest.input_availability_status == "KNOWN"
    assert manifest.fit_availability_status == "NOT_APPLICABLE"
    assert manifest.availability_status == "KNOWN"
    assert utc(manifest.max_input_available_at) == utc(rows[-1].input_available_at)
    assert utc(manifest.available_at) == utc(rows[-1].available_at)
    assert utc(manifest.support_start_at) == utc(rows[0].support_start_at)
    assert utc(manifest.support_end_at) == utc(rows[-1].support_end_at)
    assert manifest.computed_at is not None


def test_predictive_resolution_rejects_future_or_unknown_feature_availability(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    registry = FeatureDependencyRegistry(db_session)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    known = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)
    assert known.available_at is not None

    too_early = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=known.id,
            prediction_time=known.available_at - timedelta(seconds=1),
        ),
    )
    available = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=known.id,
            prediction_time=known.available_at,
        ),
    )

    assert too_early.status == "unavailable"
    assert too_early.reason == "feature_available_after_prediction_time"
    assert available.status == "resolved"

    add_feature(
        db_session,
        snapshot,
        run,
        memberships[1],
        "b" * 64,
        [0.0, 1.0],
        force_unknown=True,
    )
    unknown = commit_manifest(registry, snapshot, run, "encoder-b", "b" * 64)
    retrospective = registry.resolve(
        snapshot.id,
        FeatureRequirement(feature_type="sentence_embedding", feature_set_id=unknown.id),
    )
    predictive = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=unknown.id,
            prediction_time=known.available_at,
        ),
    )

    assert retrospective.status == "resolved"
    assert retrospective.availability_status == "UNKNOWN"
    assert predictive.status == "unavailable"
    assert predictive.reason == "feature_availability_unknown_at_prediction_time"


def test_predictive_resolution_can_use_available_prefix_of_larger_feature_set(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    registry = FeatureDependencyRegistry(db_session)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    add_feature(db_session, snapshot, run, memberships[1], "a" * 64, [0.0, 1.0])
    manifest = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)
    features = list(
        db_session.scalars(
            select(MessageFeature)
            .where(MessageFeature.run_id == run.id)
            .order_by(MessageFeature.available_at)
        )
    )
    first = features[0]
    assert first.available_at is not None
    assert manifest.available_at is not None
    assert utc(manifest.available_at) > utc(first.available_at)

    whole_manifest = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=manifest.id,
            prediction_time=first.available_at,
        ),
    )
    prefix = registry.resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=manifest.id,
            prediction_time=first.available_at,
        ),
        required_revision_ids=[first.revision_id],
    )

    assert whole_manifest.status == "unavailable"
    assert whole_manifest.reason == "feature_available_after_prediction_time"
    assert prefix.status == "resolved"
    assert utc(prefix.available_at) == utc(first.available_at)
    assert utc(prefix.available_at) <= utc(first.available_at)


def test_predictive_resolution_checks_fit_provenance_even_when_available_at_is_known(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(
        db_session,
        snapshot,
        run,
        memberships[0],
        "a" * 64,
        [1.0, 0.0],
        fit_status=UNKNOWN,
        force_known_available_at=True,
    )
    feature = db_session.scalar(select(MessageFeature).where(MessageFeature.run_id == run.id))
    assert feature is not None
    assert feature.available_at is not None
    manifest = commit_manifest(
        FeatureDependencyRegistry(db_session),
        snapshot,
        run,
        "encoder-a",
        "a" * 64,
        fit_population={"status": "unknown"},
    )

    resolution = FeatureDependencyRegistry(db_session).resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=manifest.id,
            prediction_time=feature.available_at,
        ),
    )

    assert resolution.status == "unavailable"
    assert resolution.reason == "feature_fit_availability_unknown_at_prediction_time"


def test_learned_feature_set_requires_explicit_fit_population_identity(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(
        db_session,
        snapshot,
        run,
        memberships[0],
        "a" * 64,
        [1.0, 0.0],
        fit_status=UNKNOWN,
    )

    with pytest.raises(ValueError, match="explicit fit_population identity"):
        commit_manifest(
            FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
        )


def test_producer_hash_cannot_alias_a_different_model_revision(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    registry = FeatureDependencyRegistry(db_session)
    commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)

    with pytest.raises(ValueError, match="producer hash cannot be reused"):
        registry.commit_feature_set(
            snapshot_id=snapshot.id,
            run_id=run.id,
            feature_type="sentence_embedding",
            producer="encoder-a",
            model_revision="revision-2",
            producer_hash="a" * 64,
            configuration={"pooling": "mean", "normalized": True},
            normalization="l2",
        )


def test_predictive_resolution_rejects_fit_support_from_after_prediction_time(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(
        db_session,
        snapshot,
        run,
        memberships[0],
        "a" * 64,
        [1.0, 0.0],
        support_end_offset=timedelta(days=1),
    )
    feature = db_session.scalar(select(MessageFeature).where(MessageFeature.run_id == run.id))
    assert feature is not None
    assert feature.available_at is not None
    manifest = commit_manifest(
        FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
    )

    resolution = FeatureDependencyRegistry(db_session).resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=manifest.id,
            prediction_time=feature.available_at,
        ),
    )

    assert resolution.status == "unavailable"
    assert resolution.reason == "feature_fit_support_after_prediction_time"


def test_predictive_resolution_allows_late_computation_of_historical_inputs(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(
        db_session,
        snapshot,
        run,
        memberships[0],
        "a" * 64,
        [1.0, 0.0],
        computed_at_offset=timedelta(days=365),
    )
    feature = db_session.scalar(select(MessageFeature).where(MessageFeature.run_id == run.id))
    assert feature is not None
    assert feature.available_at is not None
    manifest = commit_manifest(
        FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
    )

    resolution = FeatureDependencyRegistry(db_session).resolve(
        snapshot.id,
        FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=manifest.id,
            prediction_time=feature.available_at,
        ),
    )

    assert resolution.status == "resolved"
    assert utc(resolution.computed_at) > utc(feature.available_at)


def test_registry_never_mixes_producers_or_silently_selects_an_ambiguous_set(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    registry = FeatureDependencyRegistry(db_session)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    first = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)
    add_feature(db_session, snapshot, run, memberships[1], "b" * 64, [0.0, 1.0])
    second = commit_manifest(registry, snapshot, run, "encoder-b", "b" * 64)

    ambiguous = registry.resolve(
        snapshot.id, FeatureRequirement(feature_type="sentence_embedding")
    )
    resolved = registry.resolve(
        snapshot.id,
        FeatureRequirement(feature_type="sentence_embedding", feature_set_id=second.id),
    )

    assert first.producer_hash != second.producer_hash
    assert ambiguous.status == "unavailable"
    assert ambiguous.reason == "feature_requirement_resolves_ambiguously"
    assert ambiguous.candidate_manifest_ids == [first.id, second.id]
    assert resolved.manifest_id == second.id


def test_registry_rejects_incompatible_dimensions(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    add_feature(db_session, snapshot, run, memberships[1], "a" * 64, [1.0, 0.0, 0.0])

    with pytest.raises(ValueError, match="incompatible dimensions"):
        commit_manifest(
            FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
        )


def test_semantic_state_pins_missing_embedding_request_and_keeps_tfidf_separate(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _snapshot, _run, _memberships = feature_context(db_session, tmp_path)
    missing = FeatureRequirement(
        feature_type="sentence_embedding",
        producer="missing-encoder",
        model_revision="missing-revision",
    )

    unavailable = SemanticStateService(db_session).build(
        corpus.id, feature_requirement=missing
    )
    repeated = SemanticStateService(db_session).build(corpus.id, feature_requirement=missing)
    tfidf = SemanticStateService(db_session).build(corpus.id)

    assert unavailable.id == repeated.id
    assert unavailable.payload["semantic_change"]["status"] == "unavailable"
    assert unavailable.payload["semantic_change"]["reason"] == "requested_feature_set_not_found"
    assert unavailable.payload["resolved_dependencies"]["representation"] == "sentence_embedding"
    assert tfidf.id != unavailable.id
    assert tfidf.payload["resolved_dependencies"] == {
        "representation": "tfidf_context",
        "version": "sklearn-tfidf-v1",
    }
    replayed = SemanticStateService(db_session).latest(corpus.id, artifact_id=tfidf.id)
    assert replayed is not None
    assert replayed.content_hash == tfidf.content_hash
    assert replayed.payload == tfidf.payload


def test_changed_feature_coverage_creates_a_new_manifest_identity(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    registry = FeatureDependencyRegistry(db_session)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    first = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)
    add_feature(db_session, snapshot, run, memberships[1], "a" * 64, [0.0, 1.0])
    second = commit_manifest(registry, snapshot, run, "encoder-a", "a" * 64)

    assert first.id != second.id
    assert first.content_hash != second.content_hash
    assert first.revision_ids == [memberships[0].revision_id]
    assert second.coverage_count == 2


def test_semantic_state_consumes_only_the_exact_resolved_feature_set(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    for index, membership in enumerate(memberships):
        add_feature(
            db_session,
            snapshot,
            run,
            membership,
            "a" * 64,
            [1.0, float(index % 2)],
        )
    manifest = commit_manifest(
        FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
    )

    artifact = SemanticStateService(db_session).build(
        corpus.id,
        feature_requirement=FeatureRequirement(
            feature_type="sentence_embedding", feature_set_id=manifest.id
        ),
    )

    assert artifact.payload["semantic_change"]["status"] == "unavailable"
    assert artifact.payload["semantic_change"]["reason"] == (
        "fewer_than_2_calendar_months_within_each_conversation"
    )
    assert artifact.payload["semantic_change"]["representation"] == (
        "pinned_message_embeddings_context_proxy"
    )
    assert artifact.payload["semantic_change"]["representation_role"] == (
        "contextual_message_proxy"
    )
    assert artifact.payload["semantic_change"]["occurrence_level_change"] == {
        "status": "unavailable",
        "required_contract": (
            "pinned_local_encoder_exact_token_offsets_layer_and_pooling_metadata"
        ),
        "reason": "token_occurrence_encoder_contract_not_defined",
    }
    assert artifact.payload["semantic_change"]["feature_set_id"] == manifest.id
    assert artifact.payload["resolved_dependencies"]["resolution"]["content_hash"] == (
        manifest.content_hash
    )
    dependency_identity = artifact.payload["dependency_identity"]
    assert artifact.analysis_version == "semantic-state-dynamics@0.19.0"
    assert dependency_identity["segmentation"]["run_id"]
    assert dependency_identity["segmentation"]["fingerprint"]
    assert dependency_identity["snapshot"] == {
        "id": snapshot.id,
        "manifest_hash": snapshot.manifest_hash,
    }
    assert dependency_identity["feature"]["resolution"]["producer_run_ids"] == [run.id]
    assert dependency_identity["feature"]["resolution"]["membership_hash"] == (
        manifest.membership_hash
    )
    assert dependency_identity["population"]["population_count"] == len(memberships)
    assert dependency_identity["population"]["population_hash"]
    assert dependency_identity["representation_policy"] == {
        "representation": "sentence_embedding",
        "automatic_fallback": False,
        "requested_embedding_unavailable_policy": "typed_unavailable_no_tfidf_substitution",
    }
    assert dependency_identity["randomness_policy"]["topic_baseline_random_state"] == 42
    assert dependency_identity["randomness_policy"]["topic_seed_stability"] == [11, 29, 47]


def test_committed_feature_manifest_is_immutable(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    manifest = commit_manifest(
        FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
    )
    db_session.commit()

    manifest.status = "invalidated"
    with pytest.raises(ValueError, match="FeatureSetManifest is immutable"):
        db_session.commit()
    db_session.rollback()


def test_manifest_reuses_features_from_the_completed_producer_run(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, producer_run, memberships = feature_context(db_session, tmp_path)
    add_feature(
        db_session, snapshot, producer_run, memberships[0], "a" * 64, [1.0, 0.0]
    )
    registry = FeatureDependencyRegistry(db_session)
    original = commit_manifest(registry, snapshot, producer_run, "encoder-a", "a" * 64)
    consumer_run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="cached-feature-consumer",
        status="running",
        progress=0,
        configuration={},
    )
    db_session.add(consumer_run)
    db_session.flush()

    reused = commit_manifest(registry, snapshot, consumer_run, "encoder-a", "a" * 64)

    assert reused.id == original.id
    assert reused.producer_run_ids == [producer_run.id]


def test_committed_feature_values_cannot_drift_after_hashing(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, snapshot, run, memberships = feature_context(db_session, tmp_path)
    add_feature(db_session, snapshot, run, memberships[0], "a" * 64, [1.0, 0.0])
    feature = db_session.scalar(
        select(MessageFeature).where(MessageFeature.run_id == run.id)
    )
    assert feature is not None
    commit_manifest(
        FeatureDependencyRegistry(db_session), snapshot, run, "encoder-a", "a" * 64
    )
    db_session.commit()

    feature.values = [0.0, 1.0]
    with pytest.raises(ValueError, match="MessageFeature is immutable"):
        db_session.commit()
    db_session.rollback()


def test_tfidf_request_rejects_embedding_selectors() -> None:
    with pytest.raises(ValueError, match="TF-IDF representation"):
        SemanticStateRunCreate(representation="tfidf", feature_set_id="not-applicable")

    with pytest.raises(ValueError, match="TF-IDF representation"):
        SemanticStateRunCreate(representation="tfidf", feature_run_id="not-applicable")


def test_api_specs_preserve_exact_feature_run_selectors() -> None:
    semantic_state = SemanticStateRunCreate(
        representation="sentence_embedding",
        feature_run_id="feature-run-1",
    ).feature_requirement()
    semantic_identity = SemanticIdentityRunCreate(
        feature_run_id="feature-run-2"
    ).feature_requirement()

    assert semantic_state is not None
    assert semantic_state.feature_run_id == "feature-run-1"
    assert semantic_identity is not None
    assert semantic_identity.feature_run_id == "feature-run-2"


def test_semantic_state_prediction_time_requires_explicit_timezone() -> None:
    with pytest.raises(ValueError, match="explicit timezone"):
        SemanticStateRunCreate(
            representation="tfidf",
            prediction_time=datetime(2026, 1, 1, 12, 0),
        )
