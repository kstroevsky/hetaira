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
    PropositionCluster,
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


def test_stance_temporal_reversal_excludes_incompatible_revised_cluster_version(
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
    identity_run_id = knowledge_run.configuration["semantic_identity_run_id"]

    cluster_v1 = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="prop-key-rev-test",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("cluster-v1"),
    )
    db_session.add(cluster_v1)
    db_session.flush()

    stance_run = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": identity_run_id,
        },
    )
    stance_artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        run_id=stance_run.id,
        artifact_type="stance-trajectories",
        analysis_version="stance-trajectories@0.3.0",
        fingerprint=_event_hash("stance-artifact-v1"),
        content_hash=_event_hash("stance-content-v1"),
        payload={
            "stance_events": [
                {
                    "id": "stance:fixture:v1",
                    "holder_id": boris.id,
                    "occurred_at": message2.resolved_timestamp.isoformat(),
                    "source_message_id": message2.id,
                    "position": "SUPPORT",
                    "speaker_position_eligible": True,
                    "target": {
                        "identity_reference": {
                            "cluster_id": cluster_v1.id,
                            "cluster_version": 1,
                            "identity_level": "EXACT_IDENTITY",
                        }
                    },
                }
            ]
        },
        validity_report=None,
    )
    db_session.add(stance_artifact)
    db_session.flush()

    # Revise cluster_v1 -> cluster_v2 under the SAME semantic_identity_run_id
    cluster_v2 = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="prop-key-rev-test",
        version=2,
        predecessor_ids=[cluster_v1.id],
        decision_type="REVISE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("cluster-v2"),
    )
    db_session.add(cluster_v2)
    db_session.flush()

    # Record exposure referencing revised cluster_v2 while stance artifact remains frozen on v1
    exposure_v2 = KnowledgeEvent(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        analysis_run_id=knowledge_run.id,
        semantic_identity_run_id=identity_run_id,
        segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
        event_type="EXPOSED",
        subject_scope="PROPOSITION_MENTION",
        subject_id=new_id(),
        identity_reference={
            "scope": "PROPOSITION",
            "cluster_id": cluster_v2.id,
            "cluster_version": 2,
            "identity_level": "EXACT_IDENTITY",
        },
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
        content_hash=_event_hash("proposition-exposure-v2"),
    )
    db_session.add(exposure_v2)
    db_session.commit()

    result = NegativeControlService(db_session, population_store=store).execute(
        corpus.id,
        baseline_run_id=stance_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": knowledge_run.id},
    )
    measurement = result.payload["measurement"]
    assert measurement["status"] == "unavailable"
    assert measurement["reason"] == "incompatible_identity_versions_between_stance_and_exposure"
    assert measurement["denominator"] == 0
    assert measurement["effect_value"] is None
    assert measurement["unmatched_identity_version_count"] == 1
    assert measurement["unmatched_identity_version_exclusions"][0]["reason"] == (
        "stance_artifact_targets_different_cluster_version"
    )


def test_stance_temporal_reversal_preserves_legitimate_zero_effect_on_compatible_cluster(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, snapshot, population, store, knowledge_run, _concept_a, _concept_b = (
        _knowledge_control_context(db_session, tmp_path)
    )
    anna = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Анна",
        )
    )
    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Борис",
        )
    )
    assert anna is not None and boris is not None
    message2, _revision2 = _message(db_session, "2")
    message3, revision3 = _message(db_session, "3")
    identity_run_id = knowledge_run.configuration["semantic_identity_run_id"]

    cluster_v1 = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="prop-key-compatible",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("cluster-compat-v1"),
    )
    db_session.add(cluster_v1)
    db_session.flush()

    stance_run = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": identity_run_id,
        },
    )
    # Stance artifact targets cluster_v1 (for Anna only); Boris has no prior stance on cluster_v1
    stance_artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        run_id=stance_run.id,
        artifact_type="stance-trajectories",
        analysis_version="stance-trajectories@0.3.0",
        fingerprint=_event_hash("stance-artifact-compat-v1"),
        content_hash=_event_hash("stance-content-compat-v1"),
        payload={
            "stance_events": [
                {
                    "id": "stance:compat:anna",
                    "holder_id": anna.id,
                    "occurred_at": message2.resolved_timestamp.isoformat(),
                    "source_message_id": message2.id,
                    "position": "SUPPORT",
                    "speaker_position_eligible": True,
                    "target": {
                        "identity_reference": {
                            "cluster_id": cluster_v1.id,
                            "cluster_version": 1,
                            "identity_level": "EXACT_IDENTITY",
                        }
                    },
                }
            ]
        },
        validity_report=None,
    )
    db_session.add(stance_artifact)
    exposure_boris = KnowledgeEvent(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        analysis_run_id=knowledge_run.id,
        semantic_identity_run_id=identity_run_id,
        segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
        event_type="EXPOSED",
        subject_scope="PROPOSITION_MENTION",
        subject_id=new_id(),
        identity_reference={
            "scope": "PROPOSITION",
            "cluster_id": cluster_v1.id,
            "cluster_version": 1,
            "identity_level": "EXACT_IDENTITY",
        },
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
        content_hash=_event_hash("proposition-exposure-compat-boris"),
    )
    db_session.add(exposure_boris)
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
    assert measurement["prior_stance_count"] == 0
    assert measurement["effect_value"] == 0.0
    assert measurement["unmatched_identity_version_count"] == 0


