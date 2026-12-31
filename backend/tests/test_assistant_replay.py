"""Replay checks on invented archives only."""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from mcp_archive import ANNA, ARCHIVE, BORIS, VERA, import_archive
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage
from prometheus_observatory.assistant_replay import (
    CHECK_KEYS,
    LoadedArchive,
    check_coverage,
    check_desk_wait,
    check_digest_shape,
    check_habit,
    check_helpers,
    check_new_partner,
    check_newcomers,
    check_pattern,
    check_returns,
    check_talk_gap,
    dumps_replay,
    evaluate_archive,
    load_archive,
    open_replay_engine,
    run_replay,
)
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import Corpus, CorpusSnapshot, Participant
from prometheus_observatory.object_store import ContentAddressedStore

T0 = datetime(2025, 1, 1, 10, tzinfo=UTC)
WORDS = (
    "альфа",
    "бета",
    "гамма",
    "дельта",
    "эпсилон",
    "дзета",
    "эта",
    "тета",
    "йота",
    "каппа",
)
NAMES = tuple(f"Человек{index}" for index in range(1, 13))
SENDER_IDS = {name: f"u{index}" for index, name in enumerate(NAMES, start=1)}


def _msg(
    ident: int,
    sender: str | None,
    minutes: float,
    text: str = "нейтральная фраза без вопроса тут",
    reply_to: int | None = None,
    **kwargs: object,
) -> ChatMessage:
    return ChatMessage(
        str(ident),
        sender,
        T0 + timedelta(minutes=minutes),
        text,
        None if reply_to is None else str(reply_to),
        **kwargs,  # type: ignore[arg-type]
    )


def _archive(messages: list[ChatMessage], reactions: list[int] | None = None) -> LoadedArchive:
    ordered = sorted(messages, key=lambda message: (message.at, int(message.id)))
    counts = reactions if reactions is not None else [0] * len(ordered)
    return LoadedArchive("corpus", "snapshot", tuple(ordered), tuple(counts), 0, frozenset())


def _shuffle_senders(messages: list[ChatMessage], seed: int = 2) -> list[ChatMessage]:
    senders = [message.sender for message in messages]
    random.Random(seed).shuffle(senders)
    return [
        ChatMessage(
            message.id,
            sender,
            message.at,
            message.text,
            message.reply_to,
            message.topic,
            message.forwarded,
            message.media,
        )
        for message, sender in zip(messages, senders, strict=True)
    ]


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _words_of(text: str) -> set[str]:
    tokens = re.findall(r"\w+", text, flags=re.UNICODE)
    return {token.lower() for token in tokens if len(token) >= 4}


def generate_rows(seed: int, count: int, *, shuffle_senders: bool = False) -> list[dict]:
    rng = random.Random(seed)
    rows: list[dict] = []
    moment = T0
    last_by: dict[str, int] = {}
    for index in range(1, count + 1):
        sender = NAMES[index % len(NAMES)]
        if index > 90 and index % 17 == 0:
            sender = NAMES[0]
            moment += timedelta(hours=30)
        else:
            moment += timedelta(minutes=rng.randint(2, 8))
        word = WORDS[index % len(WORDS)]
        text = f"{word} сообщение номер {index} для проверки правила"
        reply = None
        if sender in last_by and rng.random() < 0.35:
            other = last_by[NAMES[(index + 3) % len(NAMES)]]
            reply = other if rng.random() < 0.5 else last_by[sender]
        if index % 11 == 0:
            text = f"кто знает где лежит {word} сегодня?"
        if index % 19 == 0:
            text = "спасибо большое за подробный ответ коллеги"
        if index % 23 == 0:
            text = " ".join([word] * 32)
        last_by[sender] = index
        row = {
            "id": index,
            "type": "message",
            "date": moment.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
            "from": sender,
            "from_id": SENDER_IDS[sender],
            "text": text,
        }
        if reply is not None:
            row["reply_to_message_id"] = reply
        if index % 13 == 0:
            row["reactions"] = [{"emoji": "👍", "count": 2}]
        if index == count // 2:
            row["from"] = None
            row["from_id"] = None
        rows.append(row)
    if shuffle_senders:
        senders = [(row.get("from"), row.get("from_id")) for row in rows]
        rng.shuffle(senders)
        for row, (name, ident) in zip(rows, senders, strict=True):
            row["from"] = name
            row["from_id"] = ident
    return rows


