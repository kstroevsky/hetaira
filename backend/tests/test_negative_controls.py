from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    AnalyticalArtifact,
    Corpus,
    CorpusSnapshot,
    KnowledgeEvent,
    Message,
    MessageRevision,
    Participant,
    SegmentationRun,
    new_id,
    now_utc,
)
from prometheus_observatory.negative_controls import ANALYSIS_VERSION, NegativeControlService
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import PopulationManifestService, PopulationMember
from prometheus_observatory.specification_families import DEVELOPMENT, SpecificationFamilyService


def _import_corpus(db_session: Session, tmp_path: Path) -> Corpus:
    payload = {
        "id": "negative-controls",
        "name": "negative-controls",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Красный план.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Посмотри на красный план.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Синий график.",
            },
        ],
    }
    path = tmp_path / "negative-controls.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Negative controls", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "import-objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus,
        stored,
        path.name,
        "application/json",
        "telegram",
    )
    return corpus


def _completed_run(
    db_session: Session,
    snapshot: CorpusSnapshot,
    run_type: str,
    *,
    configuration: dict | None = None,
) -> AnalysisRun:
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type=run_type,
        status="completed",
        progress=1,
        configuration=configuration or {"analysis_version": f"{run_type}@fixture"},
        started_at=now_utc(),
        completed_at=now_utc(),
    )
    db_session.add(run)
    db_session.flush()
    return run


def _message(db_session: Session, external_id: str) -> tuple[Message, MessageRevision]:
    row = db_session.execute(
        select(Message, MessageRevision)
        .join(MessageRevision, MessageRevision.message_id == Message.id)
        .where(Message.external_id == external_id)
        .order_by(MessageRevision.revision_number.desc())
    ).first()
    assert row is not None
    return row


def _event_hash(label: str) -> str:
    return hashlib.sha256(label.encode()).hexdigest()


def _knowledge_control_context(
    db_session: Session,
    tmp_path: Path,
) -> tuple[Corpus, CorpusSnapshot, object, ContentAddressedStore, AnalysisRun, str, str]:
    corpus = _import_corpus(db_session, tmp_path)
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    assert snapshot is not None
    population_store = ContentAddressedStore(tmp_path / "population-objects")
    population = PopulationManifestService(
        db_session, population_store
    ).build_snapshot_messages(corpus.id, snapshot_id=snapshot.id)

    semantic_run = _completed_run(db_session, snapshot, "semantic-identity")
    segmentation = SegmentationRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        algorithm="fixture",
        configuration={},
        fingerprint=_event_hash("segmentation"),
        status="completed",
        legacy_provenance="fixture",
    )
    db_session.add(segmentation)
    db_session.flush()
    knowledge_run = _completed_run(
        db_session,
        snapshot,
        "knowledge-flow",
        configuration={
            "analysis_version": "knowledge-flow@0.2.0",
            "semantic_identity_run_id": semantic_run.id,
            "segmentation_run_id": segmentation.id,
        },
    )
    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Борис",
        )
    )
    assert boris is not None
    message2, revision2 = _message(db_session, "2")
    message3, revision3 = _message(db_session, "3")
    message4, revision4 = _message(db_session, "4")
    concept_a = {
        "scope": "CONCEPT",
        "cluster_id": "concept-a",
        "cluster_version": 1,
        "identity_level": "EXACT",
    }
    concept_b = {
        "scope": "CONCEPT",
        "cluster_id": "concept-b",
        "cluster_version": 1,
        "identity_level": "EXACT",
    }
    observed_at = datetime(2026, 1, 2, tzinfo=UTC)
    events = [
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            analysis_run_id=knowledge_run.id,
            semantic_identity_run_id=semantic_run.id,
            segmentation_run_id=segmentation.id,
            event_type="REUSED",
            subject_scope="CONCEPT_MENTION",
            subject_id=new_id(),
            identity_reference=concept_a,
            actor_id=boris.id,
            source_participant_id=None,
            recipient_id=None,
            source_message_id=message2.id,
            source_revision_id=revision2.id,
            source_start_codepoint=0,
            source_end_codepoint=7,
            decision_outcome_object_id=None,
            event_at=message2.resolved_timestamp,
            observed_at=observed_at,
            exposure_level="UNKNOWN",
            exposure_basis={"kind": "UNKNOWN_PRIOR_EXPOSURE"},
            uncertainty={},
            producer="fixture",
            review={"state": "PROVISIONAL"},
            evidence=[],
            alternatives=[],
            content_hash=_event_hash("reuse-a"),
        ),
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            analysis_run_id=knowledge_run.id,
            semantic_identity_run_id=semantic_run.id,
            segmentation_run_id=segmentation.id,
            event_type="EXPOSED",
            subject_scope="CONCEPT_MENTION",
            subject_id=new_id(),
            identity_reference=concept_a,
            actor_id=boris.id,
            source_participant_id=None,
            recipient_id=None,
            source_message_id=message3.id,
            source_revision_id=revision3.id,
            source_start_codepoint=0,
            source_end_codepoint=7,
            decision_outcome_object_id=None,
            event_at=message3.resolved_timestamp,
            observed_at=observed_at,
            exposure_level="OBSERVED",
            exposure_basis={"kind": "CONCEPT_SPECIFIC_EXPOSURE"},
            uncertainty={},
            producer="fixture",
            review={"state": "CONFIRMED"},
            evidence=[{"kind": "CONCEPT_SPECIFIC_EXPOSURE"}],
            alternatives=[],
            content_hash=_event_hash("exposure-a"),
        ),
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            analysis_run_id=knowledge_run.id,
            semantic_identity_run_id=semantic_run.id,
            segmentation_run_id=segmentation.id,
            event_type="REUSED",
            subject_scope="CONCEPT_MENTION",
            subject_id=new_id(),
            identity_reference=concept_b,
            actor_id=boris.id,
            source_participant_id=None,
            recipient_id=None,
            source_message_id=message4.id,
            source_revision_id=revision4.id,
            source_start_codepoint=0,
            source_end_codepoint=5,
            decision_outcome_object_id=None,
            event_at=message4.resolved_timestamp,
            observed_at=observed_at,
            exposure_level="UNKNOWN",
            exposure_basis={"kind": "UNKNOWN_PRIOR_EXPOSURE"},
            uncertainty={},
            producer="fixture",
            review={"state": "PROVISIONAL"},
            evidence=[],
            alternatives=[],
            content_hash=_event_hash("reuse-b"),
        ),
    ]
    db_session.add_all(events)
    db_session.commit()
    return (
        corpus,
        snapshot,
        population,
        population_store,
        knowledge_run,
        "CONCEPT:concept-a:v1",
        "CONCEPT:concept-b:v1",
    )


