from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.importers.telegram import TelegramParser
from prometheus_observatory.models import (
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.text import text_hash

FIXTURES = Path(__file__).parent / "fixtures"

_ORDINARY_TEXTS = (
    "Давайте проверим данные перед решением.",
    "Согласен, это надёжнее.",
)
_ORDINARY_HASHES = (
    "b80700ca3cedfeb7a07410d4b70a6197434e829ef75cb9938b2fb83713b97caf",
    "10e5b05ec2bb3762d8f6e4cdcacd081e0665d59fa3a34a74986ca9bbaba4822b",
)


def make_corpus(session: Session) -> Corpus:
    corpus = Corpus(name="Тест", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    return corpus


def _write_export(tmp_path: Path, messages: list[dict], name: str = "export.json") -> Path:
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {"id": "chat-shapes", "name": "Вымышленный чат", "messages": messages},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _message(message_id: int = 1, **fields) -> dict:
    payload = {
        "id": message_id,
        "type": "message",
        "date": "2026-03-01T12:00:00",
        "date_unixtime": "1772366400",
        "from": "Анна",
        "from_id": "user-anna",
    }
    payload.update(fields)
    return payload


@pytest.fixture
def import_client(db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "route-objects"))
    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    yield TestClient(app, raise_server_exceptions=False)
    get_settings.cache_clear()


def _post_import(client: TestClient, corpus: Corpus, payload: bytes):
    return client.post(
        f"/api/corpora/{corpus.id}/imports/telegram",
        files={"file": ("export.json", payload, "application/json")},
    )


def test_ordinary_telegram_export_keeps_counts_texts_and_hashes(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session)
    store = ContentAddressedStore(tmp_path / "objects")
    with (FIXTURES / "telegram.json").open("rb") as source:
        stored = store.put_stream(source)
    result = ImportService(db_session).import_object(
        corpus, stored, "telegram.json", "application/json", "telegram"
    )
    revisions = list(
        db_session.scalars(
            select(MessageRevision)
            .join(Message, Message.id == MessageRevision.message_id)
            .order_by(Message.external_id)
        )
    )
    snapshot = db_session.get(CorpusSnapshot, result.snapshot_id)
    assert result.imported_messages == 2
    assert result.imported_participants == 2
    assert db_session.scalar(select(func.count()).select_from(Message)) == 2
    assert db_session.scalar(select(func.count()).select_from(Participant)) == 2
    assert snapshot is not None
    assert snapshot.message_count == 2
    assert [revision.text for revision in revisions] == list(_ORDINARY_TEXTS)
    assert [revision.text_hash for revision in revisions] == list(_ORDINARY_HASHES)
    assert [text_hash(text) for text in _ORDINARY_TEXTS] == list(_ORDINARY_HASHES)


def test_mixed_text_array_still_concatenates(tmp_path: Path) -> None:
    path = _write_export(
        tmp_path,
        [_message(text=["Согласен, ", {"type": "bold", "text": "это надёжнее"}, "."])],
    )
    (parsed,) = TelegramParser().iter_messages(path)
    assert parsed.text == "Согласен, это надёжнее."


@pytest.mark.parametrize(
    "broken_text",
    [
        [1, {"type": "bold"}],
        [None],
        [{"type": "bold", "text": ["nested"]}],
        12,
    ],
)
def test_malformed_text_raises_value_error(tmp_path: Path, broken_text: object) -> None:
    path = _write_export(tmp_path, [_message(text=broken_text)])
    with pytest.raises(ValueError, match="unusable text"):
        list(TelegramParser().iter_messages(path))


def test_malformed_text_import_route_answers_422(
    db_session: Session, import_client: TestClient
) -> None:
    corpus = make_corpus(db_session)
    payload = json.dumps(
        {
            "id": "chat-shapes",
            "name": "Вымышленный чат",
            "messages": [_message(text=[1, {"type": "bold"}])],
        },
        ensure_ascii=False,
    ).encode()
    response = _post_import(import_client, corpus, payload)
    assert response.status_code == 422
    assert db_session.scalar(select(func.count()).select_from(Message)) == 0


def test_desktop_rich_message_is_not_imported_as_empty_text(tmp_path: Path) -> None:
    path = _write_export(
        tmp_path,
        [
            _message(
                rich_message={
                    "rtl": False,
                    "part": False,
                    "blocks": [
                        {
                            "type": "heading",
                            "level": 1,
                            "text": {"type": "plain", "text": "Заголовок"},
                        },
                        {
                            "type": "paragraph",
                            "text": {
                                "type": "concat",
                                "text": [
                                    {"type": "plain", "text": "Текст "},
                                    {
                                        "type": "bold",
                                        "text": {"type": "plain", "text": "rich"},
                                    },
                                    {"type": "plain", "text": " message"},
                                ],
                            },
                        },
                        {
                            "type": "list",
                            "kind": "bullet",
                            "items": [
                                {
                                    "task_state": "none",
                                    "content": "text",
                                    "text": {"type": "plain", "text": "пункт"},
                                }
                            ],
                        },
                    ],
                }
            )
        ],
    )
    (parsed,) = TelegramParser().iter_messages(path)
    assert parsed.text == "Заголовок\nТекст rich message\nпункт"


def test_rich_caption_fills_text_when_plain_caption_is_absent(tmp_path: Path) -> None:
    path = _write_export(
        tmp_path,
        [
            _message(
                rich_message={
                    "rtl": False,
                    "part": False,
                    "blocks": [
                        {
                            "type": "photo",
                            "photo_id": "1",
                            "spoiler": False,
                            "caption": {
                                "text": {"type": "plain", "text": "Подпись к фото"},
                                "credit": {"type": "empty"},
                            },
                        }
                    ],
                }
            )
        ],
    )
    (parsed,) = TelegramParser().iter_messages(path)
    assert parsed.text == "Подпись к фото"


def test_plain_text_wins_over_rich_message(tmp_path: Path) -> None:
    path = _write_export(
        tmp_path,
        [
            _message(
                text="Обычный текст",
                rich_message={
                    "rtl": False,
                    "part": False,
                    "blocks": [
                        {
                            "type": "paragraph",
                            "text": {"type": "plain", "text": "Другой текст"},
                        }
                    ],
                },
            )
        ],
    )
    (parsed,) = TelegramParser().iter_messages(path)
    assert parsed.text == "Обычный текст"


def test_service_message_text_stays_empty(tmp_path: Path) -> None:
    path = _write_export(
        tmp_path,
        [
            {
                "id": 1,
                "type": "service",
                "date": "2026-03-01T12:00:00",
                "date_unixtime": "1772366400",
                "actor": "Анна",
                "actor_id": "user-anna",
                "action": "invite_members",
                "members": ["Борис"],
                "text": "",
            }
        ],
    )
    (parsed,) = TelegramParser().iter_messages(path)
    assert parsed.message_type == "service"
    assert parsed.text == ""
    assert parsed.sender_name == "Анна"