def import_rows(tmp_path: Path, rows: list[dict]) -> tuple[Session, str, Path]:
    db_path = tmp_path / "replay.db"
    engine = create_configured_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    corpus = Corpus(name="Клуб", language="ru")
    session.add(corpus)
    session.commit()
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(
        io.BytesIO(
            json.dumps(
                {"id": 701, "name": "Клуб", "messages": rows}, ensure_ascii=False
            ).encode()
        )
    )
    ImportService(session).import_object(
        corpus, stored, "archive.json", "application/json", "telegram"
    )
    return session, corpus.id, db_path


def test_mcp_archive_output_has_no_names_or_message_words(tmp_path: Path) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    snapshot_id = session.scalars(select(CorpusSnapshot.id)).one()
    archive = load_archive(session, corpus_id, snapshot_id)
    payload = evaluate_archive(archive)
    blob = dumps_replay(payload)
    for name in (ANNA, BORIS, VERA, "Клуб"):
        assert name not in blob
    for row in ARCHIVE:
        for word in _words_of(row[4]):
            assert word not in blob.lower()
    for key in CHECK_KEYS:
        assert set(payload[key]) >= {"value", "range", "cases", "passed"}
    session.close()


def test_two_runs_write_the_same_file(tmp_path: Path) -> None:
    rows = generate_rows(7, 420)
    session, corpus_id, db_path = import_rows(tmp_path, rows)
    session.close()
    url = f"sqlite:///{db_path}"
    first = tmp_path / "one.json"
    second = tmp_path / "two.json"
    run_replay(url, corpus_id, out=first)
    run_replay(url, corpus_id, out=second)
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


def test_sqlite_open_is_read_only_and_creates_no_folders(tmp_path: Path) -> None:
    folder = tmp_path / "db"
    folder.mkdir()
    rows = generate_rows(3, 400)
    session, corpus_id, db_path = import_rows(folder, rows)
    session.close()
    before = _file_digest(db_path)
    listing = sorted(path.name for path in folder.iterdir())
    engine = open_replay_engine(f"sqlite:///{db_path}")
    with engine.connect() as connection:
        connection.exec_driver_sql("select 1")
    engine.dispose()
    run_replay(f"sqlite:///{db_path}", corpus_id, out=tmp_path / "out.json")
    assert _file_digest(db_path) == before
    assert sorted(path.name for path in folder.iterdir()) == listing
    wal = Path(str(db_path) + "-wal")
    shm = Path(str(db_path) + "-shm")
    assert wal.exists() == ("replay.db-wal" in listing)
    assert shm.exists() == ("replay.db-shm" in listing)


def test_ignore_participant_changes_person_counts(tmp_path: Path) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    snapshot_id = session.scalars(select(CorpusSnapshot.id)).one()
    anna = session.scalars(select(Participant.id).where(Participant.display_name == ANNA)).one()
    full = evaluate_archive(load_archive(session, corpus_id, snapshot_id))
    ignored = evaluate_archive(load_archive(session, corpus_id, snapshot_id, [anna]))
    assert full["coverage"]["cases"] == ignored["coverage"]["cases"]
    assert full["returns"]["cases"] >= ignored["returns"]["cases"]
    session.close()


def test_coverage_warns_when_many_messages_have_no_author() -> None:
    known = [_msg(index, "p1" if index % 2 else "p2", index) for index in range(1, 21)]
    unknown = [_msg(index, None, index) for index in range(21, 31)]
    failed = check_coverage(_archive(known + unknown))
    passed = check_coverage(_archive(known + unknown[:1]))
    assert failed["passed"] is False
    assert passed["passed"] is True
    assert failed["value"]["share_without_author"] > 0.10


