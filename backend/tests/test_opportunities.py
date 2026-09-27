from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Conversation, Corpus, Message, RiskSet
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.opportunities import OpportunityPolicy, OpportunityService


def make_corpus(session: Session) -> Corpus:
    corpus = Corpus(
        name="Opportunity test",
        language="ru",
        source_type="telegram",
        privacy_policy="LOCAL_ONLY",
    )
    session.add(corpus)
    session.commit()
    return corpus


def import_payload(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    payload: dict,
    *,
    name: str,
):
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = ContentAddressedStore(tmp_path / "objects")
    with path.open("rb") as source:
        stored = store.put_stream(source)
    return ImportService(session).import_object(
        corpus, stored, name, "application/json", "telegram"
    )


def message(
    message_id: int,
    timestamp: str,
    sender: str | None,
    *,
    reply_to: int | None = None,
    message_type: str = "message",
) -> dict:
    item = {
        "id": message_id,
        "type": message_type,
        "date": timestamp,
        "text": f"message {message_id}",
    }
    if sender is not None:
        item["from"] = sender.upper()
        item["from_id"] = sender
    if reply_to is not None:
        item["reply_to_message_id"] = reply_to
    return item


def test_observed_history_excludes_future_and_equal_time_participants(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    imported = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "temporal",
            "name": "Temporal",
            "messages": [
                message(1, "2026-01-01T10:00:00+00:00", "a"),
                message(2, "2026-01-01T10:00:00+00:00", "b"),
                message(3, "2026-01-01T10:01:00+00:00", "c"),
                message(4, "2026-01-01T10:02:00+00:00", "a", reply_to=3),
            ],
        },
        name="temporal.json",
    )

    opportunity = OpportunityService(db_session).build(imported.snapshot_id)
    rows = OpportunityService(db_session).risk_sets(opportunity.id)
    by_external = {
        db_session.get(Message, row.event_message_id).external_id: row
        for row in rows
    }

    assert by_external["1"].eligible_receiver_ids == []
    assert by_external["2"].eligible_receiver_ids == []
    assert by_external["3"].eligible_receiver_ids == sorted(
        [by_external["1"].sender_id, by_external["2"].sender_id]
    )
    assert by_external["4"].observed_receiver_id == by_external["3"].sender_id
    assert by_external["4"].observed_receiver_mismatch is False
    assert by_external["4"].event_status == "OBSERVED_RECEIVER_ELIGIBLE"
    assert opportunity.configuration["timestamp_tie_history_policy"] == (
        "STRICTLY_EARLIER_TIMESTAMP_ONLY"
    )


def test_history_is_scoped_to_conversation(db_session: Session, tmp_path: Path) -> None:
    corpus = make_corpus(db_session)
    first = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "one",
            "name": "One",
            "messages": [message(1, "2026-01-01T09:00:00+00:00", "shared")],
        },
        name="one.json",
    )
    second = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "two",
            "name": "Two",
            "messages": [message(1, "2026-01-01T11:00:00+00:00", "other")],
        },
        name="two.json",
    )
    assert first.snapshot_id != second.snapshot_id

    opportunity = OpportunityService(db_session).build(second.snapshot_id)
    rows = OpportunityService(db_session).risk_sets(opportunity.id)
    conversations = {
        conversation.external_id: conversation.id
        for conversation in db_session.scalars(
            select(Conversation).where(Conversation.corpus_id == corpus.id)
        )
    }
    first_two = next(
        row for row in rows if row.conversation_id == conversations["two"]
    )
    assert first_two.eligible_receiver_ids == []


def test_self_reply_is_recorded_as_excluded_observed_event(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    imported = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "self",
            "name": "Self",
            "messages": [
                message(1, "2026-01-01T10:00:00+00:00", "a"),
                message(2, "2026-01-01T10:01:00+00:00", "a", reply_to=1),
            ],
        },
        name="self.json",
    )
    service = OpportunityService(db_session)
    opportunity = service.build(imported.snapshot_id)
    reply = next(
        row
        for row in service.risk_sets(opportunity.id)
        if db_session.get(Message, row.event_message_id).external_id == "2"
    )

    assert reply.observed_receiver_id == reply.sender_id
    assert reply.eligible_receiver_ids == []
    assert reply.event_status == "SELF_REPLY_EXCLUDED"
    assert reply.exclusion_reason == "SELF_REPLY_EXCLUDED_BY_INTERPERSONAL_ESTIMAND"
    assert reply.observed_receiver_mismatch is False
    assert opportunity.excluded_observed_event_count == 1