def test_stance_temporal_reversal_ignores_epistemic_events_and_blocks_merge_and_multihop_split(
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
    identity_run_id = knowledge_run.configuration["semantic_identity_run_id"]

    # 1. Epistemic-only artifact MUST NOT count epistemic_events as prior stances!
    cluster_ep = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="prop-key-epistemic-only",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("cluster-ep"),
    )
    db_session.add(cluster_ep)
    db_session.flush()
    stance_ep = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": identity_run_id,
        },
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=stance_ep.id,
            artifact_type="stance-trajectories",
            analysis_version="stance-trajectories@0.3.0",
            fingerprint=_event_hash("stance-ep-only"),
            content_hash=_event_hash("stance-ep-only-content"),
            payload={
                "stance_events": [],
                "epistemic_events": [
                    {
                        "id": "epistemic:fixture:1",
                        "holder_id": boris.id,
                        "occurred_at": message2.resolved_timestamp.isoformat(),
                        "source_message_id": message2.id,
                        "speaker_position_eligible": True,
                        "target": {
                            "identity_reference": {
                                "cluster_id": cluster_ep.id,
                                "cluster_version": 1,
                                "identity_level": "EXACT_IDENTITY",
                            }
                        },
                    }
                ],
            },
            validity_report=None,
        )
    )
    db_session.add(
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            analysis_run_id=knowledge_run.id,
            semantic_identity_run_id=identity_run_id,
            segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
            event_type="EXPOSED",
            subject_scope="PROPOSITION_MENTION",
            subject_id=new_id(),
            identity_reference={
                "scope": "PROPOSITION",
                "cluster_id": cluster_ep.id,
                "cluster_version": 1,
                "identity_level": "EXACT_IDENTITY",
            },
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
            content_hash=_event_hash("exp-ep-only"),
        )
    )
    db_session.commit()

    ep_res = NegativeControlService(db_session, population_store=store).execute(
        corpus.id,
        baseline_run_id=stance_ep.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": knowledge_run.id},
    )
    assert ep_res.payload["measurement"]["status"] == "available"
    assert ep_res.payload["measurement"]["prior_stance_count"] == 0
    assert ep_res.payload["measurement"]["effect_value"] == 0.0

    # 2. Reverse MERGE (exposure on c_red, stance on c_merged) & 2-hop SPLIT->REVISE
    c_red = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-red",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-red"),
    )
    c_blue = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-blue",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-blue"),
    )
    db_session.add_all([c_red, c_blue])
    db_session.flush()
    c_merged = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-merged-new",
        version=1,
        predecessor_ids=[c_red.id, c_blue.id],
        decision_type="MERGE",
        identity_level="REVIEWED_SEMANTIC_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-merged"),
    )
    c_split = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-split-new",
        version=1,
        predecessor_ids=[c_merged.id],
        decision_type="SPLIT",
        identity_level="REVIEWED_SEMANTIC_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-split"),
    )
    db_session.add_all([c_merged, c_split])
    db_session.flush()
    c_split_v2 = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-split-new",
        version=2,
        predecessor_ids=[c_split.id],
        decision_type="REVISE",
        identity_level="REVIEWED_SEMANTIC_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-split-v2"),
    )
    db_session.add(c_split_v2)
    db_session.flush()

    kr_lineage = _completed_run(
        db_session,
        snapshot,
        "knowledge-flow",
        configuration={
            "analysis_version": "knowledge-flow@0.3.0",
            "semantic_identity_run_id": identity_run_id,
            "segmentation_run_id": knowledge_run.configuration["segmentation_run_id"],
        },
    )
    for tag, cl in (("rev-merge", c_red), ("two-hop", c_split_v2)):
        db_session.add(
            KnowledgeEvent(
                id=new_id(),
                corpus_id=corpus.id,
                snapshot_id=snapshot.id,
                analysis_run_id=kr_lineage.id,
                semantic_identity_run_id=identity_run_id,
                segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
                event_type="EXPOSED",
                subject_scope="PROPOSITION_MENTION",
                subject_id=new_id(),
                identity_reference={
                    "scope": "PROPOSITION",
                    "cluster_id": cl.id,
                    "cluster_version": cl.version,
                    "identity_level": cl.identity_level,
                },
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
                content_hash=_event_hash(f"exp-{tag}"),
            )
        )
    stance_merged = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": identity_run_id,
        },
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=stance_merged.id,
            artifact_type="stance-trajectories",
            analysis_version="stance-trajectories@0.3.0",
            fingerprint=_event_hash("stance-merged"),
            content_hash=_event_hash("stance-merged-content"),
            payload={
                "stance_events": [
                    {
                        "id": "stance:merged:1",
                        "holder_id": boris.id,
                        "occurred_at": message2.resolved_timestamp.isoformat(),
                        "source_message_id": message2.id,
                        "position": "SUPPORT",
                        "speaker_position_eligible": True,
                        "target": {
                            "identity_reference": {
                                "cluster_id": c_merged.id,
                                "cluster_version": 1,
                                "identity_level": "REVIEWED_SEMANTIC_IDENTITY",
                            }
                        },
                    }
                ]
            },
            validity_report=None,
        )
    )
    db_session.commit()

    lineage_res = NegativeControlService(db_session, population_store=store).execute(
        corpus.id,
        baseline_run_id=stance_merged.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": kr_lineage.id},
    )
    lm = lineage_res.payload["measurement"]
    assert lm["status"] == "unavailable"
    assert lm["reason"] == "incompatible_identity_versions_between_stance_and_exposure"
    assert lm["denominator"] == 0
    assert lm["unmatched_identity_version_count"] == 2

    # 3. Cluster superseded before stance_cutoff whose successor has zero stance/epistemic events
    c_orig = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-superseded-orig",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-superseded-orig"),
    )
    db_session.add(c_orig)
    db_session.flush()
    c_rev = PropositionCluster(
        id=new_id(),
        run_id=identity_run_id,
        cluster_key="key-superseded-orig",
        version=2,
        predecessor_ids=[c_orig.id],
        decision_type="REVISE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="RECORDED",
        content_hash=_event_hash("c-superseded-rev"),
    )
    db_session.add(c_rev)
    db_session.flush()
    kr_sup = _completed_run(
        db_session,
        snapshot,
        "knowledge-flow",
        configuration={
            "analysis_version": "knowledge-flow@0.3.0",
            "semantic_identity_run_id": identity_run_id,
            "segmentation_run_id": knowledge_run.configuration["segmentation_run_id"],
        },
    )
    db_session.add(
        KnowledgeEvent(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            analysis_run_id=kr_sup.id,
            semantic_identity_run_id=identity_run_id,
            segmentation_run_id=knowledge_run.configuration["segmentation_run_id"],
            event_type="EXPOSED",
            subject_scope="PROPOSITION_MENTION",
            subject_id=new_id(),
            identity_reference={
                "scope": "PROPOSITION",
                "cluster_id": c_orig.id,
                "cluster_version": 1,
                "identity_level": "EXACT_IDENTITY",
            },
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
            content_hash=_event_hash("exp-superseded-orig"),
        )
    )
    stance_empty = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": identity_run_id,
        },
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=stance_empty.id,
            artifact_type="stance-trajectories",
            analysis_version="stance-trajectories@0.3.0",
            fingerprint=_event_hash("stance-empty"),
            content_hash=_event_hash("stance-empty-content"),
            payload={"stance_events": [], "epistemic_events": []},
            validity_report=None,
        )
    )
    db_session.commit()

    sup_res = NegativeControlService(db_session, population_store=store).execute(
        corpus.id,
        baseline_run_id=stance_empty.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": kr_sup.id},
    )
    sm = sup_res.payload["measurement"]
    assert sm["status"] == "unavailable"
    assert sm["reason"] == "incompatible_identity_versions_between_stance_and_exposure"
    assert sm["unmatched_identity_version_count"] == 1
    assert sm["unmatched_identity_version_exclusions"][0]["reason"] == (
        "exposure_cluster_version_superseded_before_stance_freeze"
    )