def test_returns_fail_when_heavy_returns_are_rare() -> None:
    messages = [_msg(1, "p1", 0), _msg(2, "p1", 60 * 30)]
    result = check_returns(messages, messages[-1].at)
    assert result["cases"] == 1
    assert result["passed"] is False


def test_talk_gap_and_digest_find_the_replied_talk() -> None:
    messages: list[ChatMessage] = []
    ident = 1
    messages.append(_msg(ident, "returner", 0, "старое сообщение человека тут"))
    ident += 1
    for step in range(120):
        sender = f"p{step % 6}"
        messages.append(_msg(ident, sender, 10 + step, f"тема разговора шаг {step} текст"))
        ident += 1
    target = ident - 1
    messages.append(_msg(ident, "returner", 10 + 120 + 60 * 26, "вернулся и отвечаю на тему"))
    reply_id = ident
    ident += 1
    messages.append(
        _msg(ident, "returner", 10 + 120 + 60 * 26 + 5, "отвечаю на пропущенное", reply_to=target)
    )
    now = messages[-1].at
    talk = check_talk_gap(messages, now)
    digest = check_digest_shape(messages, now, 10)
    assert talk["cases"] >= 1
    assert talk["value"]["best_share"] == 1
    assert digest["value"]["share_shown"] == 1
    _ = reply_id


def test_desk_wait_counts_silent_open_questions() -> None:
    messages = []
    ident = 1
    start = 0
    for _week in range(8):
        messages.append(
            _msg(ident, "asker", start, "кто знает где ключи от зала сегодня?", None)
        )
        ident += 1
        start += 60 * 24 * 7
        messages.append(_msg(ident, "other", start - 60, "обычная реплика без вопроса здесь"))
        ident += 1
    now = T0 + timedelta(minutes=start + 60 * 24 * 4)
    messages.append(_msg(ident, "other", start + 60 * 24 * 4, "последняя реплика архива здесь"))
    result = check_desk_wait(messages, now)
    assert result["value"]["60"]["cases"] >= 1
    assert result["value"]["60"]["per_week"] > 0
    hour = result["value"]["60"]
    later = hour["share_answered_later"]
    expected = 1 <= hour["per_week"] <= 14 and (later is None or later <= 0.25)
    assert result["passed"] is expected


def test_helpers_prefers_last_writers_when_they_answer() -> None:
    messages: list[ChatMessage] = []
    ident = 1
    helpers = ["h1", "h2", "h3", "h4", "h5", "h6"]
    minute = 0
    for _day in range(12):
        for helper in helpers:
            messages.append(_msg(ident, helper, minute, "обычная реплика помощника здесь"))
            ident += 1
            minute += 40
        messages.append(_msg(ident, "asker", minute, "кто знает где лежит отчёт сегодня?"))
        question = ident
        ident += 1
        minute += 50
        messages.append(
            _msg(ident, "h6", minute, "вот ответ на вопрос про отчёт", reply_to=question)
        )
        ident += 1
        minute += 60 * 24
    result = check_helpers(messages, frozenset(), random.Random(1))
    assert result["cases"] >= 1
    assert result["value"]["last_writers"] >= result["value"]["chance"]


def test_new_partner_uses_rank_new_partners() -> None:
    messages: list[ChatMessage] = []
    ident = 1
    people = [f"p{index}" for index in range(8)]
    minute = 0
    for _day in range(80):
        for person in people:
            reply = None
            if person != "p0" and messages:
                reply = ident - 1
            messages.append(_msg(ident, person, minute, "ежедневная реплика человека здесь", reply))
            ident += 1
            minute += 30
        minute += 60
    now = messages[-1].at + timedelta(days=1)
    result = check_new_partner(messages, frozenset(), now, random.Random(1))
    assert "share" in result["value"]
    low = None if result["range"] is None else result["range"][0]
    assert result["passed"] is (low is not None and low > 0.10)