def test_knowledge_negative_controls_execute_on_frozen_population_and_bind_to_family(
    db_session: Session,
    tmp_path: Path,
) -> None:
    (
        corpus,
        _snapshot,
        population,
        population_store,
        knowledge_run,
        concept_a,
        concept_b,
    ) = _knowledge_control_context(db_session, tmp_path)
    service = NegativeControlService(db_session, population_store=population_store)

    temporal = service.execute(
        corpus.id,
        baseline_run_id=knowledge_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
    )
    temporal_run = db_session.get(AnalysisRun, temporal.run_id)
    assert temporal_run is not None
    assert temporal.analysis_version == ANALYSIS_VERSION
    assert temporal.payload["measurement"]["status"] == "available"
    assert temporal.payload["measurement"]["denominator"] == 1
    assert temporal.payload["measurement"]["effect_value"] == 1.0
    assert temporal.payload["control_outcome"] == "unavailable"
    assert temporal_run.configuration["negative_control"]["direction"] == "future_to_past"
    assert temporal_run.configuration["negative_control"]["source_population_hash"] == (
        population.population_hash
    )

    repeated = service.execute(
        corpus.id,
        baseline_run_id=knowledge_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
    )
    assert repeated.id == temporal.id
    assert service.artifact(corpus.id, run_id=temporal.run_id).id == temporal.id

    unrelated = service.execute(
        corpus.id,
        baseline_run_id=knowledge_run.id,
        population_manifest_id=population.id,
        control_type="unrelated_concept_uptake",
        parameters={
            "unrelated_identity_pairs": [
                {
                    "source_identity_key": concept_a,
                    "target_identity_key": concept_b,
                    "unrelatedness_basis": "predeclared fixture control pair",
                }
            ]
        },
    )
    assert unrelated.payload["measurement"]["status"] == "available"
    assert unrelated.payload["measurement"]["denominator"] == 1
    assert unrelated.payload["measurement"]["effect_value"] == 1.0
    assert unrelated.payload["measurement"]["pair_count"] == 1

    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Борис",
        )
    )
    assert boris is not None
    message4, revision4 = _message(db_session, "4")
    db_session.add(
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=knowledge_run.snapshot_id,
            analysis_run_id=knowledge_run.id,
            semantic_identity_run_id=knowledge_run.configuration["semantic_identity_run_id"],
            segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
            event_type="ACKNOWLEDGED",
            subject_scope="CONCEPT_MENTION",
            subject_id=new_id(),
            identity_reference={
                "scope": "CONCEPT",
                "cluster_id": "concept-a",
                "cluster_version": 1,
                "identity_level": "EXACT",
            },
            actor_id=boris.id,
            source_participant_id=None,
            recipient_id=None,
            source_message_id=message4.id,
            source_revision_id=revision4.id,
            source_start_codepoint=0,
            source_end_codepoint=5,
            decision_outcome_object_id=None,
            event_at=message4.resolved_timestamp,
            observed_at=datetime(2026, 1, 3, tzinfo=UTC),
            exposure_level="UNKNOWN",
            exposure_basis={"kind": "UNKNOWN_PRIOR_EXPOSURE"},
            uncertainty={},
            producer="fixture",
            review={"state": "CONFIRMED"},
            evidence=[],
            alternatives=[],
            content_hash=_event_hash("late-reviewed-event"),
        )
    )
    db_session.commit()
    refreshed = service.execute(
        corpus.id,
        baseline_run_id=knowledge_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
    )
    assert refreshed.id != temporal.id
    refreshed_run = db_session.get(AnalysisRun, refreshed.run_id)
    assert refreshed_run is not None
    assert refreshed_run.configuration["source_bindings"] != temporal_run.configuration[
        "source_bindings"
    ]

    family = SpecificationFamilyService(db_session).register_family(
        corpus.id,
        population_manifest_id=population.id,
        family_key="knowledge-flow-negative-controls",
        family_version="0.1.0",
        manifest_role=DEVELOPMENT,
        estimand="future exposure placebo rate",
        budget=1,
        dimensions={"negative_control": ["temporal_reversal"]},
        members=[
            {
                "member_id": "future-to-past",
                "analysis_run_id": temporal.run_id,
                "specification": {"control_type": "temporal_reversal"},
                "negative_control": {
                    "control_type": "temporal_reversal",
                    "claim_under_test": "exposure precedes observed uptake",
                },
            }
        ],
        selection_policy={"exploration": "predeclared_only"},
        dependence_policy={"specifications": "correlated_sensitivity_analysis"},
        negative_control_policy={"controls": "where_meaningful"},
    )
    assert family.members[0]["negative_control"]["application"]["direction"] == (
        "future_to_past"
    )


