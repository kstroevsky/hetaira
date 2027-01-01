from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.availability import utc
from prometheus_observatory.config import get_settings
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Corpus,
    EpistemicObservation,
    Participant,
    StanceObservation,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.schemas import StanceTrajectoryRunCreate
from prometheus_observatory.semantic_identity import SemanticIdentityService
from prometheus_observatory.stance_trajectories import StanceTrajectoryService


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


def _stance_fixture(db_session: Session, tmp_path: Path) -> tuple[Corpus, str, str]:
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
                "text": "План полностью готов.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Согласен, это разумно.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "reply_to_message_id": 1,
                "text": "Не согласна, это рискованно.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:06:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Не согласен, теперь вижу риск.",
            },
        ],
        name="stance-fixture",
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    identity = SemanticIdentityService(db_session).create(corpus.id)
    return corpus, foundation.id, identity.id


def test_stance_trajectory_request_contract_does_not_invent_time_support() -> None:
    default = StanceTrajectoryRunCreate()
    assert default.time_support_seconds is None
    assert default.carry_forward_policy == "NONE"

    explicit = StanceTrajectoryRunCreate(time_support_seconds=900)
    assert explicit.time_support_seconds == 900


def test_stance_trajectories_use_observed_endpoints_and_explicit_time_support(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, foundation_run_id, identity_run_id = _stance_fixture(db_session, tmp_path)
    service = StanceTrajectoryService(db_session)

    artifact = service.create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    repeated = service.create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    payload = service.payload(corpus.id, run_id=artifact.run_id)
    run = db_session.get(AnalysisRun, artifact.run_id)

    assert run is not None
    assert run.configuration["resource_preflight"]["execution_class"] == "MATRIX"
    assert repeated.id == artifact.id
    assert payload["state_specification"] == {
        "carry_forward_policy": "NONE",
        "carry_forward_is_observed": False,
    }
    assert payload["schema"] == "hetaira.stance-trajectories.v3"
    assert payload["analysis_version"] == "stance-trajectories@0.4.0"
    assert payload["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert payload["temporal_scope"]["predictive_eligible"] is False
    assert payload["temporal_scope"]["availability_status"] == "KNOWN"
    assert payload["temporal_scope"]["dependency_availability"]["all_known"] is True
    assert payload["agreement_graph"]["status"] == "AVAILABLE"
    assert payload["agreement_graph"]["layer"] == "STANCE_POSITION_ONLY"
    assert payload["agreement_graph"]["edges"]
    assert any(
        edge["alignment"] == "CONTRADICTORY"
        for edge in payload["agreement_graph"]["edges"]
    )
    assert all(
        edge["layer"] == "STANCE_POSITION_ONLY"
        for edge in payload["agreement_graph"]["edges"]
    )

    participant_by_name = {
        item["display_name"]: item["id"] for item in payload["participants"]
    }
    boris = participant_by_name["Борис"]
    boris_trajectories = [
        item
        for item in payload["trajectories"]
        if item["channel"] == "STANCE" and item["holder_id"] == boris
    ]
    assert len(boris_trajectories) == 1
    assert boris_trajectories[0]["observations"] == 2
    transition = boris_trajectories[0]["transitions"][0]
    assert transition["observed_endpoint_difference"] is True
    assert transition["gap"]["status"] == "UNOBSERVED_INTERVAL"
    assert transition["gap"]["carry_forward_applied"] is False
    assert transition["from_uncertainty"]["validity_state"] == "PROVISIONAL"
    assert transition["to_uncertainty"]["validity_state"] == "PROVISIONAL"
    assert transition["from_uncertainty"]["endpoint_state"] == "RESOLVED"
    assert transition["to_uncertainty"]["endpoint_state"] == "RESOLVED"

    comparison_candidates = payload["agreement_graph"]["comparison_candidates"]
    assert comparison_candidates
    assert all(
        candidate["left_position"] and candidate["right_position"]
        for candidate in comparison_candidates
    )

    assert all(
        event["measurement_uncertainty"]["calibrated_probability"] is None
        for event in payload["stance_events"]
    )
    assert all(
        event["probability_status"]["status"] == "unavailable"
        for event in payload["stance_events"]
    )
    assert all(
        event["sampling_eligibility"]["status"] == "unavailable"
        for event in payload["stance_events"]
    )
    assert all(
        event["availability"]["availability_status"] == "KNOWN"
        and utc(datetime.fromisoformat(event["availability"]["event_at"]))
        == utc(datetime.fromisoformat(event["occurred_at"]))
        and utc(datetime.fromisoformat(event["availability"]["available_at"]))
        >= utc(datetime.fromisoformat(event["occurred_at"]))
        for event in payload["stance_events"]
    )
    identity_bound_events = [
        event
        for event in payload["stance_events"]
        if event.get("target", {}).get("identity_reference") is not None
    ]
    assert identity_bound_events
    assert all(
        event["availability"]["semantic_identity_available_at"] is not None
        for event in identity_bound_events
    )


def test_later_stance_review_changes_artifact_identity_and_old_artifact_replays(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, foundation_run_id, identity_run_id = _stance_fixture(db_session, tmp_path)
    service = StanceTrajectoryService(db_session)
    first = service.create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    first_payload = service.payload(corpus.id, run_id=first.run_id)
    reviewed_event = first_payload["stance_events"][0]
    assert reviewed_event["review_state"] == "PROVISIONAL"

    AnnotationWorkbenchService(db_session).review(
        reviewed_event["annotation_id"],
        decision="disputed",
        reviewer="acceptance-reviewer",
    )
    second = service.create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    second_payload = service.payload(corpus.id, run_id=second.run_id)
    replayed_first = service.payload(corpus.id, run_id=first.run_id)

    assert second.id != first.id
    assert second_payload["dependencies"]["observation_state_hash"] != first_payload[
        "dependencies"
    ]["observation_state_hash"]
    second_event = next(
        item
        for item in second_payload["stance_events"]
        if item["annotation_id"] == reviewed_event["annotation_id"]
    )
    replayed_event = next(
        item
        for item in replayed_first["stance_events"]
        if item["annotation_id"] == reviewed_event["annotation_id"]
    )
    assert second_event["review_state"] == "DISPUTED"
    assert replayed_event["review_state"] == "PROVISIONAL"
    assert replayed_first == first_payload


def test_agreement_graph_is_unavailable_without_declared_time_support(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, foundation_run_id, identity_run_id = _stance_fixture(db_session, tmp_path)
    artifact = StanceTrajectoryService(db_session).create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
    )

    payload = artifact.payload
    assert payload["agreement_graph"]["status"] == "UNAVAILABLE"
    assert payload["agreement_graph"]["reason"] == "time_support_policy_not_declared"
    assert payload["agreement_graph"]["edges"] == []
    assert payload["agreement_graph"]["comparison_candidates"]
    assert all(
        item["time_support_status"] == "OUTSIDE_OR_UNDECLARED_TIME_SUPPORT"
        for item in payload["agreement_graph"]["comparison_candidates"]
    )
    assert "agreement_time_support_policy_not_declared" in artifact.validity_report[
        "unavailable_reasons"
    ]


def test_abstained_endpoint_and_observed_unsigned_position_remain_distinct(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, foundation_run_id, identity_run_id = _stance_fixture(db_session, tmp_path)
    rows = list(
        db_session.execute(
            select(StanceObservation, Annotation)
            .join(Annotation, Annotation.id == StanceObservation.annotation_id)
            .where(Annotation.run_id == foundation_run_id)
            .order_by(Annotation.created_at, Annotation.id)
        )
    )
    assert len(rows) >= 3
    # Foundation annotations share created_at, so UUID order is unstable. Keep a
    # neutralized endpoint that still has a different-holder comparison partner
    # after the abstained endpoint is excluded.
    pair = next(
        (
            ((left_observation, left_annotation), (right_observation, right_annotation))
            for index, (left_observation, left_annotation) in enumerate(rows)
            for right_observation, right_annotation in rows[index + 1 :]
            if left_observation.holder_id != right_observation.holder_id
        ),
        None,
    )
    assert pair is not None
    (neutral_observation, neutral_annotation), (_partner_observation, partner_annotation) = pair
    abstained_annotation = next(
        annotation
        for _observation, annotation in rows
        if annotation.id not in {neutral_annotation.id, partner_annotation.id}
    )
    neutral_observation.position = "neutral"
    abstained_annotation.status = "ABSTAIN"
    db_session.commit()

    artifact = StanceTrajectoryService(db_session).create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    payload = artifact.payload
    neutral_event = next(
        item
        for item in payload["stance_events"]
        if item["annotation_id"] == neutral_annotation.id
    )
    abstained_event = next(
        item
        for item in payload["stance_events"]
        if item["annotation_id"] == abstained_annotation.id
    )

    assert neutral_event["position"] == "neutral"
    assert neutral_event["speaker_position_eligible"] is True
    assert neutral_event["measurement_uncertainty"]["endpoint_state"] == "RESOLVED"
    assert abstained_event["resolution_status"] == "RESOLVED"
    assert abstained_event["review_state"] == "ABSTAIN"
    assert abstained_event["speaker_position_eligible"] is False
    assert abstained_event["speaker_position_ineligibility_reason"] == (
        "abstained_endpoint_not_position"
    )
    assert abstained_event["measurement_uncertainty"]["validity_state"] == "ABSTAIN"
    assert abstained_event["measurement_uncertainty"]["endpoint_state"] == "ABSTAIN"

    neutral_candidates = [
        item
        for item in payload["agreement_graph"]["comparison_candidates"]
        if neutral_event["id"] in {item["left_event_id"], item["right_event_id"]}
    ]
    assert neutral_candidates
    assert all(
        item["position_support_status"] == "UNSIGNED_OBSERVED_POSITION"
        for item in neutral_candidates
    )
    assert all(
        abstained_event["id"] not in {item["left_event_id"], item["right_event_id"]}
        for item in payload["agreement_graph"]["comparison_candidates"]
    )
    assert all(
        neutral_event["id"] not in {edge["left_event_id"], edge["right_event_id"]}
        for edge in payload["agreement_graph"]["edges"]
    )
    missingness = payload["agreement_graph"]["missingness"]
    assert missingness["observed_unsigned_position_observations"] == 1
    assert missingness["speaker_position_ineligible_observations"] >= 1


def test_unresolved_stance_preserves_abstain_dispute_and_weighted_alternatives(
    db_session: Session,
    tmp_path: Path,
) -> None:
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
                "text": "План полностью готов. Риск пока очень высокий.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Согласен, это важно.",
            },
        ],
        name="abstain-fixture",
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    identity = SemanticIdentityService(db_session).create(corpus.id)
    artifact = StanceTrajectoryService(db_session).create(
        corpus.id,
        foundation_run_id=foundation.id,
        semantic_identity_run_id=identity.id,
        time_support_seconds=600,
    )

    assert len(artifact.payload["stance_events"]) == 1
    event = artifact.payload["stance_events"][0]
    assert event["resolution_status"] == "ABSTAIN"
    assert event["review_state"] == "DISPUTED"
    assert event["target"] is None
    assert len(event["alternatives"]) == 2
    assert {item["weight"] for item in event["alternatives"]} == {0.5}
    assert event["measurement_uncertainty"]["validity_state"] == "DISPUTED"
    assert event["measurement_uncertainty"]["endpoint_state"] == "ABSTAIN"
    assert event["speaker_position_eligible"] is False
    assert artifact.payload["agreement_graph"]["edges"] == []


def test_attributed_epistemic_view_is_not_promoted_to_speaker_position(
    db_session: Session,
    tmp_path: Path,
) -> None:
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
                "text": "План полностью готов.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Результат выглядит вполне надёжным.",
            },
        ],
        name="attribution-fixture",
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    participants = list(
        db_session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    )
    anna = next(item for item in participants if item.display_name == "Анна")
    observation = db_session.scalar(
        select(EpistemicObservation).where(EpistemicObservation.holder_id != anna.id)
    )
    assert observation is not None
    observation.attributed_source_id = anna.id
    db_session.commit()
    identity = SemanticIdentityService(db_session).create(corpus.id)
    artifact = StanceTrajectoryService(db_session).create(
        corpus.id,
        foundation_run_id=foundation.id,
        semantic_identity_run_id=identity.id,
    )

    event = next(
        item
        for item in artifact.payload["epistemic_events"]
        if item["annotation_id"] == observation.annotation_id
    )
    assert event["attributed_source_id"] == anna.id
    assert event["speaker_position_eligible"] is False
    assert event["speaker_position_ineligibility_reason"] == (
        "attributed_view_not_speaker_position"
    )


