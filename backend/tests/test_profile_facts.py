from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from chat_rules.messages import ChatMessage
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Conversation,
    Corpus,
    ImportRun,
    Message,
    Participant,
    PersonMessageFact,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.gate import (
    KIND_CODE,
    KIND_FORWARDED,
    KIND_LINK,
    KIND_QUESTION,
    KIND_QUOTE,
    KIND_REPLY,
    KIND_STARTED_TALK,
    KIND_STORY,
    KIND_THANKS,
)
from prometheus_observatory.person_profiles.message_facts import (
    build_fact_payloads,
    quietest_hour_for,
    talk_ids_for,
)
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.service import (
    ProfileNotFoundError,
    get_person_profile,
    run_profile_f1,
)
from prometheus_observatory.shared_rules.own_words import activity_day
from prometheus_observatory.shared_rules.talks import group_talks


def _session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "profile-chat",
    filename: str = "export.json",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}_{filename}")
    payload = {"id": chat_id, "name": "Клуб профилей", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(
    msg_id: int,
    when: datetime,
    name: str | None,
    uid: str | None,
    text: str,
    **extra: object,
) -> dict:
    row: dict = {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }
    row.update(extra)
    return row


def _bitmap_archive(base: datetime) -> list[dict]:
    story = (
        "Я вчера ходил к реке и долго смотрел на воду. "
        "Я потом вернулся домой и записал мысли. "
        "Я утром снова вышел и встретил соседа у калитки. "
        "Мы говорили о простых вещах без спешки и без оценок. "
        "Я вечером ещё раз перечитал записи и оставил их как есть."
    )
    return [
        _msg(1, base, "Анна", "u1", "Как устроен этот разбор?"),
        _msg(
            2,
            base + timedelta(minutes=1),
            "Борис",
            "u2",
            "Спасибо, вот ссылка https://example.test/a",
            reply_to_message_id=1,
        ),
        _msg(
            3,
            base + timedelta(minutes=2),
            "Анна",
            "u1",
            "> цитата из прошлого\nсвой текст",
        ),
        _msg(4, base + timedelta(minutes=3), "Борис", "u2", "смотри `код` здесь"),
        _msg(
            5,
            base + timedelta(minutes=4),
            "Анна",
            "u1",
            "пересланный текст",
            forwarded_from="Вестник",
        ),
        _msg(6, base + timedelta(minutes=20), "Борис", "u2", story),
        _msg(7, base + timedelta(minutes=21), None, None, "Сообщение без автора."),
    ]


def test_kinds_bitmap_bits_0_to_8(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Биты", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, corpus, _bitmap_archive(base))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    facts = list(
        session.execute(
            select(PersonMessageFact, Message)
            .join(Message, Message.id == PersonMessageFact.message_id)
            .where(
                PersonMessageFact.corpus_id == corpus.id,
                PersonMessageFact.snapshot_id == snapshot_id,
            )
            .order_by(Message.external_id.asc())
        ).all()
    )
    by_ext = {message.external_id: fact for fact, message in facts}
    assert by_ext["1"].kinds & KIND_QUESTION
    assert by_ext["1"].kinds & KIND_STARTED_TALK
    assert by_ext["2"].kinds & KIND_REPLY
    assert by_ext["2"].kinds & KIND_THANKS
    assert by_ext["2"].kinds & KIND_LINK
    assert by_ext["3"].kinds & KIND_QUOTE
    assert by_ext["4"].kinds & KIND_CODE
    assert by_ext["5"].kinds & KIND_FORWARDED
    assert by_ext["5"].forwarded is True
    assert by_ext["5"].own_words == 0
    assert by_ext["6"].kinds & KIND_STORY
    assert by_ext["6"].kinds & KIND_STARTED_TALK
    assert "7" in by_ext
    assert by_ext["7"].talk_id


def test_shared_rules_talk_id_and_activity_day(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Дни", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 3, 2, 8, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, corpus, _bitmap_archive(base))
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    talks = talk_ids_for(scan.rows)
    h0 = quietest_hour_for(scan.rows)
    payloads = {item["message_id"]: item for item in build_fact_payloads(scan)}
    chat_messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=row.sent_at,
            reply_to=None,
            topic=row.conversation_id,
        )
        for row in scan.rows
    ]
    grouped = group_talks(chat_messages)
    expected_talk = {}
    for talk in grouped:
        for message_id in talk.message_ids:
            expected_talk[message_id] = talk.id
    for row in scan.rows:
        assert talks[row.message_id] == expected_talk[row.message_id]
        assert payloads[row.message_id]["talk_id"] == talks[row.message_id]
        assert payloads[row.message_id]["day"] == activity_day(row.sent_at, h0)


