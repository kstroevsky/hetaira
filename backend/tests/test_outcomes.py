from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.main import app
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Corpus,
    EpisodeGoal,
    Message,
    MessageRevision,
    OutcomeEvent,
    OutcomeObject,
    PropositionMention,
    SegmentationMembership,
    Span,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.outcomes import OutcomeService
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


def _outcome_fixture(db_session: Session, tmp_path: Path) -> tuple[Corpus, OutcomeService, str]:
    corpus = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Когда мы выпускаем релиз?",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Я посмотрю календарь.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Нужно три проверки сегодня.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 3,
                "text": "Согласен, хороший план.",
            },
            {
                "id": 5,
                "type": "message",
                "date": "2026-01-01T09:04:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Я проверю сборку.",
            },
            {
                "id": 6,
                "type": "message",
                "date": "2026-01-01T09:05:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "reply_to_message_id": 5,
                "text": "Отлично, договорились.",
            },
            {
                "id": 7,
                "type": "message",
                "date": "2026-01-01T09:06:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Не согласна, пятница слишком поздно.",
            },
        ],
        name="outcome-fixture",
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    identity = SemanticIdentityService(db_session).create(corpus.id)
    service = OutcomeService(db_session)
    run = service.create(
        corpus.id,
        foundation_run_id=foundation.id,
        semantic_identity_run_id=identity.id,
    )
    return corpus, service, run.id


def _object(payload: dict, object_type: str) -> dict:
    return next(item for item in payload["objects"] if item["object_type"] == object_type)


def _revision_for_external_id(db_session: Session, external_id: str) -> MessageRevision:
    revision = db_session.scalar(
        select(MessageRevision)
        .join(Message, Message.id == MessageRevision.message_id)
        .where(Message.external_id == external_id)
        .order_by(MessageRevision.revision_number.desc())
    )
    assert revision is not None
    return revision


def _proposition_for_revision(db_session: Session, revision_id: str) -> PropositionMention:
    proposition = db_session.scalar(
        select(PropositionMention)
        .join(Span, Span.id == PropositionMention.span_id)
        .where(Span.revision_id == revision_id)
        .order_by(PropositionMention.created_at)
    )
    assert proposition is not None
    return proposition