def _return_archive() -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    ident = 1
    minute = 0
    people = [f"p{index}" for index in range(8)]
    messages.append(_msg(ident, "ret", minute))
    ident += 1
    for _cycle in range(8):
        minute += 10
        for step in range(120):
            messages.append(
                _msg(ident, people[step % 8], minute, f"тема разговора шаг {step} текст")
            )
            ident += 1
            minute += 12
        target = ident - 1
        minute += 30
        messages.append(_msg(ident, "ret", minute, "вернулся и смотрит чат"))
        ident += 1
        minute += 5
        messages.append(_msg(ident, "ret", minute, "отвечаю на пропущенное", target))
        ident += 1
        minute += 60
    return messages


def _desk_archive() -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    ident = 1
    minute = 0
    others = [f"p{index}" for index in range(8)]
    for _week in range(26):
        messages.append(_msg(ident, "asker", minute, "кто знает где ключи от зала сегодня?"))
        ident += 1
        minute += 10
        for other in others:
            messages.append(_msg(ident, other, minute, "обычная реплика без вопроса здесь"))
            ident += 1
            minute += 5
        for extra in range(8):
            messages.append(
                _msg(ident, others[extra], minute, "дневная реплика без вопроса здесь")
            )
            ident += 1
            minute += 20
        minute += 60 * 24 * 7
    messages.append(_msg(ident, "p0", minute + 60 * 24 * 4, "последняя реплика архива здесь"))
    return messages


def _helper_archive() -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    ident = 1
    minute = 0
    helpers = ["h1", "h2", "h3", "h4", "h5", "h6", "h7"]
    for _day in range(50):
        for helper in helpers:
            messages.append(_msg(ident, helper, minute, "обычная реплика помощника здесь"))
            ident += 1
            minute += 40
        question = ident
        messages.append(_msg(ident, "asker", minute, "кто знает где лежит отчёт сегодня?"))
        ident += 1
        minute += 50
        messages.append(_msg(ident, "h7", minute, "вот ответ на вопрос про отчёт", question))
        ident += 1
        minute += 60 * 24
    return messages


def _partner_archive() -> list[ChatMessage]:
    people = ["me"] + [f"p{index}" for index in range(12)]
    messages: list[ChatMessage] = []
    ident = 1
    last: dict[str, int] = {}
    for day in range(120):
        minute = day * 24 * 60
        for index, person in enumerate(people):
            reply = None
            if person != "me" and 1 <= index <= 4:
                partner = people[5 + (day + index) % 8]
                reply = last.get(partner)
            messages.append(_msg(ident, person, minute + index, reply_to=reply))
            last[person] = ident
            ident += 1
        if day >= 56:
            for offset, star in enumerate(people[1:5]):
                messages.append(
                    _msg(
                        ident,
                        star,
                        minute + 30 + offset,
                        "ответ человеку после паузы тут",
                        last.get("me"),
                    )
                )
                last[star] = ident
                ident += 1
    return messages


def _habit_archive() -> list[ChatMessage]:
    people = [f"p{index}" for index in range(8)]
    messages: list[ChatMessage] = []
    ident = 1
    last: dict[str, int] = {}
    for month in range(6):
        base = month * 29 * 24 * 60
        width = {person: 1 + ((index + month) % 4) for index, person in enumerate(people)}
        moment = base
        for step in range(22):
            for index, person in enumerate(people):
                partners = [people[(index + hop + 1) % 8] for hop in range(width[person])]
                partner = partners[step % width[person]]
                messages.append(
                    _msg(
                        ident,
                        person,
                        moment,
                        "ежемесячная реплика человека здесь",
                        last.get(partner),
                    )
                )
                last[person] = ident
                ident += 1
                moment += 25
        if month > 0:
            previous = {
                person: 1 + ((index + (month - 1)) % 4) for index, person in enumerate(people)
            }
            moment = base + 22 * 8 * 25 + 40
            for other_index, other in enumerate(people):
                respondents = [
                    people[(other_index + hop + 1) % 8] for hop in range(previous[other])
                ]
                for person in respondents:
                    messages.append(
                        _msg(
                            ident,
                            person,
                            moment,
                            "ответ после общительного месяца",
                            last.get(other),
                        )
                    )
                    last[person] = ident
                    ident += 1
                    moment += 3
    return messages