def test_unresolved_sender_keeps_fact_row(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Ценз", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 3, 3, 9, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, corpus, _bitmap_archive(base))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    unresolved = session.execute(
        select(Message).where(Message.sender_id.is_(None))
    ).scalars().all()
    assert unresolved
    fact = session.execute(
        select(PersonMessageFact).where(
            PersonMessageFact.snapshot_id == snapshot_id,
            PersonMessageFact.message_id == unresolved[0].id,
        )
    ).scalar_one()
    assert fact.corpus_id == corpus.id


def test_html_archive_sets_fact_tracks_off(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="HTML", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 3, 4, 10, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, corpus, _bitmap_archive(base))
    conversation = session.execute(
        select(Conversation).where(Conversation.corpus_id == corpus.id)
    ).scalar_one()
    conversation.platform = "telegram_html"
    session.commit()
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    assert scan.html_without_spans is True
    assert scan.fact_tracks_off is True
    summary = run_profile_f1(session, corpus.id, snapshot_id)
    assert summary["summary"]["html_without_spans"] is True
    assert summary["summary"]["fact_tracks_off"] is True


def test_merged_archive_keeps_fact_tracks_on(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Склейка", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 3, 5, 11, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, corpus, _bitmap_archive(base))
    run = session.execute(
        select(ImportRun).where(
            ImportRun.corpus_id == corpus.id, ImportRun.snapshot_id == snapshot_id
        )
    ).scalar_one()
    run.checkpoint = {**(run.checkpoint or {}), "import_mode": "merged_export"}
    session.commit()
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    assert scan.merged_archive is True
    assert scan.html_without_spans is False
    assert scan.fact_tracks_off is False
    summary = run_profile_f1(session, corpus.id, snapshot_id)
    assert summary["summary"]["fact_tracks_off"] is False


def test_cross_corpus_snapshot_is_rejected(tmp_path: Path) -> None:
    session = _session()
    first = Corpus(name="Первый", language="ru")
    second = Corpus(name="Второй", language="ru")
    session.add_all([first, second])
    session.commit()
    base = datetime(2025, 3, 6, 12, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, first, _bitmap_archive(base), chat_id="one")
    try:
        scan_snapshot(session, second.id, snapshot_id)
        raise AssertionError("foreign snapshot must fail")
    except LookupError:
        pass
    run_profile_f1(session, first.id, snapshot_id)
    session.commit()
    person = session.execute(
        select(Participant).where(Participant.corpus_id == first.id)
    ).scalars().first()
    assert person is not None
    try:
        get_person_profile(session, second.id, snapshot_id, person.id)
        raise AssertionError("foreign corpus profile must fail")
    except ProfileNotFoundError:
        pass


def test_pythonhashseed_fact_digest(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Хэш", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 3, 7, 13, 0, tzinfo=UTC)
    snapshot_id = _import_json(session, tmp_path, corpus, _bitmap_archive(base))
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    payloads = {item["message_id"]: item for item in build_fact_payloads(scan)}
    digest = hashlib.sha256(
        json.dumps(
            [
                {
                    "day": payloads[row.message_id]["day"],
                    "own_words": payloads[row.message_id]["own_words"],
                    "forwarded": payloads[row.message_id]["forwarded"],
                    "kinds": payloads[row.message_id]["kinds"],
                }
                for row in scan.rows
            ],
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    script = r"""
import hashlib, json, sys, io
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import Base, Corpus
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.message_facts import build_fact_payloads
from prometheus_observatory.person_profiles.scan import scan_snapshot

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Base.metadata.create_all(engine)
session = Session(engine, expire_on_commit=False)
corpus = Corpus(name="Хэш", language="ru")
session.add(corpus)
session.commit()
messages = json.loads(sys.argv[1])
store = ContentAddressedStore(Path(sys.argv[2]))
payload = {"id": "profile-chat", "name": "Клуб профилей", "messages": messages}
obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
result = ImportService(session).import_object(
    corpus, obj, "export.json", "application/json", "telegram"
)
session.commit()
scan = scan_snapshot(session, corpus.id, result.snapshot_id)
payloads = {item["message_id"]: item for item in build_fact_payloads(scan)}
rows = [
    {
        "day": payloads[row.message_id]["day"],
        "own_words": payloads[row.message_id]["own_words"],
        "forwarded": payloads[row.message_id]["forwarded"],
        "kinds": payloads[row.message_id]["kinds"],
    }
    for row in scan.rows
]
encoded = json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8")
print(hashlib.sha256(encoded).hexdigest())
"""
    env_base = os.environ.copy()
    env_base["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    messages = json.dumps(_bitmap_archive(base), ensure_ascii=False)
    digests = []
    for seed in ("1", "2", "random"):
        env = env_base.copy()
        env["PYTHONHASHSEED"] = seed
        completed = subprocess.run(
            [sys.executable, "-c", script, messages, str(tmp_path / f"store_seed_{seed}")],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        digests.append(completed.stdout.strip())
    assert digests[0] == digests[1] == digests[2] == digest
