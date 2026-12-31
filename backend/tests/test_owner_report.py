from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from owner_archive import END, Chat, latest_snapshot, people, small_chat
from sqlalchemy.orm import Session

from chat_rules import ChatMessage
from prometheus_observatory.identity import ParticipantIdentityService, active_linked_clusters
from prometheus_observatory.models import ExcludedPerson, SnapshotMessageObservation
from prometheus_observatory.owner_assistant import OwnerAssistantService
from prometheus_observatory.owner_report import (
    COVERAGE_WARNING,
    PATTERN_NOTE,
    REPLAY_MISSING,
    STALE_WARNING,
    TOO_FEW_PEOPLE,
    OwnerAssistantConflict,
    OwnerAssistantNotFound,
    OwnerReportService,
    fit_pattern,
    read_replay,
)
from prometheus_observatory.read_cache import resolve_cached_json_dict


def _check(value: dict, span: list[float] | None = None, passed: bool = True) -> dict:
    return {"value": value, "range": span, "cases": 40, "passed": passed}


def replay_file(
    tmp_path: Path, corpus_id: str, snapshot_id: str = "s", **checks: dict
) -> Path:
    payload: dict = {
        "schema_version": 1,
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "created_at": END.isoformat(),
        "coverage": _check({"share_without_author": 0.0}),
        "new_partner": _check({"difference": 0.3}, [0.2, 0.4]),
        "habit": _check({"effect": 0.5}, [0.25, 0.75]),
        "pattern": {"value": {}, "range": None, "cases": 0, "passed": False},
    }
    payload.update(checks)
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _report(session: Session, corpus_id: str, owner: int = 1, **profile) -> dict:
    ids = people(session, corpus_id)
    ignored = [ids[who] for who in profile.pop("ignored", ())]
    OwnerAssistantService(session).save_profile(
        corpus_id, participant_id=ids[owner], ignored_participant_ids=ignored, **profile
    )
    return OwnerReportService(session, clock=lambda: END).report(corpus_id)


def _measures(report: dict) -> dict[str, dict]:
    return {item["key"]: item for item in report["position"]["measures"]}


def _hand_chat() -> Chat:
    chat = Chat()
    chat.say(2, 120)
    chat.say(1, 40)
    chat.say(2, 40, minutes=1)
    mine = chat.say(1, 10, "Посмотрите новый план встречи")
    answer = chat.say(2, 10, "Хороший план", minutes=2, reply=mine)
    chat.say(3, 10, "Мне тоже нравится", minutes=3, reply=mine)
    chat.say(1, 10, "Спасибо за отзыв", minutes=4, reply=answer)
    question = chat.say(3, 5, "Кто знает где лежат ключи?")
    chat.say(1, 5, "Ключи у меня дома", minutes=5, reply=question)
    chat.say(2, 5, "Я тоже искал", minutes=6, reply=question)
    chat.say(1, 4, "Когда будет следующая встреча?")
    chat.say(1, 0.5, "Последнее сообщение без ответа")
    chat.say(2, 0)
    return chat


def test_position_counts_by_hand(db_session: Session, tmp_path: Path) -> None:
    corpus_id = _hand_chat().store(db_session, tmp_path)
    report = _report(db_session, corpus_id)
    assert next(iter(report)) == "archive_last_message_at"
    assert report["archive_last_message_at"] == END.isoformat()
    m = _measures(report)
    assert m["messages"]["mine"]["value"] == 5
    assert m["messages"]["earlier"]["value"] == 1
    assert m["people_i_replied_to"]["mine"]["value"] == 2
    assert m["people_who_replied_to_me"]["mine"]["value"] == 2
    assert m["reply_share"]["mine"] == {"value": None, "count": 1, "cases": 4}
    assert m["replies_i_left_open"]["mine"] == {"value": 1, "count": 1, "cases": 2}
    assert m["questions_asked"]["mine"]["value"] == 1
    assert m["questions_answered_first"]["mine"]["value"] == 1
    assert m["talks_continued"]["mine"]["value"] == 1
    assert "reactions_per_message" not in m
    assert report["position"]["group_note"] == TOO_FEW_PEOPLE
    assert m["messages"]["group"] is None
    assert [w["text"] for w in report["warnings"]] == [REPLAY_MISSING]