def test_unrelated_control_requires_predeclared_pairs(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _snapshot, population, store, run, _concept_a, _concept_b = (
        _knowledge_control_context(db_session, tmp_path)
    )
    with pytest.raises(ValueError, match="predeclared unrelated_identity_pairs"):
        NegativeControlService(db_session, population_store=store).execute(
            corpus.id,
            baseline_run_id=run.id,
            population_manifest_id=population.id,
            control_type="unrelated_concept_uptake",
        )


def test_unrelated_control_excludes_prior_target_uptake(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, snapshot, population, store, run, concept_a, concept_b = (
        _knowledge_control_context(db_session, tmp_path)
    )
    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Борис",
        )
    )
    assert boris is not None
    message2, revision2 = _message(db_session, "2")
    db_session.add(
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            analysis_run_id=run.id,
            semantic_identity_run_id=run.configuration["semantic_identity_run_id"],
            segmentation_run_id=run.configuration["segmentation_run_id"],
            event_type="REUSED",
            subject_scope="CONCEPT_MENTION",
            subject_id=new_id(),
            identity_reference={
                "scope": "CONCEPT",
                "cluster_id": "concept-b",
                "cluster_version": 1,
                "identity_level": "EXACT",
            },
            actor_id=boris.id,
            source_participant_id=None,
            recipient_id=None,
            source_message_id=message2.id,
            source_revision_id=revision2.id,
            source_start_codepoint=0,
            source_end_codepoint=7,
            decision_outcome_object_id=None,
            event_at=message2.resolved_timestamp,
            observed_at=datetime(2026, 1, 2, tzinfo=UTC),
            exposure_level="UNKNOWN",
            exposure_basis={"kind": "UNKNOWN_PRIOR_EXPOSURE"},
            uncertainty={},
            producer="fixture",
            review={"state": "PROVISIONAL"},
            evidence=[],
            alternatives=[],
            content_hash=_event_hash("prior-reuse-b"),
        )
    )
    db_session.commit()

    artifact = NegativeControlService(db_session, population_store=store).execute(
        corpus.id,
        baseline_run_id=run.id,
        population_manifest_id=population.id,
        control_type="unrelated_concept_uptake",
        parameters={
            "unrelated_identity_pairs": [
                {
                    "source_identity_key": concept_a,
                    "target_identity_key": concept_b,
                    "unrelatedness_basis": "predeclared fixture control pair",
                }
            ]
        },
    )
    measurement = artifact.payload["measurement"]
    assert measurement["status"] == "unavailable"
    assert measurement["denominator"] == 0
    assert measurement["prior_target_uptake_excluded_count"] == 1