def test_deterministic_candidates_do_not_turn_reply_silence_or_acceptance_into_outcomes(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    payload = service.payload(_corpus.id, run_id=run_id)
    run = db_session.get(AnalysisRun, run_id)

    assert run is not None
    assert run.configuration["resource_preflight"]["execution_class"] == "SMALL-N RESEARCH"
    question = _object(payload, "QUESTION")
    assert question["candidate_status"] == "open"
    assert question["accepted_status"] is None
    assert question["reviewed_outcome_observation"]["state"] == "UNKNOWN"
    assert all(event["status"] != "answered" for event in question["events"])

    proposal = _object(payload, "PROPOSAL")
    assert proposal["candidate_status"] == "proposed"
    assert proposal["accepted_status"] is None
    assert all(event["status"] not in {"accepted", "rejected"} for event in proposal["events"])

    commitment = _object(payload, "COMMITMENT")
    assert commitment["candidate_status"] == "made"
    assert commitment["accepted_status"] is None
    assert all(event["status"] != "completed" for event in commitment["events"])

    assert "a reply edge does not answer or resolve a question by itself" in payload["guardrails"]
    assert "silence does not reject a proposal" in payload["guardrails"]
    assert "proposal acceptance does not establish commitment completion" in payload["guardrails"]


def test_human_decision_reversal_is_append_only_and_preserves_first_event(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    revision = _revision_for_external_id(db_session, "3")
    proposition = _proposition_for_revision(db_session, revision.id)
    decision = service.create_manual_object(
        corpus.id,
        run_id=run_id,
        object_type="DECISION",
        source_revision_id=revision.id,
        start_codepoint=0,
        end_codepoint=len(revision.text),
        initial_status="reached",
        reviewer="reviewer-a",
        proposition_id=proposition.id,
    )
    first = db_session.scalar(
        select(OutcomeEvent).where(OutcomeEvent.outcome_object_id == decision.id)
    )
    assert first is not None
    first_hash = first.content_hash

    reversed_event = service.append_event(
        decision.id,
        status="reversed",
        reviewer="reviewer-b",
        occurred_at=revision.created_at,
        evidence=[{"kind": "human_review_note", "text": "decision was reversed"}],
    )
    events = list(
        db_session.scalars(
            select(OutcomeEvent)
            .where(OutcomeEvent.outcome_object_id == decision.id)
            .order_by(OutcomeEvent.sequence)
        )
    )
    assert [(event.sequence, event.status) for event in events] == [
        (1, "reached"),
        (2, "reversed"),
    ]
    assert events[0].content_hash == first_hash
    assert reversed_event.id == events[1].id

    events[0].status = "reversed"
    with pytest.raises(ValueError, match="OutcomeEvent is immutable"):
        db_session.commit()
    db_session.rollback()


def test_disputed_competing_endpoint_is_retained_without_becoming_accepted_truth(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    proposal = _object(service.payload(corpus.id, run_id=run_id), "PROPOSAL")
    event = service.append_event(
        proposal["id"],
        status="accepted",
        reviewer="reviewer-a",
        review_state="DISPUTED",
        occurred_at=_revision_for_external_id(db_session, "4").created_at,
        evidence=[{"kind": "human_review_note", "text": "reviewers disagree"}],
        alternatives=[
            {"status": "discussed", "basis": "reviewer-b"},
            {"status": "rejected", "basis": "reviewer-c"},
        ],
    )
    assert event.review["state"] == "DISPUTED"

    refreshed = next(
        item
        for item in service.payload(corpus.id, run_id=run_id)["objects"]
        if item["id"] == proposal["id"]
    )
    assert refreshed["accepted_status"] is None
    assert event.id in refreshed["disputed_event_ids"]
    stored = next(item for item in refreshed["events"] if item["id"] == event.id)
    assert stored["alternatives"] == [
        {"status": "discussed", "basis": "reviewer-b"},
        {"status": "rejected", "basis": "reviewer-c"},
    ]
    assert stored["measurement_uncertainty"]["validity_state"] == "DISPUTED"
    assert stored["measurement_uncertainty"]["endpoint_state"] == "DISPUTED"
    assert stored["measurement_uncertainty"]["score_semantics"] == (
        "human_confirmation_not_probability"
    )
    assert len(stored["measurement_uncertainty"]["alternatives"]) == 2
    assert stored["probability_status"]["status"] == "unavailable"
    assert stored["sampling_eligibility"]["status"] == "unavailable"


def test_explicit_unknown_is_distinct_from_missing_outcome_observation(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    commitment = _object(service.payload(corpus.id, run_id=run_id), "COMMITMENT")
    assert commitment["accepted_status"] is None
    assert commitment["reviewed_outcome_observation"]["state"] == "UNKNOWN"

    service.append_event(
        commitment["id"],
        status="unknown",
        reviewer="reviewer-a",
        occurred_at=_revision_for_external_id(db_session, "5").created_at,
        evidence=[{"kind": "human_review_note", "text": "completion not observed"}],
    )
    refreshed = next(
        item
        for item in service.payload(corpus.id, run_id=run_id)["objects"]
        if item["id"] == commitment["id"]
    )
    assert refreshed["accepted_status"] == "unknown"
    assert refreshed["reviewed_outcome_observation"]["state"] == "OBSERVED"


def test_outcome_transition_requires_source_or_explicit_evidence(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    proposal = _object(service.payload(corpus.id, run_id=run_id), "PROPOSAL")

    with pytest.raises(
        ValueError,
        match="outcome event requires a source revision or explicit evidence",
    ):
        service.append_event(
            proposal["id"],
            status="accepted",
            reviewer="reviewer-a",
            occurred_at=_revision_for_external_id(db_session, "4").created_at,
        )


def test_outcome_endpoint_must_belong_to_pinned_identity_run(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    local_revision = _revision_for_external_id(db_session, "3")
    foreign_corpus = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 101,
                "type": "message",
                "date": "2026-01-02T09:00:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Другой проект полностью готов.",
            }
        ],
        name="foreign-outcome-endpoint",
    )
    foreign_foundation = DeterministicAnalyzer(db_session).analyze(foreign_corpus.id)
    foreign_proposition = db_session.scalar(
        select(PropositionMention)
        .join(Annotation, Annotation.id == PropositionMention.annotation_id)
        .where(Annotation.run_id == foreign_foundation.id)
    )
    assert foreign_proposition is not None

    with pytest.raises(
        ValueError,
        match="proposition endpoint is outside the pinned semantic identity run",
    ):
        service.create_manual_object(
            corpus.id,
            run_id=run_id,
            object_type="DECISION",
            source_revision_id=local_revision.id,
            start_codepoint=0,
            end_codepoint=len(local_revision.text),
            initial_status="reached",
            reviewer="reviewer-a",
            proposition_id=foreign_proposition.id,
        )


def test_episode_goal_history_allows_multiple_goals_and_goal_changes(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    payload = service.payload(corpus.id, run_id=run_id)
    episode_id = payload["objects"][0]["episode_id"]

    service.append_episode_goal(
        episode_id,
        goal="brainstorming",
        action="ADD",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-a",
    )
    service.append_episode_goal(
        episode_id,
        goal="decision",
        action="ADD",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-a",
    )
    service.append_episode_goal(
        episode_id,
        goal="planning",
        action="ADD",
        basis="PROVISIONALLY_INFERRED",
        producer="goal-rules@0.1.0",
        evidence=[{"kind": "planning-language", "source": "fixture"}],
    )
    service.append_episode_goal(
        episode_id,
        goal="brainstorming",
        action="END",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-b",
    )
    refreshed = service.payload(corpus.id, run_id=run_id)

    assert [item["action"] for item in refreshed["episode_goals"]] == [
        "ADD",
        "ADD",
        "ADD",
        "END",
    ]
    assert refreshed["active_episode_goals"][episode_id] == {
        "human_declared": ["decision"],
        "provisionally_inferred": ["planning"],
    }
    human_goal = refreshed["episode_goals"][0]
    inferred_goal = refreshed["episode_goals"][2]
    assert human_goal["measurement_uncertainty"]["validity_state"] == "REVIEWED"
    assert human_goal["measurement_uncertainty"]["score_semantics"] == (
        "human_confirmation_not_probability"
    )
    assert inferred_goal["measurement_uncertainty"]["validity_state"] == "PROVISIONAL"
    assert inferred_goal["measurement_uncertainty"]["score_semantics"] == (
        "rule_evidence_not_probability"
    )
    assert inferred_goal["probability_status"]["status"] == "unavailable"
    assert all(
        item.goal != "informal_social"
        for item in db_session.scalars(
            select(EpisodeGoal).where(EpisodeGoal.episode_id == episode_id)
        )
    )


def test_old_outcome_run_replays_pinned_identity_after_cluster_revision(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    first_payload = service.payload(corpus.id, run_id=run_id)
    proposal = _object(first_payload, "PROPOSAL")
    identity_reference = proposal["endpoint"]["identity_reference"]
    assert identity_reference is not None

    identity_service = SemanticIdentityService(db_session)
    identity_service.append_proposition_cluster_version(
        run_id=str(first_payload["dependencies"]["semantic_identity_run_id"]),
        predecessor_ids=[identity_reference["cluster_id"]],
        proposition_ids=[proposal["endpoint"]["proposition_id"]],
        decision_type="REVISE",
        identity_level=identity_reference["identity_level"],
        membership_basis={
            proposal["endpoint"]["proposition_id"]: (
                identity_reference["identity_level"],
                identity_reference["exact_identity_key"],
                None,
            )
        },
    )
    db_session.commit()

    new_run = service.create(
        corpus.id,
        semantic_identity_run_id=str(first_payload["dependencies"]["semantic_identity_run_id"]),
        foundation_run_id=str(first_payload["dependencies"]["foundation_run_id"]),
        segmentation_run_id=str(first_payload["dependencies"]["segmentation_run_id"]),
    )
    second_payload = service.payload(corpus.id, run_id=new_run.id)
    second_proposal = _object(second_payload, "PROPOSAL")
    replayed = _object(service.payload(corpus.id, run_id=run_id), "PROPOSAL")

    assert new_run.id != run_id
    assert second_proposal["endpoint"]["identity_reference"]["cluster_version"] == (
        identity_reference["cluster_version"] + 1
    )
    assert replayed["endpoint"]["identity_reference"] == identity_reference
    assert first_payload["dependencies"]["semantic_identity_state_hash"] != second_payload[
        "dependencies"
    ]["semantic_identity_state_hash"]


def test_outcome_rows_are_immutable(db_session: Session, tmp_path: Path) -> None:
    _corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    item = db_session.scalar(select(OutcomeObject).where(OutcomeObject.discovery_run_id == run_id))
    assert item is not None
    item.record_status = "REVIEWED"
    with pytest.raises(ValueError, match="OutcomeObject is immutable"):
        db_session.commit()
    db_session.rollback()

    membership = db_session.scalar(select(SegmentationMembership))
    assert membership is not None


def test_backfilled_outcomes_and_goals_follow_occurred_at_and_disclose_ties(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, service, run_id = _outcome_fixture(db_session, tmp_path)
    revision = _revision_for_external_id(db_session, "3")
    proposition = _proposition_for_revision(db_session, revision.id)

    decision = service.create_manual_object(
        corpus.id,
        run_id=run_id,
        object_type="DECISION",
        source_revision_id=revision.id,
        start_codepoint=0,
        end_codepoint=len(revision.text),
        initial_status="reached",
        reviewer="reviewer-a",
        proposition_id=proposition.id,
    )
    # Reversal occurs later at 09:05
    rev_event = service.append_event(
        decision.id,
        status="reversed",
        reviewer="reviewer-b",
        occurred_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
        evidence=[{"kind": "human_review_note", "text": "reversed at 09:05"}],
    )
    # Backfilled historical reached event at 09:04 (appended AFTER reversal!)
    service.append_event(
        decision.id,
        status="reached",
        reviewer="reviewer-c",
        occurred_at=datetime(2026, 1, 1, 9, 4, tzinfo=UTC),
        evidence=[{"kind": "human_review_note", "text": "backfilled earlier confirmation"}],
    )

    payload = service.payload(corpus.id, run_id=run_id)
    dec_payload = next(item for item in payload["objects"] if item["id"] == decision.id)
    # Append audit order is preserved, while chronological current status stays reversed!
    assert [ev["sequence"] for ev in dec_payload["events"]] == [1, 2, 3]
    assert dec_payload["accepted_status"] == "reversed"
    assert dec_payload["reviewed_outcome_observation"]["state"] == "OBSERVED"
    assert dec_payload["reviewed_outcome_observation"]["latest_confirmed_event_id"] == rev_event.id

    # Now append a contradicting confirmed event at the EXACT SAME timestamp 09:05 -> tie conflict!
    service.append_event(
        decision.id,
        status="reached",
        reviewer="reviewer-d",
        occurred_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
        evidence=[{"kind": "human_review_note", "text": "contradicting same-timestamp status"}],
    )
    tied_payload = service.payload(corpus.id, run_id=run_id)
    tied_dec = next(item for item in tied_payload["objects"] if item["id"] == decision.id)
    assert tied_dec["accepted_status"] is None
    assert tied_dec["reviewed_outcome_observation"]["state"] == "CONFLICTED"
    assert tied_dec["reviewed_outcome_observation"]["tied_latest_confirmed_statuses"] == [
        "reached",
        "reversed",
    ]

    # Backfilled episode goal: ADD@09:00 -> END@09:05 -> backfilled ADD@09:02 MUST stay ENDED!
    episode_id = payload["objects"][0]["episode_id"]
    service.append_episode_goal(
        episode_id,
        goal="decision",
        action="ADD",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-a",
        occurred_at=datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
    )
    service.append_episode_goal(
        episode_id,
        goal="decision",
        action="END",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-b",
        occurred_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
    )
    service.append_episode_goal(
        episode_id,
        goal="decision",
        action="ADD",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-c",
        occurred_at=datetime(2026, 1, 1, 9, 2, tzinfo=UTC),
    )
    goal_payload = service.payload(corpus.id, run_id=run_id)
    assert "decision" not in goal_payload["active_episode_goals"][episode_id]["human_declared"]

    # Non-UTC offset timestamps normalize cleanly to UTC on SQLite & Postgres alike:
    # 12:03+03:00 == 09:03+00:00 triggers CONFLICTED tie instead of shifting +3h!
    tz_plus3 = timezone(timedelta(hours=3))
    decision2 = service.create_manual_object(
        corpus.id,
        run_id=run_id,
        object_type="DECISION",
        source_revision_id=revision.id,
        start_codepoint=0,
        end_codepoint=len(revision.text),
        initial_status="reached",
        reviewer="reviewer-a",
        occurred_at=datetime(2026, 1, 1, 9, 3, tzinfo=UTC),
        proposition_id=proposition.id,
    )
    service.append_event(
        decision2.id,
        status="reversed",
        reviewer="reviewer-b",
        occurred_at=datetime(2026, 1, 1, 12, 3, tzinfo=tz_plus3),
        evidence=[{"kind": "human_review_note", "text": "same UTC instant with +03:00 offset"}],
    )
    tz_payload = service.payload(corpus.id, run_id=run_id)
    tz_dec = next(item for item in tz_payload["objects"] if item["id"] == decision2.id)
    assert tz_dec["accepted_status"] is None
    assert tz_dec["reviewed_outcome_observation"]["state"] == "CONFLICTED"

    # Episode goal ADD at 12:00+03:00 (09:00Z) followed by END at 09:05Z succeeds on SQLite!
    service.append_episode_goal(
        episode_id,
        goal="planning",
        action="ADD",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-a",
        occurred_at=datetime(2026, 1, 1, 12, 0, tzinfo=tz_plus3),
    )
    service.append_episode_goal(
        episode_id,
        goal="planning",
        action="END",
        basis="HUMAN_DECLARED",
        reviewer="reviewer-b",
        occurred_at=datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
    )
    tz_goal_payload = service.payload(corpus.id, run_id=run_id)
    assert "planning" not in tz_goal_payload["active_episode_goals"][episode_id]["human_declared"]


def test_list_outcome_runs_enforces_corpus_isolation_and_404_on_unknown_corpus(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus_a, _service_a, run_a_id = _outcome_fixture(db_session, tmp_path)
    corpus_b = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 201,
                "type": "message",
                "date": "2026-01-03T09:00:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Когда стартует второй проект?",
            }
        ],
        name="outcome-corpus-b",
    )
    foundation_b = DeterministicAnalyzer(db_session).analyze(corpus_b.id)
    identity_b = SemanticIdentityService(db_session).create(corpus_b.id)
    run_b = OutcomeService(db_session).create(
        corpus_b.id,
        foundation_run_id=foundation_b.id,
        semantic_identity_run_id=identity_b.id,
    )

    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)
    try:
        resp_a = client.get(f"/api/corpora/{corpus_a.id}/outcomes/runs")
        assert resp_a.status_code == 200
        assert [row["id"] for row in resp_a.json()] == [run_a_id]

        resp_b = client.get(f"/api/corpora/{corpus_b.id}/outcomes/runs")
        assert resp_b.status_code == 200
        assert [row["id"] for row in resp_b.json()] == [run_b.id]

        assert client.get("/api/corpora/missing-corpus/outcomes/runs").status_code == 404
    finally:
        app.dependency_overrides.pop(get_session, None)
