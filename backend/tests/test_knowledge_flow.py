from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.config import get_settings
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.knowledge_flow import KnowledgeFlowService
from prometheus_observatory.main import app
from prometheus_observatory.models import (
    AnalysisRun,
    ConceptMention,
    Corpus,
    KnowledgeEvent,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    Span,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.outcomes import OutcomeService
from prometheus_observatory.schemas import KnowledgeEventCreate, KnowledgeFlowRunCreate
from prometheus_observatory.semantic_identity import SemanticIdentityService


def _import_payload(
    db_session: Session,
    tmp_path: Path,
    messages: list[dict[str, object]],
    *,
    name: str,
) -> Corpus:
    get_settings().object_store = tmp_path / "analysis-objects"
    payload = {"id": name, "name": name, "messages": messages}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus,
        stored,
        path.name,
        "application/json",
        "telegram",
    )
    return corpus


def _knowledge_fixture(
    db_session: Session,
    tmp_path: Path,
) -> tuple[Corpus, SemanticIdentityService, KnowledgeFlowService, str, str]:
    corpus = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T08:59:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "text": "Доброе утро.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 2,
                "text": "Понял.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 5,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "text": "Продолжаем.",
            },
            {
                "id": 6,
                "type": "message",
                "date": "2026-01-01T09:04:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 7,
                "type": "message",
                "date": "2026-01-01T09:05:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 8,
                "type": "message",
                "date": "2026-01-01T09:06:00+00:00",
                "from": "Дмитрий",
                "from_id": "dmitry",
                "text": "Красный план нужен сегодня.",
            },
        ],
        name="knowledge-flow-fixture",
    )
    identity_service = SemanticIdentityService(db_session)
    identity_run = identity_service.create(corpus.id)
    service = KnowledgeFlowService(db_session)
    run = service.create(corpus.id, semantic_identity_run_id=identity_run.id)
    return corpus, identity_service, service, identity_run.id, run.id


def _participant(db_session: Session, corpus_id: str, display_name: str) -> Participant:
    participant = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id,
            Participant.display_name == display_name,
        )
    )
    assert participant is not None
    return participant


def _revision(db_session: Session, external_id: str) -> MessageRevision:
    revision = db_session.scalar(
        select(MessageRevision)
        .join(Message, Message.id == MessageRevision.message_id)
        .where(Message.external_id == external_id)
        .order_by(MessageRevision.revision_number.desc())
    )
    assert revision is not None
    return revision


def _proposition(db_session: Session, revision_id: str) -> PropositionMention:
    proposition = db_session.scalar(
        select(PropositionMention)
        .join(Span, Span.id == PropositionMention.span_id)
        .where(Span.revision_id == revision_id)
        .order_by(PropositionMention.created_at)
    )
    assert proposition is not None
    return proposition


def _knowledge_event(payload: dict, event_type: str) -> dict:
    return next(
        item
        for item in payload["events"]
        if item["event_type"] == event_type
    )


def test_knowledge_flow_request_contract_requires_complete_source_spans_and_zoned_time() -> None:
    assert KnowledgeFlowRunCreate().outcome_run_id is None

    with pytest.raises(ValueError, match="explicit timezone"):
        KnowledgeEventCreate(
            run_id="run-1",
            event_type="REUSED",
            subject_scope="PROPOSITION_MENTION",
            subject_id="subject-1",
            reviewer="reviewer-a",
            event_at=datetime(2026, 1, 1, 9, 0),
        )
    with pytest.raises(ValueError, match="supplied together"):
        KnowledgeEventCreate(
            run_id="run-1",
            event_type="REUSED",
            subject_scope="PROPOSITION_MENTION",
            subject_id="subject-1",
            reviewer="reviewer-a",
            source_revision_id="revision-1",
            source_start_codepoint=0,
        )
    with pytest.raises(ValueError, match="require source_revision_id"):
        KnowledgeEventCreate(
            run_id="run-1",
            event_type="REUSED",
            subject_scope="PROPOSITION_MENTION",
            subject_id="subject-1",
            reviewer="reviewer-a",
            source_start_codepoint=0,
            source_end_codepoint=5,
        )