def _pattern_archive() -> tuple[list[ChatMessage], list[int]]:
    people = [f"p{index}" for index in range(10)]
    messages: list[ChatMessage] = []
    reactions: list[int] = []
    ident = 1
    minute = 0
    long_text = " ".join(["слово"] * 32)
    for step in range(40):
        for person in people:
            is_long = step % 2 == 0
            messages.append(
                _msg(ident, person, minute, long_text if is_long else "короткая фраза тут ещё")
            )
            reactions.append(2 if is_long else 0)
            ident += 1
            minute += 10
    return messages, reactions


def _newcomer_archive() -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    ident = 1
    minute = 0
    for _day in range(100):
        for speaker in range(5):
            messages.append(
                _msg(ident, f"old{speaker}", minute, "старое сообщение человека тут")
            )
            ident += 1
            minute += 60
        minute += 60 * 18
    start = minute + 10
    for index in range(12):
        first = ident
        messages.append(_msg(ident, f"new{index}", start, "первое сообщение новичка здесь"))
        ident += 1
        messages.append(
            _msg(ident, "old0", start + 30, "ответ новичку на первое сообщение", first)
        )
        ident += 1
        messages.append(
            _msg(ident, f"new{index}", start + 60 * 24 * 3, "новичок написал снова потом")
        )
        ident += 1
        start += 60 * 24 * 4
    messages.append(_msg(ident, "old0", start + 60 * 24 * 40, "поздняя реплика старого человека"))
    return messages


def test_seeded_checks_find_effects_and_lose_them_after_sender_shuffle() -> None:
    coverage_messages = [
        _msg(index, None if index % 20 == 0 else f"p{index % 8}", index)
        for index in range(1, 401)
    ]
    coverage = check_coverage(_archive(coverage_messages))
    shuffled_coverage = check_coverage(_archive(_shuffle_senders(coverage_messages)))
    assert coverage["value"]["share_without_author"] == 0.05
    assert coverage["passed"] is True
    assert shuffled_coverage["value"]["share_without_author"] == 0.05

    returns = _return_archive()
    now = returns[-1].at
    found_returns = check_returns(returns, now)
    mixed_returns = check_returns(_shuffle_senders(returns), now)
    assert found_returns["cases"] >= 8
    assert found_returns["value"]["share_over_100_missed"] == 1
    assert mixed_returns["cases"] < found_returns["cases"]

    talk = check_talk_gap(returns, now)
    mixed_talk = check_talk_gap(_shuffle_senders(returns), now)
    assert talk["cases"] >= 8
    assert talk["passed"] is True
    assert mixed_talk["cases"] == 0
    assert mixed_talk["passed"] is False

    digest = check_digest_shape(returns, now, int(talk["_chosen_gap"]))
    mixed_digest = check_digest_shape(
        _shuffle_senders(returns), now, int(talk["_chosen_gap"])
    )
    assert digest["cases"] >= 8
    assert digest["passed"] is True
    assert mixed_digest["cases"] == 0
    assert mixed_digest["passed"] is False

    desk_messages = _desk_archive()
    desk_now = desk_messages[-1].at
    desk = check_desk_wait(desk_messages, desk_now)
    mixed_desk = check_desk_wait(_shuffle_senders(desk_messages), desk_now)
    assert desk["value"]["60"]["cases"] >= 20
    assert mixed_desk["value"]["60"]["cases"] < desk["value"]["60"]["cases"]

    helpers = _helper_archive()
    found_helpers = check_helpers(helpers, frozenset(), random.Random(1))
    mixed_helpers = check_helpers(_shuffle_senders(helpers), frozenset(), random.Random(1))
    assert found_helpers["cases"] >= 1
    assert found_helpers["value"]["last_writers"] == 1
    assert mixed_helpers["value"]["last_writers"] < found_helpers["value"]["last_writers"]

    partners = _partner_archive()
    partner_now = partners[-1].at
    found_partners = check_new_partner(partners, frozenset(), partner_now, random.Random(1))
    mixed_partners = check_new_partner(
        _shuffle_senders(partners), frozenset(), partner_now, random.Random(1)
    )
    assert found_partners["cases"] >= 1
    assert found_partners["passed"] is True
    assert mixed_partners["passed"] is False

    habit_messages = _habit_archive()
    habit_now = habit_messages[-1].at
    habit = check_habit(habit_messages, habit_now)
    mixed_habit = check_habit(_shuffle_senders(habit_messages), habit_now)
    assert habit["cases"] >= 8
    assert habit["passed"] is True
    assert habit["value"]["effect"] > 0
    assert mixed_habit["passed"] is False

    pattern_messages, reactions = _pattern_archive()
    pattern = check_pattern(pattern_messages, reactions)
    mixed_pattern = check_pattern(_shuffle_senders(pattern_messages), reactions)
    mixed_reactions = reactions[:]
    random.Random(2).shuffle(mixed_reactions)
    lost_pattern = check_pattern(pattern_messages, mixed_reactions)
    assert pattern["passed"] is True
    assert pattern["value"]["long"]["reaction"] == 1
    assert mixed_pattern["value"]["long"]["reaction"] == 1
    assert lost_pattern["passed"] is False

    newcomers = _newcomer_archive()
    found_newcomers = check_newcomers(newcomers, newcomers[-1].at)
    mixed_newcomers = check_newcomers(_shuffle_senders(newcomers), newcomers[-1].at)
    assert found_newcomers["value"]["newcomers"] == 12
    assert found_newcomers["value"]["answered_within_24h"] == 12
    assert mixed_newcomers["value"]["answered_within_24h"] < 12

    for archive in (
        coverage_messages,
        returns,
        desk_messages,
        helpers,
        partners,
        habit_messages,
        pattern_messages,
        newcomers,
    ):
        assert 400 <= len(archive) <= 2000