def test_group_values_need_ten_other_people(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    for who in range(1, 12):
        for index in range(10 + who):
            chat.say(who, 20 - index * 0.5, minutes=who * 15)
    chat.say(2, 0)
    corpus_id = chat.store(db_session, tmp_path)
    report = _report(db_session, corpus_id)
    m = _measures(report)
    assert report["position"]["group_size"] == 10
    group = m["messages"]["group"]
    assert group["people"] == 10 and group["q1"] <= group["median"] <= group["q3"]
    assert m["reply_share"]["mine"]["value"] == 0.0
    dumped = json.dumps(report, ensure_ascii=False)
    for who, pid in people(db_session, corpus_id).items():
        assert pid not in dumped and f"Участник {who}" not in dumped


def test_left_out_senders_and_linked_accounts(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    mine = chat.say(1, 5)
    chat.say(2, 5, minutes=1)
    chat.say(3, 5, minutes=2)
    chat.say(4, 5, minutes=3, reply=mine)
    chat.say(5, 5, minutes=4, reply=mine)
    chat.say(None, 5, minutes=5, reply=mine)
    chat.say(1, 4, type="service", action="pin_message")
    chat.say(6, 0)
    corpus_id = chat.store(db_session, tmp_path)
    ids = people(db_session, corpus_id)
    links = ParticipantIdentityService(db_session)
    links.create_account_link(
        corpus_id, participant_a_id=ids[1], participant_b_id=ids[2], reason="один человек"
    )
    links.create_account_link(
        corpus_id,
        participant_a_id=ids[1],
        participant_b_id=ids[3],
        relation_kind="same_person_suspected",
        reason="похоже",
    )
    assert active_linked_clusters(db_session, corpus_id)[ids[1]] == {ids[1], ids[2], ids[3]}
    db_session.add(ExcludedPerson(external_id="user5", checked_corpus_ids=[]))
    db_session.commit()

    report = _report(db_session, corpus_id, ignored=(4,))
    m = _measures(report)
    assert m["messages"]["mine"]["value"] == 2
    assert m["people_who_replied_to_me"]["mine"]["value"] == 0
    assert report["community"]["current"]["people_who_wrote"] == 3
    assert "unknown_authors" in {w["code"] for w in report["warnings"]}

    alone = _report(db_session, corpus_id, ignored=(4,), include_linked_accounts=False)
    assert _measures(alone)["messages"]["mine"]["value"] == 1


def test_reactions_come_from_the_snapshot(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    for index in range(10):
        chat.say(1, 10 - index * 0.5, reactions=[{"emoji": "👍", "count": 2}])
    chat.say(2, 0)
    corpus_id = chat.store(db_session, tmp_path)
    first = latest_snapshot(db_session, corpus_id)
    report = _report(db_session, corpus_id)
    assert _measures(report)["reactions_per_message"]["mine"]["value"] == 2.0

    for message in chat.messages[:10]:
        message["reactions"] = [{"emoji": "👍", "count": 5}]
    chat.store(db_session, tmp_path, corpus_id)
    service = OwnerReportService(db_session, clock=lambda: END)
    assert _measures(service.report(corpus_id))["reactions_per_message"]["mine"]["value"] == 5.0
    old = service.report(corpus_id, first)
    assert _measures(old)["reactions_per_message"]["mine"]["value"] == 2.0

    db_session.execute(
        SnapshotMessageObservation.__table__.delete().where(
            SnapshotMessageObservation.snapshot_id == first
        )
    )
    db_session.commit()
    fallback = service.report(corpus_id, first)
    assert _measures(fallback)["reactions_per_message"]["mine"]["value"] == 2.0


def test_community_signs(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    for who in range(1, 11):
        chat.say(who, 300, minutes=who)
        chat.say(who, 100, minutes=who)
    for who in range(1, 10):
        chat.say(who, 20, minutes=who)
        chat.say(who, 19, minutes=who)
    newcomer = chat.say(11, 10)
    chat.say(1, 10, minutes=30, reply=newcomer)
    chat.say(11, 9)
    chat.say(11, 8)
    chat.say(12, 7)
    chat.say(13, 0.5)
    chat.say(1, 0)
    corpus_id = chat.store(db_session, tmp_path)
    block = _report(db_session, corpus_id)["community"]
    current = block["current"]
    assert current["people_who_wrote"] == 12
    assert current["newcomers"] == 3
    assert current["newcomers_answered"] == {"value": None, "count": 1, "cases": 2}
    assert current["newcomers_unknown"] == 1
    assert current["new_in_core"] == 1
    assert current["top_ten_share"]["cases"] == 25
    assert block["earlier"]["people_who_wrote"] == 0
    assert block["goal"].startswith("Цель для сообщества")


def test_warnings_replay_and_isolation(db_session: Session, tmp_path: Path) -> None:
    corpus_id = small_chat().store(db_session, tmp_path)
    other = small_chat(901).store(db_session, tmp_path)
    service = OwnerReportService(db_session, clock=lambda: END + timedelta(days=15))
    with pytest.raises(OwnerAssistantConflict) as caught:
        service.report(corpus_id)
    assert caught.value.code == "assistant_profile_missing"
    _report(db_session, corpus_id)
    with pytest.raises(OwnerAssistantNotFound):
        service.report(corpus_id, latest_snapshot(db_session, other))

    snapshot_id = latest_snapshot(db_session, corpus_id)
    path = replay_file(tmp_path, corpus_id, snapshot_id)
    report = OwnerReportService(
        db_session, clock=lambda: END + timedelta(days=15), replay_path=path
    ).report(corpus_id)
    assert [w["text"] for w in report["warnings"]] == [STALE_WARNING]
    assert report["replay_available"] is True
    assert read_replay(other, path, snapshot_id=snapshot_id) is None
    path.write_text("{broken", encoding="utf-8")
    assert read_replay(corpus_id, path, snapshot_id=snapshot_id) is None
    path.write_text(json.dumps({"corpus_id": corpus_id}), encoding="utf-8")
    assert read_replay(corpus_id, path, snapshot_id=snapshot_id) is None
    path = replay_file(tmp_path, corpus_id, "other-snapshot")
    mismatched = OwnerReportService(
        db_session, clock=lambda: END, replay_path=path
    ).report(corpus_id)
    assert mismatched["replay_available"] is False
    assert REPLAY_MISSING in [w["text"] for w in mismatched["warnings"]]
    assert read_replay(corpus_id, path, snapshot_id=snapshot_id) is None


def test_cached_report_follows_a_rewritten_replay_file(
    db_session: Session, tmp_path: Path
) -> None:
    corpus_id = small_chat().store(db_session, tmp_path)
    _report(db_session, corpus_id)
    snapshot_id = latest_snapshot(db_session, corpus_id)
    path = replay_file(tmp_path, corpus_id, snapshot_id)
    service = OwnerReportService(db_session, clock=lambda: END, replay_path=path)
    first = resolve_cached_json_dict(service.report_cache_spec(corpus_id))
    assert COVERAGE_WARNING not in [w["text"] for w in first["warnings"]]

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["coverage"]["value"]["share_without_author"] = 0.5
    path.write_text(json.dumps(payload), encoding="utf-8")
    second = resolve_cached_json_dict(
        OwnerReportService(db_session, clock=lambda: END, replay_path=path).report_cache_spec(
            corpus_id
        )
    )
    assert COVERAGE_WARNING in [w["text"] for w in second["warnings"]]
    assert second["replay_available"] is True


def _pattern_messages(effect: bool) -> tuple[list[ChatMessage], list[int]]:
    messages: list[ChatMessage] = []
    reactions: list[int] = []
    long_text = " ".join(["слово"] * 32)
    for index in range(40):
        for who in range(8):
            is_long = index % 2 == 0
            number = len(messages)
            messages.append(
                ChatMessage(
                    str(number),
                    f"p{who}",
                    END + timedelta(minutes=number),
                    long_text if is_long else "коротко",
                )
            )
            hit = is_long if effect else (index // 2) % 2 == 0
            reactions.append(int(hit))
    messages.append(ChatMessage("x", "p0", END, long_text, forwarded=True))
    reactions.append(5)
    return messages, reactions


def test_pattern_finds_a_built_in_effect() -> None:
    messages, reactions = _pattern_messages(True)
    found = fit_pattern(messages, reactions, "p0")
    assert found["messages"] == 320
    (kind,) = found["kinds"]
    assert kind["kind"] == "long" and kind["messages"] == 160
    reaction = kind["effects"]["reaction"]
    assert reaction["effect"] == 1.0 and reaction["low"] > 0
    assert reaction["mine"] == {"count": 20, "cases": 20}
    assert "reply" not in kind["effects"]

    messages, reactions = _pattern_messages(False)
    assert fit_pattern(messages, reactions, "p0")["kinds"] == []


def test_pattern_in_the_report(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    for index in range(30):
        for who in range(1, 9):
            if index % 2 == 0:
                chat.say(
                    who,
                    60 - index,
                    "",
                    minutes=who * 20,
                    photo="photos/a.jpg",
                    reactions=[{"emoji": "👍", "count": 1}],
                )
            else:
                chat.say(who, 60 - index, "коротко", minutes=who * 20)
    chat.say(1, 0, forwarded_from="Канал")
    corpus_id = chat.store(db_session, tmp_path)
    pattern = _report(db_session, corpus_id)["pattern"]
    assert pattern["note"] == PATTERN_NOTE
    assert pattern["messages"] == 240
    assert [item["kind"] for item in pattern["kinds"]] == ["media_only"]
    assert pattern["kinds"][0]["effects"]["reaction"]["mine"] == {"count": 15, "cases": 15}

    path = replay_file(
        tmp_path,
        corpus_id,
        latest_snapshot(db_session, corpus_id),
        pattern={
            "value": {},
            "range": {"media_only": {"reaction": [-0.1, 0.2]}},
            "cases": 240,
            "passed": False,
        },
    )
    filtered = OwnerReportService(db_session, clock=lambda: END, replay_path=path)
    assert filtered.report(corpus_id)["pattern"]["kinds"] == []