def test_equal_time_reply_outside_proxy_set_is_reported_without_injection(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    imported = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "mismatch",
            "name": "Mismatch",
            "messages": [
                message(1, "2026-01-01T10:00:00+00:00", "a"),
                message(2, "2026-01-01T10:00:00+00:00", "b", reply_to=1),
            ],
        },
        name="mismatch.json",
    )
    service = OpportunityService(db_session)
    opportunity = service.build(imported.snapshot_id)
    reply = next(
        row
        for row in service.risk_sets(opportunity.id)
        if db_session.get(Message, row.event_message_id).external_id == "2"
    )

    assert reply.eligible_receiver_ids == []
    assert reply.observed_receiver_id is not None
    assert reply.observed_receiver_id not in reply.eligible_receiver_ids
    assert reply.event_status == "OBSERVED_RECEIVER_OUTSIDE_RISK_SET"
    assert reply.observed_receiver_mismatch is True
    assert opportunity.observed_receiver_mismatch_count == 1


def test_unresolved_actor_is_excluded_from_person_level_opportunity(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    imported = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "unresolved",
            "name": "Unresolved",
            "messages": [
                message(1, "2026-01-01T10:00:00+00:00", "a"),
                message(
                    2,
                    "2026-01-01T10:01:00+00:00",
                    None,
                    message_type="deleted_message",
                ),
            ],
        },
        name="unresolved.json",
    )
    service = OpportunityService(db_session)
    opportunity = service.build(imported.snapshot_id)
    unresolved = service.risk_sets(opportunity.id)[1]

    assert unresolved.sender_id is None
    assert unresolved.event_status == "UNRESOLVED_SENDER"
    assert unresolved.exclusion_reason == "UNRESOLVED_SENDER"
    assert unresolved.response_opportunity is False
    assert unresolved.choice_informative is False


def test_recent_activity_is_a_distinct_frozen_sensitivity_policy(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    imported = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "recent",
            "name": "Recent",
            "messages": [
                message(1, "2026-01-01T08:00:00+00:00", "a"),
                message(2, "2026-01-01T11:00:00+00:00", "b"),
                message(3, "2026-01-01T12:00:00+00:00", "c"),
            ],
        },
        name="recent.json",
    )
    service = OpportunityService(db_session)
    baseline = service.build(imported.snapshot_id)
    sensitivity = service.build(
        imported.snapshot_id,
        policy=OpportunityPolicy(recent_activity_seconds=2 * 60 * 60),
    )
    baseline_last = service.risk_sets(baseline.id)[-1]
    sensitivity_last = service.risk_sets(sensitivity.id)[-1]

    assert baseline.id != sensitivity.id
    assert baseline.content_hash != sensitivity.content_hash
    assert baseline.policy == "OBSERVED_STRICT_PRIOR_PARTICIPATION"
    assert sensitivity.policy == "OBSERVED_RECENT_ACTIVITY"
    assert sensitivity.configuration["recent_activity_seconds"] == 7200
    assert baseline_last.eligible_receiver_count == 2
    assert sensitivity_last.eligible_receiver_count == 1
    assert set(sensitivity_last.eligible_receiver_ids) < set(baseline_last.eligible_receiver_ids)


def test_opportunity_set_is_idempotent_pageable_and_immutable(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    imported = import_payload(
        db_session,
        tmp_path,
        corpus,
        {
            "id": "stable",
            "name": "Stable",
            "messages": [
                message(1, "2026-01-01T10:00:00+00:00", "a"),
                message(2, "2026-01-01T10:01:00+00:00", "b"),
                message(3, "2026-01-01T10:02:00+00:00", "c"),
            ],
        },
        name="stable.json",
    )
    service = OpportunityService(db_session)
    first = service.build(imported.snapshot_id)
    second = service.build(imported.snapshot_id)
    assert first.id == second.id

    page = service.page_risk_sets(first.id, limit=2)
    assert [item["ordinal"] for item in page["items"]] == [0, 1]
    assert page["next_cursor"] == 1
    final = service.page_risk_sets(first.id, after_ordinal=1, limit=2)
    assert [item["ordinal"] for item in final["items"]] == [2]
    assert final["next_cursor"] is None

    db_session.commit()
    first.policy = "rewritten"
    with pytest.raises(ValueError, match="OpportunitySet is immutable"):
        db_session.commit()
    db_session.rollback()
    risk = db_session.scalar(select(RiskSet).where(RiskSet.opportunity_set_id == first.id))
    assert risk is not None
    risk.event_status = "rewritten"
    with pytest.raises(ValueError, match="RiskSet is immutable"):
        db_session.commit()