def test_newcomers_count_people_after_the_first_ninety_days() -> None:
    messages = [_msg(1, "old", 0), _msg(2, "old", 60 * 24 * 10)]
    start = 60 * 24 * 100
    messages.append(_msg(3, "new", start, "первое сообщение новичка здесь"))
    messages.append(_msg(4, "old", start + 30, "ответ новичку на первое сообщение", reply_to=3))
    messages.append(_msg(5, "new", start + 60 * 24 * 3, "новичок написал снова потом"))
    messages.append(_msg(6, "old", start + 60 * 24 * 40, "поздняя реплика старого человека"))
    result = check_newcomers(messages, messages[-1].at)
    assert result["value"]["newcomers"] == 1
    assert result["value"]["answered_within_24h"] == 1
    assert result["value"]["wrote_again"] == 1
    assert result["passed"] is True


def test_generated_archive_effect_beats_shuffle(tmp_path: Path) -> None:
    rows = generate_rows(11, 800)
    session, corpus_id, _db = import_rows(tmp_path / "effect", rows)
    snapshot_id = session.scalars(select(CorpusSnapshot.id)).one()
    effect = evaluate_archive(load_archive(session, corpus_id, snapshot_id))
    session.close()
    shuffled_rows = generate_rows(11, 800, shuffle_senders=True)
    session, corpus_id, _db = import_rows(tmp_path / "shuffle", shuffled_rows)
    snapshot_id = session.scalars(select(CorpusSnapshot.id)).one()
    shuffled = evaluate_archive(load_archive(session, corpus_id, snapshot_id))
    session.close()
    assert effect["coverage"]["cases"] == 800
    assert shuffled["coverage"]["cases"] == 800
    assert effect["returns"]["cases"] >= shuffled["returns"]["cases"]


