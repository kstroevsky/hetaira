"""The import keeps what the sender did not write: quotes, links, code and forwards."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from chat_rules import own_text
from prometheus_observatory.importers.merger import (
    ExportInput,
    ExportMergeService,
    load_merged_telegram_json,
    write_merged_telegram_json,
)
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.importers.telegram import TelegramParser
from prometheus_observatory.models import Corpus, Message, SnapshotMessageFact
from prometheus_observatory.object_store import ContentAddressedStore

QUOTE = "Завтра всё отменяется, никто никуда не едет"
PARTS: list[Any] = [
    {"type": "blockquote", "text": QUOTE},
    "\r\nКак жё так",
    {"type": "bold", "text": "?"},
    " Вот код ",
    {"type": "code", "text": "x = 1"},
    " и ",
    {"type": "text_link", "text": "афиша", "href": "https://example.test/a"},
    " ",
    {"type": "link", "text": "https://example.test/?q=1"},
]
OWN = "Как жё так? Вот код и афиша"


def _export(path: Path, *messages: dict[str, Any]) -> Path:
    rows = [
        {
            "id": number,
            "type": "message",
            "date": f"2026-01-0{number}T10:00:00",
            "date_unixtime": str(1767261600 + 86400 * (number - 1)),
            "from": "Анна",
            "from_id": "user1",
            **message,
        }
        for number, message in enumerate(messages, start=1)
    ]
    path.write_text(
        json.dumps({"id": 5, "name": "Чат", "messages": rows}, ensure_ascii=False), "utf-8"
    )
    return path


def _cut(metadata: dict[str, Any], text: str) -> list[tuple[str, str]]:
    return [(span["kind"], text[span["start"] : span["end"]]) for span in metadata["spans"]]


def test_the_marks_point_at_the_stored_text(tmp_path: Path) -> None:
    decomposed = unicodedata.normalize("NFD", QUOTE)
    parts = [{"type": "blockquote", "text": decomposed}, *PARTS[1:]]
    plain, marked = TelegramParser().iter_messages(
        _export(tmp_path / "chat.json", {"text": "Просто текст"}, {"text": parts})
    )

    assert "spans" not in plain.metadata
    assert _cut(marked.metadata, marked.text) == [
        ("blockquote", QUOTE),
        ("code", "x = 1"),
        ("link", "https://example.test/?q=1"),
    ]
    assert own_text(marked.text, spans=marked.metadata["spans"]) == OWN


def test_the_marks_survive_a_merge_and_its_file(tmp_path: Path) -> None:
    older = _export(tmp_path / "old.json", {"text": PARTS}, {"text": [QUOTE]})
    newer = _export(
        tmp_path / "new.json",
        {"text": PARTS},
        {"text": [{"type": "blockquote", "text": "Другое"}, " Ясно"], "edited": "2026-01-03"},
    )
    result = ExportMergeService().merge([ExportInput(older), ExportInput(newer)])
    written = write_merged_telegram_json(result, tmp_path / "merged.json")
    from_file = list(TelegramParser().iter_messages(written))

    for records in (result.messages, load_merged_telegram_json(written).messages):
        first, second = records
        assert own_text(first.latest_text, spans=first.source_metadata["spans"]) == OWN
        assert _cut(second.source_metadata, second.latest_text) == [("blockquote", "Другое")]
    assert own_text(from_file[0].text, spans=from_file[0].metadata["spans"]) == OWN


def test_the_portrait_facts_use_the_marks_only_for_the_text_they_belong_to(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Чат", language="ru")
    db_session.add(corpus)
    db_session.commit()
    service = ImportService(db_session)
    changed = "Теперь здесь мой собственный длинный ответ без всякой цитаты"
    lengths = []
    for name, text in (("one", PARTS), ("two", changed)):
        export = _export(tmp_path / f"{name}.json", {"text": text})
        with export.open("rb") as handle:
            stored = ContentAddressedStore(tmp_path / "store").put_stream(handle)
        done = service.import_object(corpus, stored, export.name, "application/json", "telegram")
        lengths.append(
            db_session.scalar(
                select(SnapshotMessageFact.own_char_count).where(
                    SnapshotMessageFact.snapshot_id == done.snapshot_id
                )
            )
        )
    assert lengths == [len(OWN), len(changed)]


def test_a_forward_from_a_deleted_account_stays_a_forward(tmp_path: Path) -> None:
    forwards = (
        {"text": "Раз", "forwarded_from": None},
        {"text": "Два", "forwarded_from_id": "user9"},
        {"text": "Три", "forwarded_from": "Канал", "forwarded_from_id": "channel9"},
        {"text": "Своё"},
    )
    one = _export(tmp_path / "one.json", *forwards)
    two = _export(tmp_path / "two.json", *forwards)
    expected = ["Deleted Account", "Deleted Account", "Канал", None]

    assert [m.metadata["forwarded_from"] for m in TelegramParser().iter_messages(one)] == expected
    merged = ExportMergeService().merge([ExportInput(one), ExportInput(two)])
    assert [record.forwarded_from for record in merged.messages] == expected


def test_the_stored_message_keeps_the_marks(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Чат", language="ru")
    db_session.add(corpus)
    db_session.commit()
    exports = [
        ExportInput(_export(tmp_path / f"{name}.json", {"text": PARTS})) for name in ("a", "b")
    ]
    ImportService(db_session).import_merged_exports(
        corpus, exports, store=ContentAddressedStore(tmp_path / "store")
    )
    metadata = db_session.scalar(select(Message.raw_metadata))
    assert [span["kind"] for span in metadata["spans"]] == ["blockquote", "code", "link"]