def test_temporal_reversal_covers_future_exposure_predicting_past_stance(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, snapshot, population, store, knowledge_run, _concept_a, _concept_b = (
        _knowledge_control_context(db_session, tmp_path)
    )
    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Борис",
        )
    )
    assert boris is not None
    message2, _revision2 = _message(db_session, "2")
    message3, revision3 = _message(db_session, "3")
    proposition_identity = {
        "scope": "PROPOSITION",
        "cluster_id": "proposition-a",
        "cluster_version": 1,
        "identity_level": "EXACT",
    }
    exposure = KnowledgeEvent(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        analysis_run_id=knowledge_run.id,
        semantic_identity_run_id=knowledge_run.configuration["semantic_identity_run_id"],
        segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
        event_type="EXPOSED",
        subject_scope="PROPOSITION_MENTION",
        subject_id=new_id(),
        identity_reference=proposition_identity,
        actor_id=boris.id,
        source_participant_id=None,
        recipient_id=None,
        source_message_id=message3.id,
        source_revision_id=revision3.id,
        source_start_codepoint=0,
        source_end_codepoint=7,
        decision_outcome_object_id=None,
        event_at=message3.resolved_timestamp,
        observed_at=datetime(2026, 1, 2, tzinfo=UTC),
        exposure_level="OBSERVED",
        exposure_basis={"kind": "CONCEPT_SPECIFIC_EXPOSURE"},
        uncertainty={},
        producer="fixture",
        review={"state": "CONFIRMED"},
        evidence=[{"kind": "CONCEPT_SPECIFIC_EXPOSURE"}],
        alternatives=[],
        content_hash=_event_hash("proposition-exposure"),
    )
    db_session.add(exposure)
    stance_run = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": knowledge_run.configuration["semantic_identity_run_id"],
        },
    )
    stance_artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        run_id=stance_run.id,
        artifact_type="stance-trajectories",
        analysis_version="stance-trajectories@0.3.0",
        fingerprint=_event_hash("stance-artifact"),
        content_hash=_event_hash("stance-content"),
        payload={
            "stance_events": [
                {
                    "id": "stance:fixture",
                    "holder_id": boris.id,
                    "occurred_at": message2.resolved_timestamp.isoformat(),
                    "source_message_id": message2.id,
                    "position": "SUPPORT",
                    "speaker_position_eligible": True,
                    "target": {
                        "identity_reference": {
                            "cluster_id": "proposition-a",
                            "cluster_version": 1,
                            "identity_level": "EXACT",
                        }
                    },
                }
            ]
        },
        validity_report=None,
    )
    db_session.add(stance_artifact)
    db_session.commit()

    result = NegativeControlService(db_session, population_store=store).execute(
        corpus.id,
        baseline_run_id=stance_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": knowledge_run.id},
    )

    measurement = result.payload["measurement"]
    assert measurement["status"] == "available"
    assert measurement["denominator"] == 1
    assert measurement["prior_stance_count"] == 1
    assert measurement["effect_value"] == 1.0
    assert measurement["rows"][0]["prior_positions"] == ["SUPPORT"]
    run = db_session.get(AnalysisRun, result.run_id)
    assert run is not None
    assert run.configuration["source_run_identities"][0]["analysis_run_id"] == knowledge_run.id