def test_reply_interaction_is_not_concept_exposure_and_reuse_can_remain_unknown(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    payload = service.payload(corpus.id, run_id=run_id)
    run = db_session.get(AnalysisRun, run_id)

    assert run is not None
    assert run.configuration["resource_preflight"]["execution_class"] == "SMALL-N RESEARCH"
    assert any(item["event_type"] == "INTRODUCED" for item in payload["events"])
    assert any(item["event_type"] == "REUSED" for item in payload["events"])
    assert not any(item["event_type"] == "EXPOSED" for item in payload["events"])
    assert all(
        item["exposure_level"] == "UNKNOWN"
        for item in payload["events"]
        if item["event_type"] == "REUSED"
    )

    reply = next(
        item
        for item in payload["exposure_evidence"]
        if item["basis"] == "SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY"
    )
    assert reply["exposure_level"] == "OBSERVED"
    assert reply["concept_exposure_level"] == "UNKNOWN"
    assert reply["concept_read_status"] == "UNKNOWN"
    assert reply["creates_exposed_event"] is False
    assert reply["read_receipt_claim"] is False
    assert reply["endorsement_claim"] is False

    reused = _knowledge_event(payload, "REUSED")
    alternative_kinds = {item["kind"] for item in reused["alternatives"]}
    assert "POSSIBLE_PRIOR_SOURCE" in alternative_kinds
    assert "INDEPENDENT_REINVENTION" in alternative_kinds
    assert "UNOBSERVED_EXTERNAL_SOURCE" in alternative_kinds
    assert reused["measurement_uncertainty"]["validity_state"] == "PROVISIONAL"
    assert reused["measurement_uncertainty"]["endpoint_state"] == "ALTERNATIVE_SET"
    assert reused["measurement_uncertainty"]["score_semantics"] == (
        "rule_evidence_not_probability"
    )
    assert reused["probability_status"]["status"] == "unavailable"
    assert reused["sampling_eligibility"]["status"] == "unavailable"

    dmitry = _participant(db_session, corpus.id, "Дмитрий")
    assert not any(
        item["participant_id"] == dmitry.id
        and item["identity_reference"] == reused["identity_reference"]
        for item in payload["exposure_evidence"]
    )


def test_observed_concept_exposure_requires_concept_specific_evidence(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    subject = _knowledge_event(service.payload(corpus.id, run_id=run_id), "REUSED")
    actor = _participant(db_session, corpus.id, "Борис")

    with pytest.raises(ValueError, match="concept-specific exposure evidence"):
        service.create_manual_event(
            corpus.id,
            run_id=run_id,
            event_type="EXPOSED",
            subject_scope=subject["subject_scope"],
            subject_id=subject["subject_id"],
            reviewer="reviewer-a",
            actor_id=actor.id,
            exposure_level="OBSERVED",
            evidence=[{"kind": "SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY"}],
        )

    exposed = service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="EXPOSED",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-a",
        actor_id=actor.id,
        exposure_level="OBSERVED",
        evidence=[
            {
                "kind": "CONCEPT_SPECIFIC_EXPOSURE",
                "basis": "human_reviewed_source_evidence",
            }
        ],
    )
    assert exposed.event_type == "EXPOSED"
    assert exposed.exposure_level == "OBSERVED"


def test_acknowledgment_does_not_create_endorsement(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    payload = service.payload(corpus.id, run_id=run_id)
    subject = _knowledge_event(payload, "REUSED")
    actor = _participant(db_session, corpus.id, "Борис")

    with pytest.raises(ValueError, match="explicit acknowledgment evidence"):
        service.create_manual_event(
            corpus.id,
            run_id=run_id,
            event_type="ACKNOWLEDGED",
            subject_scope=subject["subject_scope"],
            subject_id=subject["subject_id"],
            reviewer="reviewer-a",
            actor_id=actor.id,
        )

    event = service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="ACKNOWLEDGED",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-a",
        actor_id=actor.id,
        evidence=[{"kind": "EXPLICIT_ACKNOWLEDGMENT", "message_id": subject["source_message_id"]}],
    )
    assert event.event_type == "ACKNOWLEDGED"
    assert any(item["kind"] == "EXACT_SOURCE_SPAN" for item in event.evidence)

    refreshed = service.payload(corpus.id, run_id=run_id)
    stored = next(item for item in refreshed["events"] if item["id"] == event.id)
    assert stored["measurement_uncertainty"]["validity_state"] == "REVIEWED"
    assert stored["measurement_uncertainty"]["endpoint_state"] == "RESOLVED"
    assert stored["measurement_uncertainty"]["score_semantics"] == (
        "human_confirmation_not_probability"
    )
    assert stored["probability_status"]["status"] == "unavailable"
    assert not any(
        item["event_type"] == "ENDORSED" and item["actor_id"] == actor.id
        for item in refreshed["events"]
    )

    with pytest.raises(ValueError, match="explicit endorsement evidence"):
        service.create_manual_event(
            corpus.id,
            run_id=run_id,
            event_type="ENDORSED",
            subject_scope=subject["subject_scope"],
            subject_id=subject["subject_id"],
            reviewer="reviewer-a",
            actor_id=actor.id,
        )


def test_transmission_requires_source_recipient_attribution_not_temporal_order(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    subject = _knowledge_event(service.payload(corpus.id, run_id=run_id), "REUSED")
    anna = _participant(db_session, corpus.id, "Анна")
    boris = _participant(db_session, corpus.id, "Борис")

    with pytest.raises(ValueError, match="attribution evidence"):
        service.create_manual_event(
            corpus.id,
            run_id=run_id,
            event_type="TRANSMITTED",
            subject_scope=subject["subject_scope"],
            subject_id=subject["subject_id"],
            reviewer="reviewer-a",
            source_participant_id=anna.id,
            recipient_id=boris.id,
            evidence=[{"kind": "TEMPORAL_ORDER_ONLY"}],
        )

    transmitted = service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="TRANSMITTED",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-a",
        source_participant_id=anna.id,
        recipient_id=boris.id,
        evidence=[
            {
                "kind": "TRANSMISSION_ATTRIBUTION",
                "source_participant_id": anna.id,
                "recipient_id": boris.id,
                "basis": "human_reviewed_explicit_attribution",
            }
        ],
    )
    assert transmitted.source_participant_id == anna.id
    assert transmitted.recipient_id == boris.id


def test_introduced_is_window_scoped_and_preserves_origin_alternatives(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    introduced = _knowledge_event(service.payload(corpus.id, run_id=run_id), "INTRODUCED")

    assert introduced["uncertainty"]["origin_scope"] == "FIRST_OBSERVED_IN_SELECTED_WINDOW"
    assert introduced["uncertainty"]["global_intellectual_origin"] == "NOT_ESTABLISHED"
    kinds = {item["kind"] for item in introduced["alternatives"]}
    assert "INDEPENDENT_REINVENTION" in kinds
    assert "UNOBSERVED_EXTERNAL_SOURCE" in kinds
    assert "PRIOR_HISTORY" in kinds


def test_reviewed_introduction_judgments_do_not_duplicate_population_anchors(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    baseline = service.payload(corpus.id, run_id=run_id)
    introduced = _knowledge_event(baseline, "INTRODUCED")
    identity_reference = introduced["identity_reference"]
    baseline_summaries = [
        item
        for item in baseline["uptake_summaries"]
        if item["identity_reference"] == identity_reference
    ]
    baseline_exposure_count = sum(
        item["identity_reference"] == identity_reference
        for item in baseline["exposure_evidence"]
    )
    assert baseline["analysis_version"] == "knowledge-flow@0.3.0"
    assert len(baseline_summaries) == 1

    confirmed = service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="INTRODUCED",
        subject_scope=introduced["subject_scope"],
        subject_id=introduced["subject_id"],
        reviewer="reviewer-confirmed",
        review_state="CONFIRMED",
        actor_id=introduced["actor_id"],
    )
    rejected = service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="INTRODUCED",
        subject_scope=introduced["subject_scope"],
        subject_id=introduced["subject_id"],
        reviewer="reviewer-rejected",
        review_state="REJECTED",
        actor_id=introduced["actor_id"],
    )

    with pytest.raises(ValueError, match="first observed mention"):
        service.create_manual_event(
            corpus.id,
            run_id=run_id,
            event_type="INTRODUCED",
            subject_scope=introduced["subject_scope"],
            subject_id=introduced["subject_id"],
            reviewer="reviewer-late",
            actor_id=introduced["actor_id"],
            event_at=service._aware(introduced["event_at"]) + timedelta(seconds=1),
        )

    refreshed = service.payload(corpus.id, run_id=run_id)
    matching_summaries = [
        item
        for item in refreshed["uptake_summaries"]
        if item["identity_reference"] == identity_reference
    ]
    assert len(matching_summaries) == 1
    assert matching_summaries[0]["introduced_event_id"] == introduced["id"]
    assert (
        sum(
            item["identity_reference"] == identity_reference
            for item in refreshed["exposure_evidence"]
        )
        == baseline_exposure_count
    )
    review_rows = {
        item["id"]: item["review"]["state"]
        for item in refreshed["events"]
        if item["id"] in {confirmed.id, rejected.id}
    }
    assert review_rows == {confirmed.id: "CONFIRMED", rejected.id: "REJECTED"}


def test_reuse_preserves_multiple_competing_prior_sources(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    payload = service.payload(corpus.id, run_id=run_id)
    source_candidates = [
        [
            alternative
            for alternative in event["alternatives"]
            if alternative["kind"] == "POSSIBLE_PRIOR_SOURCE"
        ]
        for event in payload["events"]
        if event["event_type"] == "REUSED"
    ]

    richest = max(source_candidates, key=len)
    assert len(richest) >= 2
    assert len({item["message_id"] for item in richest}) == len(richest)
    assert all(item.get("revision_id") for item in richest)


def test_uptake_denominators_separate_exposure_strata_and_repeat_use(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    payload = service.payload(corpus.id, run_id=run_id)
    summary = next(
        item
        for item in payload["uptake_summaries"]
        if any(stratum["first_uptake"] for stratum in item["strata"])
    )
    strata = {item["exposure_level"]: item for item in summary["strata"]}

    assert set(strata) == {"OBSERVED", "LIKELY", "POTENTIAL", "UNKNOWN"}
    assert strata["UNKNOWN"]["first_uptake"] >= 1
    assert strata["UNKNOWN"]["repeat_uptake"] >= 1
    assert strata["OBSERVED"]["denominator"] == 0
    assert summary["observation_horizon"]["basis"] == "PINNED_OPPORTUNITY_OBSERVATION_PROFILE"
    assert summary["observation_horizon"]["observation_window_id"] is not None
    observation_profiles = payload["dependencies"]["observation_coverage"]["profiles"]
    pinned_profile = next(iter(observation_profiles.values()))
    assert summary["observation_horizon"]["observation_profile_id"] == pinned_profile[
        "profile_id"
    ]
    assert summary["observation_horizon"]["observation_profile_hash"] == pinned_profile[
        "profile_hash"
    ]
    assert summary["observation_horizon"]["observation_window_hash"] == pinned_profile[
        "observation_window_hash"
    ]
    assert summary["censoring"]["policy"] == "pinned ObservationWindow.censor_at"
    assert summary["censoring"]["censor_basis"] == pinned_profile["censor_basis"]
    assert summary["censoring"]["prior_history_status"] == pinned_profile[
        "prior_history_status"
    ]
    assert summary["introducing_actor_excluded"] is True
    assert "actor×concept" in summary["population_definition"]


def test_uptake_population_excludes_prior_source_actor_and_post_censor_reuse(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    payload = service.payload(corpus.id, run_id=run_id)
    subject = _knowledge_event(payload, "REUSED")
    summary = next(
        item
        for item in payload["uptake_summaries"]
        if item["identity_reference"] == subject["identity_reference"]
    )
    baseline_denominator = sum(item["denominator"] for item in summary["strata"])
    baseline_first_uptake = sum(item["first_uptake"] for item in summary["strata"])
    introduced = next(
        item for item in payload["events"] if item["id"] == summary["introduced_event_id"]
    )
    assert introduced["actor_id"] is not None

    service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="REUSED",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-source",
        actor_id=introduced["actor_id"],
        source_revision_id=subject["source_revision_id"],
        source_start_codepoint=subject["source_start_codepoint"],
        source_end_codepoint=subject["source_end_codepoint"],
        event_at=datetime(2026, 1, 1, 9, 3, 30, tzinfo=UTC),
    )
    after_introducer = service.payload(corpus.id, run_id=run_id)
    source_summary = next(
        item
        for item in after_introducer["uptake_summaries"]
        if item["identity_reference"] == subject["identity_reference"]
    )
    assert sum(item["denominator"] for item in source_summary["strata"]) == baseline_denominator
    assert sum(item["first_uptake"] for item in source_summary["strata"]) == baseline_first_uptake

    dmitry = _participant(db_session, corpus.id, "Дмитрий")
    service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="REUSED",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-prior",
        actor_id=dmitry.id,
        source_revision_id=subject["source_revision_id"],
        source_start_codepoint=subject["source_start_codepoint"],
        source_end_codepoint=subject["source_end_codepoint"],
        event_at=datetime(2026, 1, 1, 8, 59, 30, tzinfo=UTC),
    )
    carla = _participant(db_session, corpus.id, "Карла")
    service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="REUSED",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-censor",
        actor_id=carla.id,
        source_revision_id=subject["source_revision_id"],
        source_start_codepoint=subject["source_start_codepoint"],
        source_end_codepoint=subject["source_end_codepoint"],
        event_at=datetime(2030, 1, 1, tzinfo=UTC),
    )

    refreshed = service.payload(corpus.id, run_id=run_id)
    summary = next(
        item
        for item in refreshed["uptake_summaries"]
        if item["identity_reference"] == subject["identity_reference"]
    )
    assert summary["prior_uptake_excluded_actor_count"] >= 1
    assert summary["introducing_actor_excluded"] is True
    assert summary["censoring"]["post_censor_reuse_excluded"] >= 1


def test_decision_incorporation_requires_reached_unreversed_pinned_decision_and_span(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity_service, service, identity_run_id, first_run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    first_run = service._knowledge_run(corpus.id, first_run_id)
    identity_run = db_session.get(type(first_run), identity_run_id)
    assert identity_run is not None

    outcome_service = OutcomeService(db_session)
    outcome_run = outcome_service.create(
        corpus.id,
        segmentation_run_id=str(first_run.configuration["segmentation_run_id"]),
        foundation_run_id=str(identity_run.configuration["foundation_run_id"]),
        semantic_identity_run_id=identity_run_id,
    )
    decision_revision = _revision(db_session, "6")
    proposition = _proposition(db_session, decision_revision.id)
    decision = outcome_service.create_manual_object(
        corpus.id,
        run_id=outcome_run.id,
        object_type="DECISION",
        source_revision_id=decision_revision.id,
        start_codepoint=0,
        end_codepoint=len(decision_revision.text),
        initial_status="reached",
        reviewer="reviewer-a",
        proposition_id=proposition.id,
        occurred_at=datetime(2026, 1, 1, 9, 4, tzinfo=UTC),
    )
    pinned_run = service.create(
        corpus.id,
        segmentation_run_id=str(first_run.configuration["segmentation_run_id"]),
        semantic_identity_run_id=identity_run_id,
        outcome_run_id=outcome_run.id,
    )
    subject = _knowledge_event(service.payload(corpus.id, run_id=pinned_run.id), "REUSED")

    with pytest.raises(ValueError, match="supporting uptake span"):
        service.create_manual_event(
            corpus.id,
            run_id=pinned_run.id,
            event_type="INCORPORATED_INTO_DECISION",
            subject_scope=subject["subject_scope"],
            subject_id=subject["subject_id"],
            reviewer="reviewer-a",
            decision_outcome_object_id=decision.id,
            event_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
        )

    outcome_service.append_event(
        decision.id,
        status="reversed",
        reviewer="reviewer-b",
        occurred_at=datetime(2026, 1, 1, 9, 4, 30, tzinfo=UTC),
        evidence=[{"kind": "human_review_note", "text": "decision was reversed"}],
    )
    with pytest.raises(ValueError, match="not reversed"):
        service.create_manual_event(
            corpus.id,
            run_id=pinned_run.id,
            event_type="INCORPORATED_INTO_DECISION",
            subject_scope=subject["subject_scope"],
            subject_id=subject["subject_id"],
            reviewer="reviewer-a",
            decision_outcome_object_id=decision.id,
            source_revision_id=subject["source_revision_id"],
            source_start_codepoint=subject["source_start_codepoint"],
            source_end_codepoint=subject["source_end_codepoint"],
            event_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
        )

    second_decision = outcome_service.create_manual_object(
        corpus.id,
        run_id=outcome_run.id,
        object_type="DECISION",
        source_revision_id=decision_revision.id,
        start_codepoint=0,
        end_codepoint=len(decision_revision.text),
        initial_status="reached",
        reviewer="reviewer-c",
        proposition_id=proposition.id,
        occurred_at=datetime(2026, 1, 1, 9, 4, tzinfo=UTC),
    )
    incorporated = service.create_manual_event(
        corpus.id,
        run_id=pinned_run.id,
        event_type="INCORPORATED_INTO_DECISION",
        subject_scope=subject["subject_scope"],
        subject_id=subject["subject_id"],
        reviewer="reviewer-c",
        decision_outcome_object_id=second_decision.id,
        source_revision_id=subject["source_revision_id"],
        source_start_codepoint=subject["source_start_codepoint"],
        source_end_codepoint=subject["source_end_codepoint"],
        event_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
    )
    assert incorporated.decision_outcome_object_id == second_decision.id
    support = next(
        item for item in incorporated.evidence if item["kind"] == "DECISION_INCORPORATION_SUPPORT"
    )
    assert support["outcome_object_id"] == second_decision.id
    assert support["uptake_event_id"]


def test_knowledge_event_is_immutable(db_session: Session, tmp_path: Path) -> None:
    _corpus, _identity, _service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    event = db_session.scalar(
        select(KnowledgeEvent).where(KnowledgeEvent.analysis_run_id == run_id)
    )
    assert event is not None
    event.exposure_level = "OBSERVED"
    with pytest.raises(ValueError, match="KnowledgeEvent is immutable"):
        db_session.commit()
    db_session.rollback()

    concept = db_session.scalar(select(ConceptMention))
    assert concept is not None


def test_old_knowledge_run_replays_pinned_identity_after_cluster_revision(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, identity_service, service, identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    first_payload = service.payload(corpus.id, run_id=run_id)
    reused = next(
        item
        for item in first_payload["events"]
        if item["event_type"] == "REUSED"
        and item["subject_scope"] == "PROPOSITION_MENTION"
    )
    reference = reused["identity_reference"]
    identity_payload = identity_service.payload(corpus.id, run_id=identity_run_id)
    cluster = next(
        item
        for item in identity_payload["proposition_clusters"]
        if item["id"] == reference["cluster_id"]
    )
    proposition_ids = [item["proposition_id"] for item in cluster["members"]]
    identity_service.append_proposition_cluster_version(
        run_id=identity_run_id,
        predecessor_ids=[cluster["id"]],
        proposition_ids=proposition_ids,
        decision_type="REVISE",
        identity_level=reference["identity_level"],
        membership_basis={
            item["proposition_id"]: (
                item["membership_basis"],
                item["exact_identity_key"],
                item["review_id"],
            )
            for item in cluster["members"]
        },
    )
    db_session.commit()

    replayed = service.payload(corpus.id, run_id=run_id)
    replayed_reuse = next(item for item in replayed["events"] if item["id"] == reused["id"])
    assert replayed_reuse["identity_reference"] == reference

    new_run = service.create(
        corpus.id,
        segmentation_run_id=first_payload["dependencies"]["segmentation_run_id"],
        semantic_identity_run_id=identity_run_id,
    )
    assert new_run.id != run_id
    refreshed = service.payload(corpus.id, run_id=new_run.id)
    refreshed_reuse = next(
        item
        for item in refreshed["events"]
        if item["event_type"] == "REUSED"
        and item["subject_scope"] == "PROPOSITION_MENTION"
        and item["subject_id"] == reused["subject_id"]
    )
    assert refreshed_reuse["identity_reference"]["cluster_version"] == (
        reference["cluster_version"] + 1
    )
    assert first_payload["dependencies"]["semantic_identity_state_hash"] != refreshed[
        "dependencies"
    ]["semantic_identity_state_hash"]


def test_later_snapshot_reply_does_not_leak_into_older_knowledge_run_exposure(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity_service, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    before = service.payload(corpus.id, run_id=run_id)
    before_exposure_count = len(before["exposure_evidence"])
    before_summary = next(
        item
        for item in before["uptake_summaries"]
        if item["identity_reference"]["scope"] == "PROPOSITION"
    )
    before_unknown = next(
        row for row in before_summary["strata"] if row["exposure_level"] == "UNKNOWN"
    )

    # Import a later snapshot S2 adding a brand-new participant's Jan 2 reply to old message #2
    s2_messages = [
        {
            "id": 1,
            "type": "message",
            "date": "2026-01-01T08:59:00+00:00",
            "from": "Карла",
            "from_id": "carla",
            "text": "Доброе утро.",
        },
        {
            "id": 2,
            "type": "message",
            "date": "2026-01-01T09:00:00+00:00",
            "from": "Анна",
            "from_id": "anna",
            "text": "Красный план нужен сегодня.",
        },
        {
            "id": 3,
            "type": "message",
            "date": "2026-01-01T09:01:00+00:00",
            "from": "Борис",
            "from_id": "boris",
            "reply_to_message_id": 2,
            "text": "Понял.",
        },
        {
            "id": 4,
            "type": "message",
            "date": "2026-01-01T09:02:00+00:00",
            "from": "Борис",
            "from_id": "boris",
            "text": "Красный план нужен сегодня.",
        },
        {
            "id": 5,
            "type": "message",
            "date": "2026-01-01T09:03:00+00:00",
            "from": "Карла",
            "from_id": "carla",
            "text": "Продолжаем.",
        },
        {
            "id": 6,
            "type": "message",
            "date": "2026-01-01T09:04:00+00:00",
            "from": "Борис",
            "from_id": "boris",
            "text": "Красный план нужен сегодня.",
        },
        {
            "id": 7,
            "type": "message",
            "date": "2026-01-01T09:05:00+00:00",
            "from": "Карла",
            "from_id": "carla",
            "text": "Красный план нужен сегодня.",
        },
        {
            "id": 8,
            "type": "message",
            "date": "2026-01-01T09:06:00+00:00",
            "from": "Дмитрий",
            "from_id": "dmitry",
            "text": "Красный план нужен сегодня.",
        },
        {
            "id": 9,
            "type": "message",
            "date": "2026-01-02T10:00:00+00:00",
            "from": "Елена",
            "from_id": "elena",
            "reply_to_message_id": 2,
            "text": "Увидела это сообщение на следующий день.",
        },
    ]
    s2_path = tmp_path / "knowledge-flow-fixture-s2.json"
    s2_path.write_text(
        json.dumps(
            {
                "id": "knowledge-flow-fixture",
                "name": "knowledge-flow-fixture",
                "messages": s2_messages,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with s2_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus,
        stored,
        s2_path.name,
        "application/json",
        "telegram",
    )

    after = service.payload(corpus.id, run_id=run_id)
    after_summary = next(
        item
        for item in after["uptake_summaries"]
        if item["identity_reference"]["scope"] == "PROPOSITION"
    )
    after_unknown = next(
        row for row in after_summary["strata"] if row["exposure_level"] == "UNKNOWN"
    )
    assert len(after["exposure_evidence"]) == before_exposure_count
    assert after_unknown == before_unknown


def test_manual_confirmation_on_existing_reused_span_does_not_inflate_repeat_uptake(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, _identity_service, service, _identity_run_id, run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    before = service.payload(corpus.id, run_id=run_id)
    reused = next(
        item
        for item in before["events"]
        if item["event_type"] == "REUSED"
        and item["subject_scope"] == "PROPOSITION_MENTION"
    )
    before_summary = next(
        item
        for item in before["uptake_summaries"]
        if item["identity_reference"]["scope"] == "PROPOSITION"
    )
    before_strata = {
        row["exposure_level"]: (row["denominator"], row["first_uptake"], row["repeat_uptake"])
        for row in before_summary["strata"]
    }

    service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="REUSED",
        subject_scope="PROPOSITION_MENTION",
        subject_id=reused["subject_id"],
        actor_id=reused["actor_id"],
        source_revision_id=reused["source_revision_id"],
        source_start_codepoint=reused["source_start_codepoint"],
        source_end_codepoint=reused["source_end_codepoint"],
        reviewer="reviewer-a",
        review_state="CONFIRMED",
        evidence=[{"kind": "human_review_note", "text": "confirmed existing reuse span"}],
    )

    after = service.payload(corpus.id, run_id=run_id)
    after_summary = next(
        item
        for item in after["uptake_summaries"]
        if item["identity_reference"]["scope"] == "PROPOSITION"
    )
    after_strata = {
        row["exposure_level"]: (row["denominator"], row["first_uptake"], row["repeat_uptake"])
        for row in after_summary["strata"]
    }
    assert after_strata == before_strata

    # Rejecting an existing deterministic REUSED span suppresses that provisional uptake
    service.create_manual_event(
        corpus.id,
        run_id=run_id,
        event_type="REUSED",
        subject_scope="PROPOSITION_MENTION",
        subject_id=reused["subject_id"],
        actor_id=reused["actor_id"],
        source_revision_id=reused["source_revision_id"],
        source_start_codepoint=reused["source_start_codepoint"],
        source_end_codepoint=reused["source_end_codepoint"],
        reviewer="reviewer-b",
        review_state="REJECTED",
        evidence=[{"kind": "human_review_note", "text": "false positive deterministic reuse"}],
    )
    rejected_after = service.payload(corpus.id, run_id=run_id)
    rejected_summary = next(
        item
        for item in rejected_after["uptake_summaries"]
        if item["identity_reference"]["scope"] == "PROPOSITION"
    )
    rejected_unknown = next(
        row for row in rejected_summary["strata"] if row["exposure_level"] == "UNKNOWN"
    )
    before_unknown = next(
        row for row in before_summary["strata"] if row["exposure_level"] == "UNKNOWN"
    )
    assert (
        rejected_unknown["first_uptake"] + rejected_unknown["repeat_uptake"]
        < before_unknown["first_uptake"] + before_unknown["repeat_uptake"]
    )


def test_list_knowledge_flow_runs_enforces_corpus_isolation_and_404(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus_a, _id_svc, _kf_svc, _id_run, run_a_id = _knowledge_fixture(db_session, tmp_path)
    corpus_b = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 301,
                "type": "message",
                "date": "2026-01-04T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Синий план готов сегодня.",
            },
            {
                "id": 302,
                "type": "message",
                "date": "2026-01-04T09:05:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Синий план готов сегодня.",
            },
        ],
        name="knowledge-corpus-b",
    )
    id_b = SemanticIdentityService(db_session).create(corpus_b.id)
    run_b = KnowledgeFlowService(db_session).create(
        corpus_b.id,
        semantic_identity_run_id=id_b.id,
    )

    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)
    try:
        resp_a = client.get(f"/api/corpora/{corpus_a.id}/knowledge-flow/runs")
        assert resp_a.status_code == 200
        assert [row["id"] for row in resp_a.json()] == [run_a_id]

        resp_b = client.get(f"/api/corpora/{corpus_b.id}/knowledge-flow/runs")
        assert resp_b.status_code == 200
        assert [row["id"] for row in resp_b.json()] == [run_b.id]

        assert client.get("/api/corpora/missing-corpus/knowledge-flow/runs").status_code == 404
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_knowledge_flow_ignores_superseded_concept_cluster_after_split(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, identity_service, kf_service, identity_run_id, _run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    concept_payload = identity_service.payload(corpus.id, run_id=identity_run_id)
    concept_cand = next(
        (
            c
            for c in concept_payload["candidate_pairs"]
            if c["source_scope"] == "CONCEPT_MENTION"
            and c["target_scope"] == "CONCEPT_MENTION"
        ),
        None,
    )
    if concept_cand is None:
        pytest.skip("fixture produced no concept candidate pairs")
    identity_service.review_candidate(
        concept_cand["id"],
        reviewer="reviewer-a",
        decision="CONFIRMED",
        relation_type="SEMANTICALLY_EQUIVALENT",
    )
    merged_payload = identity_service.payload(corpus.id, run_id=identity_run_id)
    merged_cluster = next(
        c
        for c in merged_payload["concept_clusters"]
        if c["is_active"]
        and {m["mention_id"] for m in c["members"]}
        >= {concept_cand["source_id"], concept_cand["target_id"]}
    )
    identity_service.split_concept_cluster(
        corpus.id,
        merged_cluster["id"],
        reviewer="reviewer-a",
        rationale="split concept cluster before knowledge-flow run",
    )

    new_kf = kf_service.create(corpus.id, semantic_identity_run_id=identity_run_id)
    refreshed = kf_service.payload(corpus.id, run_id=new_kf.id)
    used_concept_cluster_ids = {
        ev["identity_reference"].get("cluster_id")
        for ev in refreshed["events"]
        if ev["subject_scope"] == "CONCEPT_MENTION"
    }
    assert merged_cluster["id"] not in used_concept_cluster_ids


def test_knowledge_consumption_manifest_decision_reversal_and_availability(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, identity_service, kf_service, identity_run_id, _initial_run_id = _knowledge_fixture(
        db_session, tmp_path
    )
    outcome_service = OutcomeService(db_session)
    outcome_run = outcome_service.create(corpus.id, semantic_identity_run_id=identity_run_id)
    kf_run = kf_service.create(
        corpus.id,
        semantic_identity_run_id=identity_run_id,
        outcome_run_id=outcome_run.id,
    )
    before = kf_service.payload(corpus.id, run_id=kf_run.id)

    assert before["consumption_manifest"]["schema"] == "hetaira.knowledge-consumption.v1"
    assert before["consumption_manifest"]["outcome_run_id"] == outcome_run.id
    assert before["consumption_manifest"]["outcome_consumption_hash"] is not None
    assert before["temporal_scope"]["availability_status"] == "KNOWN"
    assert before["temporal_scope"]["predictive_eligible"] is False
    assert before["events"]
    assert all(ev["availability"]["availability_status"] == "KNOWN" for ev in before["events"])

    # Exposure evidence distinguishes retrospective future-bracket proxy from native reply
    for row in before["exposure_evidence"]:
        assert row["predictive_eligible"] is False
        if row["basis"] == "ACTIVE_EPISODE_PARTICIPATION_BRACKETS_SOURCE":
            assert row["retrospective_proxy_uses_future_bracket"] is True
            assert row["temporal_scope_basis"] == "FULL_EPISODE_RETROSPECTIVE_BRACKET"
        elif row["basis"] == "SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY":
            assert row["retrospective_proxy_uses_future_bracket"] is False
            assert row["temporal_scope_basis"] == "SOURCE_NATIVE_REPLY_INTERACTION"

    # Build Decision -> INCORPORATED_INTO_DECISION -> subsequent reversal
    reuse_event = next(
        ev
        for ev in before["events"]
        if ev["event_type"] == "REUSED" and ev["subject_scope"] == "PROPOSITION_MENTION"
    )
    decision = outcome_service.create_manual_object(
        corpus.id,
        run_id=outcome_run.id,
        object_type="DECISION",
        source_revision_id=reuse_event["source_revision_id"],
        start_codepoint=reuse_event["source_start_codepoint"],
        end_codepoint=reuse_event["source_end_codepoint"],
        initial_status="reached",
        reviewer="reviewer-close05",
        proposition_id=reuse_event["subject_id"],
        occurred_at=datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
    )
    kf_service.create_manual_event(
        corpus.id,
        run_id=kf_run.id,
        event_type="INCORPORATED_INTO_DECISION",
        subject_scope=reuse_event["subject_scope"],
        subject_id=reuse_event["subject_id"],
        reviewer="reviewer-close05",
        source_revision_id=reuse_event["source_revision_id"],
        source_start_codepoint=reuse_event["source_start_codepoint"],
        source_end_codepoint=reuse_event["source_end_codepoint"],
        decision_outcome_object_id=decision.id,
        event_at=datetime(2026, 1, 1, 11, 30, tzinfo=UTC),
    )
    incorporated = kf_service.payload(corpus.id, run_id=kf_run.id)
    bindings_before = incorporated["consumption_manifest"]["decision_incorporation_bindings"]
    assert len(bindings_before) == 1
    assert bindings_before[0]["decision_at_incorporation"]["status"] == "reached"
    assert bindings_before[0]["supporting_uptake_event_id"] == reuse_event["id"]
    assert bindings_before[0]["decision_current_state"]["decision_currently_reversed"] is False
    hash_before_reversal = incorporated["consumption_manifest"]["content_hash"]

    # Reverse decision later: event-time state stays reached while current state discloses reversal
    outcome_service.append_event(
        decision.id,
        status="reversed",
        reviewer="reviewer-close05",
        occurred_at=datetime(2026, 1, 1, 13, 0, tzinfo=UTC),
        evidence=[{"kind": "human_review_note", "text": "decision reversed later"}],
    )
    after_reversal = kf_service.payload(corpus.id, run_id=kf_run.id)
    assert after_reversal["consumption_manifest"]["content_hash"] != hash_before_reversal
    assert (
        after_reversal["consumption_manifest"]["outcome_consumption_hash"]
        != incorporated["consumption_manifest"]["outcome_consumption_hash"]
    )
    binding_after = after_reversal["consumption_manifest"]["decision_incorporation_bindings"][0]
    assert binding_after["decision_at_incorporation"]["status"] == "reached"
    assert binding_after["decision_current_state"]["status"] == "reversed"
    assert binding_after["decision_current_state"]["reversal_status"] == "REVERSED"
    assert binding_after["decision_current_state"]["decision_currently_reversed"] is True
    assert binding_after["decision_current_state"]["reversed_after_incorporation"] is True

    # Tied latest confirmed decision statuses (reached vs reversed) disclose CONFLICTED, not False
    outcome_service.append_event(
        decision.id,
        status="reached",
        reviewer="reviewer-tie",
        occurred_at=datetime(2026, 1, 1, 13, 0, tzinfo=UTC),
        evidence=[{"kind": "human_review_note", "text": "tied competing confirmation"}],
    )
    after_tie = kf_service.payload(corpus.id, run_id=kf_run.id)
    binding_tie = after_tie["consumption_manifest"]["decision_incorporation_bindings"][0]
    assert binding_tie["decision_current_state"]["state"] == "CONFLICTED"
    assert binding_tie["decision_current_state"]["reversal_status"] == "CONFLICTED"
    assert binding_tie["decision_current_state"]["decision_currently_reversed"] is None
    assert binding_tie["decision_current_state"]["reversed_after_incorporation"] is None

    # External/missing uptake_event_id must report legacy_provenance_unknown=True
    from prometheus_observatory.models import AnalysisRun, KnowledgeEvent, new_id

    inc_row = db_session.scalar(
        select(KnowledgeEvent).where(
            KnowledgeEvent.analysis_run_id == kf_run.id,
            KnowledgeEvent.event_type == "INCORPORATED_INTO_DECISION",
        )
    )
    assert inc_row is not None
    orphan_inc_id = new_id()
    db_session.add(
        KnowledgeEvent(
            id=orphan_inc_id,
            corpus_id=inc_row.corpus_id,
            snapshot_id=inc_row.snapshot_id,
            analysis_run_id=inc_row.analysis_run_id,
            semantic_identity_run_id=inc_row.semantic_identity_run_id,
            segmentation_run_id=inc_row.segmentation_run_id,
            event_type="INCORPORATED_INTO_DECISION",
            subject_scope=inc_row.subject_scope,
            subject_id=inc_row.subject_id,
            identity_reference=inc_row.identity_reference,
            actor_id=inc_row.actor_id,
            source_participant_id=None,
            recipient_id=None,
            source_message_id=inc_row.source_message_id,
            source_revision_id=inc_row.source_revision_id,
            source_start_codepoint=inc_row.source_start_codepoint,
            source_end_codepoint=inc_row.source_end_codepoint,
            decision_outcome_object_id=inc_row.decision_outcome_object_id,
            event_at=datetime(2026, 1, 1, 11, 35, tzinfo=UTC),
            observed_at=inc_row.observed_at,
            exposure_level=inc_row.exposure_level,
            exposure_basis=inc_row.exposure_basis,
            uncertainty=inc_row.uncertainty,
            producer="legacy-fixture",
            review={"state": "CONFIRMED", "reviewer": "legacy"},
            evidence=[
                {
                    "kind": "DECISION_INCORPORATION_SUPPORT",
                    "uptake_event_id": "missing-uptake-id",
                }
            ],
            alternatives=[],
            content_hash="e" * 64,
        )
    )
    db_session.commit()
    missing_uptake_payload = kf_service.payload(corpus.id, run_id=kf_run.id)
    missing_binding = next(
        b
        for b in missing_uptake_payload["consumption_manifest"]["decision_incorporation_bindings"]
        if b["knowledge_event_id"] == orphan_inc_id
    )
    assert missing_binding["supporting_uptake_content_hash"] is None
    assert missing_binding["legacy_provenance_unknown"] is True

    # Unconsumed post-run semantic-identity DISPUTED review must NOT drift completed kf scope
    id_payload = identity_service.payload(corpus.id, run_id=identity_run_id)
    if id_payload["candidate_pairs"]:
        scope_before_review = missing_uptake_payload["temporal_scope"]["available_at"]
        identity_service.review_candidate(
            id_payload["candidate_pairs"][0]["id"],
            reviewer="post-run-kf-reviewer",
            decision="DISPUTED",
        )
        after_unconsumed = kf_service.payload(corpus.id, run_id=kf_run.id)
        assert after_unconsumed["temporal_scope"]["available_at"] == scope_before_review

    # Unknown source edit availability (WhatsApp) propagates UNKNOWN into temporal_scope & validity
    wa_corpus = Corpus(name="WhatsApp knowledge", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(wa_corpus)
    db_session.commit()
    wa_path = tmp_path / "whatsapp-kf.txt"
    wa_path.write_text(
        "[01/01/2026, 09:00] Anna: Красный план готов.\n"
        "[01/01/2026, 09:05] Boris: Красный план готов.\n",
        encoding="utf-8",
    )
    with wa_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "wa-kf-objects").put_stream(source)
    ImportService(db_session).import_object(
        wa_corpus, stored, wa_path.name, "text/plain", "whatsapp"
    )
    from prometheus_observatory.analyzer import DeterministicAnalyzer

    DeterministicAnalyzer(db_session).analyze(wa_corpus.id)
    wa_id_run = SemanticIdentityService(db_session).create(wa_corpus.id)
    wa_kf_run = KnowledgeFlowService(db_session).create(
        wa_corpus.id, semantic_identity_run_id=wa_id_run.id
    )
    wa_payload = KnowledgeFlowService(db_session).payload(wa_corpus.id, run_id=wa_kf_run.id)
    assert wa_payload["temporal_scope"]["availability_status"] == "UNKNOWN"
    assert wa_payload["temporal_scope"]["available_at"] is None
    assert "source_revision_availability_unknown" in wa_payload["temporal_scope"]["unknown_reasons"]
    assert (
        "source_revision_availability_unknown"
        in wa_payload["validity_report"]["unavailable_reasons"]
    )

    # Foreign-corpus outcome_run_id must be rejected by consumption_manifest_for_run
    wa_run_obj = db_session.get(AnalysisRun, wa_kf_run.id)
    assert wa_run_obj is not None
    wa_run_obj.configuration = {**wa_run_obj.configuration, "outcome_run_id": outcome_run.id}
    db_session.commit()
    with pytest.raises(ValueError, match="does not belong to the knowledge-flow snapshot"):
        KnowledgeFlowService(db_session).consumption_manifest_for_run(wa_run_obj)