def test_quoted_stance_cue_is_not_promoted_to_speaker_position(
    db_session: Session,
    tmp_path: Path,
) -> None:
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
                "text": "План полностью готов.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Он сказал: «согласен, это разумно».",
            },
        ],
        name="quoted-stance-fixture",
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    identity = SemanticIdentityService(db_session).create(corpus.id)
    artifact = StanceTrajectoryService(db_session).create(
        corpus.id,
        foundation_run_id=foundation.id,
        semantic_identity_run_id=identity.id,
        time_support_seconds=600,
    )

    assert len(artifact.payload["stance_events"]) == 1
    event = artifact.payload["stance_events"][0]
    assert event["attribution"]["quoted_view"] is True
    assert event["speaker_position_eligible"] is False
    assert event["speaker_position_ineligibility_reason"] == (
        "quoted_view_not_speaker_position"
    )
    assert artifact.payload["agreement_graph"]["edges"] == []


def test_cluster_revision_creates_new_artifact_and_old_target_version_remains_replayable(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus, foundation_run_id, identity_run_id = _stance_fixture(db_session, tmp_path)
    stance_service = StanceTrajectoryService(db_session)
    first = stance_service.create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    first_payload = stance_service.payload(corpus.id, run_id=first.run_id)
    target = first_payload["stance_events"][0]["target"]
    identity_reference = target["identity_reference"]
    assert identity_reference is not None
    assert identity_reference["cluster_id"] is not None

    identity_service = SemanticIdentityService(db_session)
    identity_service.append_proposition_cluster_version(
        run_id=identity_run_id,
        predecessor_ids=[identity_reference["cluster_id"]],
        proposition_ids=[target["proposition_id"]],
        decision_type="REVISE",
        identity_level=identity_reference["identity_level"],
        membership_basis={
            target["proposition_id"]: (
                identity_reference["identity_level"],
                identity_reference["exact_identity_key"],
                None,
            )
        },
    )
    db_session.commit()

    second = stance_service.create(
        corpus.id,
        foundation_run_id=foundation_run_id,
        semantic_identity_run_id=identity_run_id,
        time_support_seconds=600,
    )
    second_payload = stance_service.payload(corpus.id, run_id=second.run_id)
    replayed_first = stance_service.payload(corpus.id, run_id=first.run_id)

    assert second.id != first.id
    second_identity = second_payload["stance_events"][0]["target"]["identity_reference"]
    assert second_identity["cluster_id"] != identity_reference["cluster_id"]
    assert second_identity["cluster_version"] == identity_reference["cluster_version"] + 1
    replayed_identity = replayed_first["stance_events"][0]["target"]["identity_reference"]
    assert replayed_identity == identity_reference
    assert replayed_first["dependencies"]["semantic_identity_state_hash"] != second_payload[
        "dependencies"
    ]["semantic_identity_state_hash"]