def test_reply_controls_bind_existing_production_outputs_only_for_verified_snapshot_population(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, snapshot, population, store, _knowledge, _concept_a, _concept_b = (
        _knowledge_control_context(db_session, tmp_path)
    )
    statistical_run = _completed_run(db_session, snapshot, "statistical-synthesis")
    statistical_artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        run_id=statistical_run.id,
        artifact_type="statistical-synthesis",
        analysis_version="statistical-synthesis@0.7.0",
        fingerprint=_event_hash("statistical-artifact"),
        content_hash=_event_hash("statistical-content"),
        payload={
            "null_models": {
                "status": "available",
                "null": "opportunity-receiver-label-permutation-v1",
                "tests": [{"source_id": "a", "target_id": "b", "one_sided_p": 0.5}],
            }
        },
        validity_report=None,
    )
    network_run = _completed_run(db_session, snapshot, "network-sequence-dynamics")
    network_artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        run_id=network_run.id,
        artifact_type="network-sequence-dynamics",
        analysis_version="network-sequence-dynamics@0.11.0",
        fingerprint=_event_hash("network-artifact"),
        content_hash=_event_hash("network-content"),
        payload={
            "receiver_choice_gof": {
                "status": "available",
                "method": "opportunity-uniform-receiver-choice-gof-v1",
                "metrics": {"receiver_hhi": {"status": "available", "two_sided_p": 0.5}},
            }
        },
        validity_report=None,
    )
    db_session.add_all([statistical_artifact, network_artifact])
    db_session.commit()

    service = NegativeControlService(db_session, population_store=store)
    dyad = service.execute(
        corpus.id,
        baseline_run_id=statistical_run.id,
        population_manifest_id=population.id,
        control_type="dyad_shuffle",
    )
    assert dyad.payload["measurement"]["status"] == "available"
    assert dyad.payload["measurement"]["baseline_artifact_hash"] == (
        statistical_artifact.content_hash
    )
    dyad_run = db_session.get(AnalysisRun, dyad.run_id)
    assert dyad_run is not None
    assert dyad_run.configuration["negative_control"]["legal_block_keys"] == [
        "conversation_id"
    ]

    pseudo = service.execute(
        corpus.id,
        baseline_run_id=network_run.id,
        population_manifest_id=population.id,
        control_type="pseudo_reply_target",
    )
    assert pseudo.payload["measurement"]["status"] == "available"
    assert pseudo.payload["measurement"]["result"]["method"] == (
        "opportunity-uniform-receiver-choice-gof-v1"
    )

    first_message = db_session.scalar(select(Message).order_by(Message.resolved_timestamp))
    assert first_message is not None
    first_revision = db_session.scalar(
        select(MessageRevision)
        .where(MessageRevision.message_id == first_message.id)
        .order_by(MessageRevision.revision_number.desc())
    )
    assert first_revision is not None
    subset = PopulationManifestService(db_session, store).commit(
        snapshot_id=snapshot.id,
        selector="negative-control-test-subset",
        selector_version="negative-control-test-subset@0.1.0",
        members=[
            PopulationMember(
                object_type="message_revision",
                object_id=first_message.id,
                revision_id=first_revision.id,
                conversation_id=first_message.conversation_id,
            )
        ],
        exclusions=[],
    )
    db_session.commit()
    with pytest.raises(ValueError, match="complete snapshot-message population"):
        service.execute(
            corpus.id,
            baseline_run_id=statistical_run.id,
            population_manifest_id=subset.id,
            control_type="dyad_shuffle",
        )
    with pytest.raises(ValueError, match="complete snapshot-message population"):
        service.execute(
            corpus.id,
            baseline_run_id=_knowledge.id,
            population_manifest_id=subset.id,
            control_type="temporal_reversal",
        )


def test_missing_topic_and_timing_estimators_remain_explicitly_unavailable(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, snapshot, population, store, _knowledge, _concept_a, _concept_b = (
        _knowledge_control_context(db_session, tmp_path)
    )
    semantic = _completed_run(db_session, snapshot, "semantic-state-dynamics")
    network = _completed_run(db_session, snapshot, "network-sequence-dynamics")
    db_session.commit()
    service = NegativeControlService(db_session, population_store=store)

    topic = service.execute(
        corpus.id,
        baseline_run_id=semantic.id,
        population_manifest_id=population.id,
        control_type="topic_shuffle",
        parameters={"legal_block_keys": ["conversation_id"]},
    )
    assert topic.payload["measurement"] == {
        "status": "unavailable",
        "reason": "pinned_per_message_topic_control_contract_not_defined",
        "required_contract": (
            "versioned per-message topic assignments plus a frozen legal-block shuffle policy"
        ),
        "execution_mode": "withheld_instead_of_weak_fallback",
    }

    timing = service.execute(
        corpus.id,
        baseline_run_id=network.id,
        population_manifest_id=population.id,
        control_type="time_reversed_point_process",
    )
    assert timing.payload["measurement"]["status"] == "unavailable"
    assert timing.payload["measurement"]["reason"] == (
        "fitted_point_process_timing_model_not_available"
    )
    assert timing.payload["control_outcome"] == "unavailable"
