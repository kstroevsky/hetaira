"""People who reacted: named by Telegram, kept by the import, removed with the person."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from prometheus_observatory.excluded_people import ExcludedPeopleService
from prometheus_observatory.importers.merger import (
    ExportInput,
    ExportMergeService,
    load_merged_telegram_json,
    normalize_reactions,
    reactions_hash,
    write_merged_telegram_json,
)
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Corpus,
    ExcludedPerson,
    Message,
    ParticipantIdentity,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotReactionEvent,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.reactions import extract_reactors
from prometheus_observatory.slicing import CorpusSliceService
from prometheus_observatory.snapshot_reactors import backfill_reactors

START = datetime(2026, 1, 5, 7, 0, tzinfo=UTC)
LOCAL = timedelta(hours=3)  # the computer that made the export
UNKNOWN = "cemoji:unknown"


def person(number: int, minutes: int = 5) -> dict[str, Any]:
    local = (START + LOCAL + timedelta(minutes=minutes)).replace(tzinfo=None)
    return {"from": f"Имя{number}", "from_id": f"user{number}", "date": local.isoformat()}


def like(count: int, *people: int, emoji: str = "👍") -> dict[str, Any]:
    found: dict[str, Any] = {"type": "emoji", "count": count, "emoji": emoji}
    return {**found, "recent": [person(number) for number in people]} if people else found


def custom(path: str, count: int = 1) -> dict[str, Any]:
    return {"type": "custom_emoji", "count": count, "document_id": path}


def export(path: Path, reactions: dict[int, list[dict[str, Any]]], **extra: Any) -> Path:
    """Message N is written by person N, N minutes after the start."""
    rows = []
    for number, found in reactions.items():
        moment = START + timedelta(minutes=number)
        rows.append(
            {
                "id": number,
                "type": "message",
                "date": (moment + LOCAL).replace(tzinfo=None).isoformat(),
                "date_unixtime": str(int(moment.timestamp())),
                "from": f"Имя{number}",
                "from_id": f"user{number}",
                "text": f"Сообщение {number}",
                "reactions": found,
                **extra,
            }
        )
    path.write_text(json.dumps({"id": 5, "name": "Чат", "messages": rows}), "utf-8")
    return path


@pytest.fixture
def corpus(db_session: Session) -> Corpus:
    corpus = Corpus(name="Чат", language="ru")
    db_session.add(corpus)
    db_session.commit()
    return corpus


def load(session: Session, corpus: Corpus, path: Path) -> Any:
    store = ContentAddressedStore(path.parent / "store")
    with path.open("rb") as handle:
        stored = store.put_stream(handle)
    return ImportService(session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )


def merge(session: Session, corpus: Corpus, *paths: Path) -> Any:
    return ImportService(session).import_merged_exports(
        corpus,
        [ExportInput(path) for path in paths],
        store=ContentAddressedStore(paths[0].parent / "store"),
    )


def rows(session: Session, snapshot_id: str) -> list[tuple[str, str, str]]:
    return [
        tuple(row)
        for row in session.execute(
            select(
                Message.external_id,
                SnapshotMessageReactor.reaction_key,
                SnapshotMessageReactor.reactor_external_id,
            )
            .join(Message, Message.id == SnapshotMessageReactor.message_id)
            .where(SnapshotMessageReactor.snapshot_id == snapshot_id)
            .order_by(
                Message.external_id,
                SnapshotMessageReactor.reaction_key,
                SnapshotMessageReactor.reactor_external_id,
            )
        )
    ]


# What one reaction says


def test_a_reaction_without_a_known_kind_keeps_its_count() -> None:
    found = normalize_reactions(
        [
            custom("", 4),
            custom("(unavailable)", 2),
            {"type": "paid", "count": 3},
            like(5, 1, 2),
            {"count": 9},
        ]
    )
    assert found == [
        {"emoji": UNKNOWN, "count": 2, "type": "custom_emoji", "kind_missing": True},
        {"emoji": UNKNOWN, "count": 4, "type": "custom_emoji", "kind_missing": True},
        {"emoji": "⭐", "count": 3, "type": "paid"},
        {"emoji": "👍", "count": 5, "type": "emoji", "listed": 2},
    ]
    assert normalize_reactions(found) == found


def test_names_do_not_change_the_hash_of_older_archives() -> None:
    before = [{"emoji": "👍", "count": 5, "type": "emoji"}]
    assert reactions_hash(before) == (
        "e2f978650d5633283d36a02e8d9426984761c60d69676519d08c6e306bc8b2ee"
    )
    assert reactions_hash(normalize_reactions([like(5, 1, 2)])) == reactions_hash(before)


def test_the_time_of_a_reaction_is_on_the_clock_of_the_message() -> None:
    local = (START + LOCAL).replace(tzinfo=None).isoformat()
    broken = {"from": None, "from_id": "user8", "date": "вчера"}
    raw = [{**like(9, 7), "recent": [person(7), person(7), broken, {"from": None}, "x"]}]
    named, no_date = extract_reactors(raw, sent_at=START, local=local)
    assert (named.external_id, named.reacted_at) == ("user7", START + timedelta(minutes=5))
    assert (no_date.external_id, no_date.reacted_at) == ("user8", None)


# Merging exports


def test_people_named_in_any_export_stay(tmp_path: Path) -> None:
    older = export(
        tmp_path / "a.json", {1: [like(3, 1, 2, 3)], 2: [like(2, 1, 2)], 3: [like(1, 4)]}
    )
    newer = export(tmp_path / "b.json", {1: [like(5, 3, 4, 5)], 2: [like(1, 2)], 3: []})
    result = ExportMergeService().merge([ExportInput(older), ExportInput(newer)])
    written = write_merged_telegram_json(result, tmp_path / "merged.json")

    for records in (result.messages, load_merged_telegram_json(written).messages):
        grown, shrunk, gone = (
            {
                r.external_id: (r.export_index, r.may_be_withdrawn, r.reacted_at is not None)
                for r in record.reactors
            }
            for record in records
        )
        assert grown == {
            "user1": (0, False, True),
            "user2": (0, False, True),
            "user3": (1, False, True),
            "user4": (1, False, True),
            "user5": (1, False, True),
        }
        assert shrunk == {"user1": (0, True, True), "user2": (1, False, True)}
        assert gone == {"user4": (0, True, True)}
    assert "Имя" not in json.dumps(
        [record.merge_provenance()["reaction_history"] for record in result.messages],
        ensure_ascii=False,
    )


def test_one_custom_emoji_has_one_name_after_a_merge(tmp_path: Path) -> None:
    pages = range(1, 10)
    old_names = {1: "x", 2: "x", 3: "x", 4: "y", 5: "y", 6: "z", 7: "z", 8: "z", 9: "z"}
    new_names = {1: "y", 2: "y", 3: "y", 4: "q", 5: "q", 6: "w", 7: "w", 8: "w", 9: "v"}
    older = export(
        tmp_path / "a.json",
        {**{n: [custom(old_names[n])] for n in pages}, 20: [custom("x")], 21: [custom("y")]},
    )
    newer = export(
        tmp_path / "b.json", {**{n: [custom(new_names[n])] for n in pages}, 30: []}
    )
    result = ExportMergeService().merge([ExportInput(older), ExportInput(newer)])
    by_id = {record.external_id: record for record in result.messages}

    assert len(by_id["1"].reaction_history) == 1  # x became y: three matches, no contradiction
    assert len(by_id["6"].reaction_history) == 2  # z became w and once v: not sure, both stay
    assert by_id["20"].reactions[0]["emoji"] == "y"
    # The old file y and the new file y are different emoji, although the name is the same.
    assert by_id["21"].reactions[0]["emoji"] not in {"y", "q"}


# The archive


def test_an_import_stores_who_reacted(db_session: Session, corpus: Corpus, tmp_path: Path) -> None:
    done = load(
        db_session,
        corpus,
        export(tmp_path / "a.json", {1: [like(4, 2, 77), custom("", 1)], 2: [like(1, 1)], 3: []}),
    )
    assert rows(db_session, done.snapshot_id) == [
        ("1", "👍", "user2"),
        ("1", "👍", "user77"),
        ("2", "👍", "user1"),
    ]
    known = {
        row.reactor_external_id: row for row in db_session.scalars(select(SnapshotMessageReactor))
    }
    owner = db_session.scalar(
        select(ParticipantIdentity.participant_id).where(ParticipantIdentity.external_id == "user2")
    )
    assert known["user2"].participant_id == owner
    assert known["user77"].participant_id is None  # never wrote a message
    assert known["user2"].source == "json_recent"
    assert known["user2"].corpus_id == corpus.id
    assert known["user2"].revision_id
    assert known["user2"].names_listed == 2
    assert known["user2"].names_total == 4
    assert known["user2"].may_be_withdrawn is False
    events = {
        (row.message_id, row.reaction_key): row
        for row in db_session.scalars(select(SnapshotReactionEvent))
    }
    like_event = next(
        row for row in events.values() if row.reaction_key == "👍" and row.names_listed == 2
    )
    assert like_event.corpus_id == corpus.id
    assert like_event.names_total == 4
    assert like_event.grounding_bits == 0
    assert like_event.time_slice == "all"
    unnamed = [row for row in events.values() if row.names_listed == 0]
    assert unnamed and unnamed[0].names_total == 1
    assert done.reactions.model_dump() == {
        "total": 6,
        "named": 3,
        "messages": 2,
        "messages_all_named": 1,
    }


def test_a_merged_import_and_its_file_store_the_same_people(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    older = export(tmp_path / "a.json", {1: [like(2, 1, 2)], 2: [like(1, 4)]})
    newer = export(tmp_path / "b.json", {1: [like(3, 3)], 3: []})
    done = merge(db_session, corpus, older, newer)
    expected = [
        *(("1", "👍", who) for who in ("user1", "user2", "user3")),
        ("2", "👍", "user4"),
    ]
    assert rows(db_session, done.snapshot_id) == expected
    assert (done.reactions.total, done.reactions.named) == (4, 4)

    result = ExportMergeService().merge([ExportInput(older), ExportInput(newer)])
    written = write_merged_telegram_json(result, tmp_path / "merged.json")
    other = Corpus(name="Другой", language="ru")
    db_session.add(other)
    db_session.commit()
    assert rows(db_session, load(db_session, other, written).snapshot_id) == expected


def test_a_message_missing_from_a_later_import_keeps_its_people(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    load(db_session, corpus, export(tmp_path / "a.json", {1: [like(1, 2)], 2: [like(1, 1)]}))
    done = load(db_session, corpus, export(tmp_path / "b.json", {2: [like(1, 3)]}))
    assert rows(db_session, done.snapshot_id) == [("1", "👍", "user2"), ("2", "👍", "user3")]


def _observation_counts(session: Session, snapshot_id: str) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for external_id, reactions in session.execute(
        select(Message.external_id, SnapshotMessageObservation.reactions)
        .join(Message, Message.id == SnapshotMessageObservation.message_id)
        .where(SnapshotMessageObservation.snapshot_id == snapshot_id)
        .order_by(Message.external_id)
    ):
        for item in reactions or []:
            key = item.get("emoji") if isinstance(item, dict) else None
            if key:
                counts[(str(external_id), str(key))] = int(item.get("count") or 0)
    return counts


def _event_counts(
    session: Session, snapshot_id: str
) -> dict[tuple[str, str], tuple[int, int]]:
    return {
        (str(external_id), str(reaction_key)): (int(names_listed), int(names_total))
        for external_id, reaction_key, names_listed, names_total in session.execute(
            select(
                Message.external_id,
                SnapshotReactionEvent.reaction_key,
                SnapshotReactionEvent.names_listed,
                SnapshotReactionEvent.names_total,
            )
            .join(Message, Message.id == SnapshotReactionEvent.message_id)
            .where(SnapshotReactionEvent.snapshot_id == snapshot_id)
            .order_by(Message.external_id, SnapshotReactionEvent.reaction_key)
        )
    }


def test_a_date_slice_takes_the_people_and_a_deleted_archive_leaves_none(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    done = load(
        db_session,
        corpus,
        export(
            tmp_path / "a.json",
            {1: [like(4, 2, 77), like(2, emoji="🔥")], 2: [like(3)]},
        ),
    )
    slices = CorpusSliceService(db_session)
    piece = slices.create_date_slice(
        corpus.id, date_from="2026-01-05", date_to_exclusive="2026-01-06", name="Срез"
    )
    assert rows(db_session, piece["snapshot_id"]) == rows(db_session, done.snapshot_id)
    source_counts = _observation_counts(db_session, done.snapshot_id)
    slice_counts = _observation_counts(db_session, piece["snapshot_id"])
    assert source_counts == {("1", "👍"): 4, ("1", "🔥"): 2, ("2", "👍"): 3}
    assert slice_counts == source_counts
    slice_reactors = list(
        db_session.scalars(
            select(SnapshotMessageReactor).where(
                SnapshotMessageReactor.snapshot_id == piece["snapshot_id"]
            )
        )
    )
    assert slice_reactors
    assert {row.names_listed for row in slice_reactors} == {2}
    assert {row.names_total for row in slice_reactors} == {4}
    expected_events = {
        ("1", "👍"): (2, 4),
        ("1", "🔥"): (0, 2),
        ("2", "👍"): (0, 3),
    }
    assert _event_counts(db_session, done.snapshot_id) == expected_events
    assert _event_counts(db_session, piece["snapshot_id"]) == expected_events
    owners = db_session.scalars(
        select(ParticipantIdentity.corpus_id)
        .join(
            SnapshotMessageReactor,
            SnapshotMessageReactor.participant_id == ParticipantIdentity.participant_id,
        )
        .where(SnapshotMessageReactor.snapshot_id == piece["snapshot_id"])
    )
    assert set(owners) == {piece["corpus_id"]}
    # The rows must go by themselves, not only through the cascade of the database.
    db_session.commit()
    db_session.execute(text("PRAGMA foreign_keys=OFF"))
    for corpus_id in (piece["corpus_id"], corpus.id):
        slices.delete_corpus(corpus_id, confirm=True)
    assert db_session.scalar(select(func.count()).select_from(SnapshotMessageReactor)) == 0
    assert db_session.scalar(select(func.count()).select_from(SnapshotReactionEvent)) == 0
    assert db_session.scalar(select(func.count()).select_from(SnapshotMessageObservation)) == 0


# A person who must go


def test_an_excluded_person_leaves_all_reactions_at_once(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    done = load(
        db_session,
        corpus,
        export(tmp_path / "a.json", {1: [like(3, 2, 3, 77)], 2: [like(1, 1)], 3: [like(1, 2)]}),
    )
    people = ExcludedPeopleService(db_session)
    people.add(external_id="user2")
    assert rows(db_session, done.snapshot_id) == [("1", "👍", "user3"), ("1", "👍", "user77")]
    remaining = list(db_session.scalars(select(SnapshotMessageReactor)))
    assert {row.names_listed for row in remaining} == {2}

    only_reacted = people.add(external_id="user77")["stored"][0]
    assert rows(db_session, done.snapshot_id) == [("1", "👍", "user3")]
    # The stored export still names them, so the archive stays on the list to delete.
    (place,) = people.places(only_reacted["id"])["places"]
    assert place["corpus_id"] == corpus.id
    assert (place["message_count"], place["reaction_count"]) == (0, 1)


def test_an_import_does_not_store_an_excluded_person(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    db_session.add(ExcludedPerson(external_id="user77", checked_corpus_ids=[]))
    db_session.commit()
    done = load(db_session, corpus, export(tmp_path / "a.json", {1: [like(2, 1, 77)]}))
    assert rows(db_session, done.snapshot_id) == [("1", "👍", "user1")]


# Archives imported before


def test_older_archives_are_filled_from_what_they_already_hold(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    first = load(
        db_session,
        corpus,
        export(tmp_path / "a.json", {1: [like(3, 1, 3, 77)], 2: [like(1, 1)], 3: [like(1, 1)]}),
    )
    second = load(
        db_session,
        corpus,
        export(tmp_path / "b.json", {1: [like(3, 1, 3, 77)], 2: [like(8)], 3: [like(1, 1)]}),
    )
    expected = rows(db_session, first.snapshot_id)
    db_session.query(SnapshotMessageReactor).delete()
    db_session.add_all(
        ExcludedPerson(external_id=who, checked_corpus_ids=[]) for who in ("user77", "user3")
    )
    db_session.commit()

    result = backfill_reactors(db_session, corpus.id)
    assert (result.messages_with_names, result.rows) == (2, 3)
    kept = [row for row in expected if row[0] != "3" and row[2] not in {"user3", "user77"}]
    assert kept == [("1", "👍", "user1"), ("2", "👍", "user1")]
    assert rows(db_session, first.snapshot_id) == kept
    # Message 2 looks different in the second import, and its names belong to the first one.
    assert rows(db_session, second.snapshot_id) == [("1", "👍", "user1")]
    sources = set(db_session.scalars(select(SnapshotMessageReactor.source)))
    assert sources == {"raw_metadata"}
    assert backfill_reactors(db_session, corpus.id).rows == 0


def test_an_archive_without_names_says_so(
    db_session: Session, corpus: Corpus, tmp_path: Path
) -> None:
    done = load(db_session, corpus, export(tmp_path / "a.json", {1: [like(3)]}))
    assert backfill_reactors(db_session, corpus.id).messages_with_names == 0
    assert (done.reactions.total, done.reactions.named) == (3, 0)
    observed = db_session.scalar(select(SnapshotMessageObservation.reactions))
    assert observed == [{"emoji": "👍", "count": 3, "type": "emoji"}]


def test_the_command_that_fills_older_archives_starts(tmp_path: Path) -> None:
    # A command loads the modules in its own order, so an import loop shows only here.
    script = Path(__file__).resolve().parents[2] / "scripts" / "backfill_reactors.py"
    source = Path(__file__).resolve().parents[1] / "src"
    completed = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(source)},
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