def test_negative_control_freezes_outcome_state_and_exposes_diagnostic_temporal_scope(
    db_session: Session,
    tmp_path: Path,
) -> None:
    from prometheus_observatory.models import (
        OutcomeEvent,
        OutcomeObject,
        SegmentationEpisode,
    )
    from prometheus_observatory.segmentation import SnapshotSegmentationService

    corpus, snapshot, population, store, knowledge_run, _boris_id, _concept_a_id = (
        _knowledge_control_context(db_session, tmp_path)
    )
    real_seg = SnapshotSegmentationService(db_session).build(snapshot.id)
    seg_episode = db_session.scalar(
        select(SegmentationEpisode).where(SegmentationEpisode.segmentation_run_id == real_seg.id)
    )
    assert seg_episode is not None
    seg_run_id = real_seg.id
    sem_run_id = knowledge_run.configuration["semantic_identity_run_id"]
    msg2, rev2 = _message(db_session, "2")
    outcome_run = _completed_run(
        db_session,
        snapshot,
        "outcome-events",
        configuration={
            "analysis_version": "outcome-events@0.2.0",
            "segmentation_run_id": seg_run_id,
            "semantic_identity_run_id": sem_run_id,
        },
    )
    obj = OutcomeObject(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        discovery_run_id=outcome_run.id,
        semantic_identity_run_id=sem_run_id,
        segmentation_run_id=seg_run_id,
        episode_id=seg_episode.id,
        object_type="DECISION",
        source_message_id=msg2.id,
        source_revision_id=rev2.id,
        source_annotation_id=None,
        source_start_codepoint=0,
        source_end_codepoint=len(rev2.text),
        exact_text=rev2.text,
        exact_text_hash=_event_hash(rev2.text),
        endpoint={"status": "AVAILABLE", "kind": "PROPOSITION"},
        producer="fixture",
        discovery_basis="HUMAN_DECLARED_OUTCOME",
        record_status="HUMAN_DECLARED",
        review={"state": "CONFIRMED", "reviewer": "r1"},
        evidence=[],
        alternatives=[],
        content_hash=_event_hash("decision-obj-1"),
    )
    db_session.add(obj)
    db_session.flush()
    db_session.add(
        OutcomeEvent(
            id=new_id(),
            outcome_object_id=obj.id,
            episode_id=seg_episode.id,
            sequence=1,
            status="reached",
            observation_state="OBSERVED",
            occurred_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
            observed_at=datetime(2026, 1, 2, 10, 0, tzinfo=UTC),
            source_message_id=msg2.id,
            source_revision_id=rev2.id,
            actor_id=None,
            endpoint={"status": "AVAILABLE"},
            producer="fixture",
            review={"state": "CONFIRMED", "reviewer": "r1"},
            evidence=[],
            alternatives=[],
            content_hash=_event_hash("decision-ev-1"),
        )
    )
    # Pin outcome_run_id onto a knowledge-flow run sharing the same events
    pinned_kf = _completed_run(
        db_session,
        snapshot,
        "knowledge-flow",
        configuration={
            **knowledge_run.configuration,
            "outcome_run_id": outcome_run.id,
        },
    )
    for ev in db_session.scalars(
        select(KnowledgeEvent).where(KnowledgeEvent.analysis_run_id == knowledge_run.id)
    ).all():
        db_session.add(
            KnowledgeEvent(
                id=new_id(),
                corpus_id=ev.corpus_id,
                snapshot_id=ev.snapshot_id,
                analysis_run_id=pinned_kf.id,
                semantic_identity_run_id=ev.semantic_identity_run_id,
                segmentation_run_id=ev.segmentation_run_id,
                event_type=ev.event_type,
                subject_scope=ev.subject_scope,
                subject_id=ev.subject_id,
                identity_reference=ev.identity_reference,
                actor_id=ev.actor_id,
                source_participant_id=ev.source_participant_id,
                recipient_id=ev.recipient_id,
                source_message_id=ev.source_message_id,
                source_revision_id=ev.source_revision_id,
                source_start_codepoint=ev.source_start_codepoint,
                source_end_codepoint=ev.source_end_codepoint,
                decision_outcome_object_id=ev.decision_outcome_object_id,
                event_at=ev.event_at,
                observed_at=ev.observed_at,
                exposure_level=ev.exposure_level,
                exposure_basis=ev.exposure_basis,
                uncertainty=ev.uncertainty,
                producer=ev.producer,
                review=ev.review,
                evidence=ev.evidence,
                alternatives=ev.alternatives,
                content_hash=_event_hash(f"pinned-{ev.id}"),
            )
        )
    db_session.commit()

    service = NegativeControlService(db_session, population_store=store)
    first = service.execute(
        corpus.id,
        baseline_run_id=pinned_kf.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
    )
    assert first.payload["consumption_manifest"]["schema"] == (
        "hetaira.negative-control-consumption.v1"
    )
    dep_types = {
        b["dependency_type"] for b in first.payload["consumption_manifest"]["source_bindings"]
    }
    assert {"knowledge_event_set", "outcome_state_set"} <= dep_types
    scope = first.payload["temporal_scope"]
    assert scope["mode"] == "DIAGNOSTIC_NEGATIVE_CONTROL"
    assert scope["control_type"] == "temporal_reversal"
    assert scope["diagnostic_transformation"] == "future_exposure_tested_against_prior_state"
    assert scope["availability_status"] == "KNOWN"
    assert scope["predictive_eligible"] is False

    # Mutating pinned outcome state yields a new artifact while preserving the original frozen one
    # and propagates the newer OutcomeEvent observed_at into temporal_scope.available_at
    original_hash = first.content_hash
    db_session.add(
        OutcomeEvent(
            id=new_id(),
            outcome_object_id=obj.id,
            episode_id=seg_episode.id,
            sequence=2,
            status="reversed",
            observation_state="OBSERVED",
            occurred_at=datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
            observed_at=datetime(2029, 1, 1, 11, 0, tzinfo=UTC),
            source_message_id=None,
            source_revision_id=None,
            actor_id=None,
            endpoint={"status": "AVAILABLE"},
            producer="fixture",
            review={"state": "CONFIRMED", "reviewer": "r2"},
            evidence=[{"kind": "human_review_note", "text": "reversed"}],
            alternatives=[],
            content_hash=_event_hash("decision-ev-2"),
        )
    )
    db_session.commit()

    second = service.execute(
        corpus.id,
        baseline_run_id=pinned_kf.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
    )
    assert second.id != first.id
    assert second.fingerprint != first.fingerprint
    assert second.payload["consumption_manifest"]["content_hash"] != (
        first.payload["consumption_manifest"]["content_hash"]
    )
    assert second.payload["temporal_scope"]["available_at"] == "2029-01-01T11:00:00+00:00"
    reloaded_first = db_session.get(AnalyticalArtifact, first.id)
    assert reloaded_first is not None
    assert reloaded_first.content_hash == original_hash

    # Stance temporal reversal binds PropositionCluster lineage so later cluster merges bust cache
    c1 = PropositionCluster(
        id=new_id(),
        run_id=sem_run_id,
        cluster_key="lineage-key-1",
        version=1,
        predecessor_ids=[],
        decision_type="CREATE",
        identity_level="EXACT_IDENTITY",
        identity_key_version="proposition-exact-identity@0.2.0",
        status="ACTIVE",
        content_hash=_event_hash("nc-c1"),
    )
    db_session.add(c1)
    db_session.flush()
    stance_run = _completed_run(
        db_session,
        snapshot,
        "stance-trajectories",
        configuration={
            "analysis_version": "stance-trajectories@0.3.0",
            "semantic_identity_run_id": sem_run_id,
        },
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=stance_run.id,
            artifact_type="stance-trajectories",
            analysis_version="stance-trajectories@0.3.0",
            fingerprint=_event_hash("nc-stance-lineage"),
            content_hash=_event_hash("nc-stance-lineage-content"),
            payload={
                "stance_events": [],
                "epistemic_events": [],
                "temporal_scope": {
                    "availability_status": "KNOWN",
                    "available_at": "2026-01-01T10:00:00+00:00",
                },
            },
            validity_report=None,
        )
    )
    db_session.commit()
    st_first = service.execute(
        corpus.id,
        baseline_run_id=stance_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": knowledge_run.id},
    )
    st_dep_types = {
        b["dependency_type"] for b in st_first.payload["consumption_manifest"]["source_bindings"]
    }
    assert "proposition_cluster_lineage" in st_dep_types
    db_session.add(
        PropositionCluster(
            id=new_id(),
            run_id=sem_run_id,
            cluster_key="lineage-key-1",
            version=2,
            predecessor_ids=[c1.id],
            decision_type="MERGE",
            identity_level="REVIEWED_SEMANTIC_IDENTITY",
            identity_key_version="proposition-exact-identity@0.2.0",
            status="ACTIVE",
            content_hash=_event_hash("nc-c1-v2"),
        )
    )
    db_session.commit()
    st_second = service.execute(
        corpus.id,
        baseline_run_id=stance_run.id,
        population_manifest_id=population.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": knowledge_run.id},
    )
    assert st_second.id != st_first.id
    assert st_second.fingerprint != st_first.fingerprint

    # Baseline artifact with UNKNOWN temporal_scope must NOT get false KNOWN from run.completed_at
    stat_run = _completed_run(
        db_session,
        snapshot,
        "statistical-synthesis",
        configuration={"analysis_version": "statistical-synthesis@0.2.0"},
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=stat_run.id,
            artifact_type="statistical-synthesis",
            analysis_version="statistical-synthesis@0.2.0",
            fingerprint=_event_hash("nc-stat-unknown"),
            content_hash=_event_hash("nc-stat-unknown-content"),
            payload={
                "temporal_scope": {
                    "availability_status": "UNKNOWN",
                    "available_at": None,
                    "unknown_reasons": ["upstream_model_availability_unknown"],
                },
                "null_models": {
                    "status": "unavailable",
                    "reason": "fixture_unknown_scope",
                },
            },
            validity_report=None,
        )
    )
    db_session.commit()
    stat_control = service.execute(
        corpus.id,
        baseline_run_id=stat_run.id,
        population_manifest_id=population.id,
        control_type="dyad_shuffle",
        parameters={"legal_block_keys": ["conversation_id", "sender_id"]},
    )
    assert stat_control.payload["temporal_scope"]["availability_status"] == "UNKNOWN"
    assert stat_control.payload["temporal_scope"]["available_at"] is None
    assert (
        stat_control.payload["temporal_scope"]["source_availability"][0]["availability_status"]
        == "UNKNOWN"
    )

    # Unknown source edit availability propagates UNKNOWN into diagnostic scope & source list
    wa_corpus = Corpus(name="WhatsApp nc", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(wa_corpus)
    db_session.commit()
    wa_path = tmp_path / "whatsapp-nc.txt"
    wa_path.write_text("[01/01/2026, 09:00] Anna: Красный план.\n", encoding="utf-8")
    with wa_path.open("rb") as source:
        wa_stored = ContentAddressedStore(tmp_path / "wa-nc-import").put_stream(source)
    ImportService(db_session).import_object(
        wa_corpus, wa_stored, wa_path.name, "text/plain", "whatsapp"
    )
    wa_snap = db_session.scalar(
        select(CorpusSnapshot).where(CorpusSnapshot.corpus_id == wa_corpus.id)
    )
    assert wa_snap is not None
    wa_pop = PopulationManifestService(db_session, store).build_snapshot_messages(
        wa_corpus.id, snapshot_id=wa_snap.id
    )
    wa_kf = _completed_run(db_session, wa_snap, "knowledge-flow")
    wa_artifact = service.execute(
        wa_corpus.id,
        baseline_run_id=wa_kf.id,
        population_manifest_id=wa_pop.id,
        control_type="temporal_reversal",
    )
    assert wa_artifact.payload["temporal_scope"]["availability_status"] == "UNKNOWN"
    assert (
        wa_artifact.payload["temporal_scope"]["source_availability"][0]["availability_status"]
        == "UNKNOWN"
    )
    assert wa_artifact.payload["temporal_scope"]["predictive_eligible"] is False
    assert (
        "source_revision_availability_unknown"
        in wa_artifact.validity_report["unavailable_reasons"]
    )

    # Foreign-corpus outcome_run_id on knowledge-flow must be rejected cleanly
    wa_kf_foreign = _completed_run(
        db_session,
        wa_snap,
        "knowledge-flow",
        configuration={"outcome_run_id": outcome_run.id},
    )
    with pytest.raises(ValueError, match="does not belong to the knowledge-flow snapshot"):
        service.execute(
            wa_corpus.id,
            baseline_run_id=wa_kf_foreign.id,
            population_manifest_id=wa_pop.id,
            control_type="temporal_reversal",
        )

    # Foreign-corpus semantic_identity_run_id shared by stance + knowledge runs must be rejected
    wa_kf_foreign_id = _completed_run(
        db_session,
        wa_snap,
        "knowledge-flow",
        configuration={"semantic_identity_run_id": sem_run_id},
    )
    wa_stance_foreign_id = _completed_run(
        db_session,
        wa_snap,
        "stance-trajectories",
        configuration={"semantic_identity_run_id": sem_run_id},
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=wa_corpus.id,
            snapshot_id=wa_snap.id,
            run_id=wa_stance_foreign_id.id,
            artifact_type="stance-trajectories",
            analysis_version="stance-trajectories@0.3.0",
            fingerprint=_event_hash("wa-stance-foreign-id"),
            content_hash=_event_hash("wa-stance-foreign-id-content"),
            payload={"stance_events": [], "epistemic_events": []},
            validity_report=None,
        )
    )
    db_session.commit()
    with pytest.raises(ValueError, match="does not belong to the stance/exposure snapshot"):
        service.execute(
            wa_corpus.id,
            baseline_run_id=wa_stance_foreign_id.id,
            population_manifest_id=wa_pop.id,
            control_type="temporal_reversal",
            parameters={"exposure_run_id": wa_kf_foreign_id.id},
        )

    # Stale KNOWN stance artifact on UNKNOWN WhatsApp snapshot must report UNKNOWN in source list
    wa_sem_run = _completed_run(db_session, wa_snap, "semantic-identity")
    wa_kf_local = _completed_run(
        db_session,
        wa_snap,
        "knowledge-flow",
        configuration={"semantic_identity_run_id": wa_sem_run.id},
    )
    wa_stance_local = _completed_run(
        db_session,
        wa_snap,
        "stance-trajectories",
        configuration={"semantic_identity_run_id": wa_sem_run.id},
    )
    db_session.add(
        AnalyticalArtifact(
            id=new_id(),
            corpus_id=wa_corpus.id,
            snapshot_id=wa_snap.id,
            run_id=wa_stance_local.id,
            artifact_type="stance-trajectories",
            analysis_version="stance-trajectories@0.3.0",
            fingerprint=_event_hash("wa-stance-stale-known"),
            content_hash=_event_hash("wa-stance-stale-known-content"),
            payload={
                "stance_events": [],
                "epistemic_events": [],
                "temporal_scope": {
                    "availability_status": "KNOWN",
                    "available_at": "2026-01-01T10:00:00+00:00",
                },
            },
            validity_report=None,
        )
    )
    db_session.commit()
    wa_stance_ctrl = service.execute(
        wa_corpus.id,
        baseline_run_id=wa_stance_local.id,
        population_manifest_id=wa_pop.id,
        control_type="temporal_reversal",
        parameters={"exposure_run_id": wa_kf_local.id},
    )
    assert wa_stance_ctrl.payload["temporal_scope"]["availability_status"] == "UNKNOWN"
    assert (
        wa_stance_ctrl.payload["temporal_scope"]["source_availability"][0]["availability_status"]
        == "UNKNOWN"
    )