def test_cli_default_keys_and_missing_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    session.close()
    db = tmp_path / "questions.db"
    out = tmp_path / "assistant_replay.json"
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from run_assistant_replay import main

    code = main(
        [
            "--database-url",
            f"sqlite:///{db}",
            "--corpus-id",
            corpus_id,
            "--out",
            str(out),
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert "consent" not in payload
    missing = main(
        ["--database-url", f"sqlite:///{db}", "--corpus-id", "missing", "--out", str(out)]
    )
    assert missing == 2


def test_cli_records_g_data_in_the_replay_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    session.close()
    db = tmp_path / "questions.db"
    out = tmp_path / "assistant_replay.json"
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from run_assistant_replay import main

    code = main(
        [
            "--database-url",
            f"sqlite:///{db}",
            "--corpus-id",
            corpus_id,
            "--out",
            str(out),
            "--record-consent",
            "G-DATA",
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["consent"]["gate"] == "G-DATA"
    assert payload["consent"]["recorded_at"]
    blob = out.read_text(encoding="utf-8")
    for name in (ANNA, BORIS, VERA, "Клуб"):
        assert name not in blob


def test_synthetic_hundred_thousand_messages_finish_within_a_minute(tmp_path: Path) -> None:
    rows = []
    moment = T0
    names = [f"Человек{index}" for index in range(40)]
    sender_ids = {name: f"u{index}" for index, name in enumerate(names, start=1)}
    for index in range(1, 100_001):
        sender = names[index % 40]
        moment += timedelta(minutes=10)
        if index % 2500 == 0:
            moment += timedelta(hours=30)
        text = (
            "кто знает ответ на вопрос сегодня?"
            if index % 29 == 0
            else "обычная реплика чата здесь"
        )
        row = {
            "id": index,
            "type": "message",
            "date": moment.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
            "from": sender,
            "from_id": sender_ids[sender],
            "text": text,
        }
        if index > 1 and index % 7 == 0:
            row["reply_to_message_id"] = index - 1
        if index % 17 == 0:
            row["reactions"] = [{"emoji": "👍", "count": 1}]
        rows.append(row)
    session, corpus_id, db_path = import_rows(tmp_path, rows)
    session.close()
    out = tmp_path / "assistant_replay.json"
    started = time.perf_counter()
    payload = run_replay(f"sqlite:///{db_path}", corpus_id, out=out)
    elapsed = time.perf_counter() - started
    assert payload["coverage"]["cases"] == 100_000
    assert out.is_file()
    assert elapsed < 60
    print(f"full_path_100k_seconds={elapsed:.3f}")


@pytest.mark.skipif(
    not os.environ.get("HETAIRA_POSTGRES_TEST_URL"),
    reason="HETAIRA_POSTGRES_TEST_URL is not configured",
)
def test_postgres_replay_reads_invented_archive(tmp_path: Path) -> None:
    url = os.environ["HETAIRA_POSTGRES_TEST_URL"]
    engine = create_configured_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    corpus = Corpus(name="Клуб", language="ru")
    session.add(corpus)
    session.commit()
    messages = []
    for ext_id, sent_at, sender, reply_to, body in ARCHIVE:
        message = {
            "id": ext_id,
            "type": "message",
            "date": f"{sent_at}:00+00:00",
            "from": sender,
            "from_id": {
                "Анна Петрова": "u1",
                "Борис Ильин": "u2",
                "Вера Соколова": "u3",
            }.get(sender or ""),
            "text": body,
        }
        if reply_to is not None:
            message["reply_to_message_id"] = reply_to
        messages.append(message)
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(
        io.BytesIO(
            json.dumps(
                {"id": 702, "name": "Клуб", "messages": messages}, ensure_ascii=False
            ).encode()
        )
    )
    ImportService(session).import_object(
        corpus, stored, "archive.json", "application/json", "telegram"
    )
    payload = evaluate_archive(load_archive(session, corpus.id))
    blob = dumps_replay(payload)
    assert ANNA not in blob
    session.close()
    engine.dispose()
