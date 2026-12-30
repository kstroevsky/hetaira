"""An invented chat for the owner's assistant."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import Corpus, CorpusSnapshot, ParticipantIdentity
from prometheus_observatory.object_store import ContentAddressedStore

END = datetime(2026, 3, 30, 12, 0, tzinfo=UTC)


class Chat:
    """Collects invented messages and imports them as a Telegram export."""

    def __init__(self, chat_id: int = 900) -> None:
        self.chat_id = chat_id
        self.messages: list[dict[str, Any]] = []

    def say(
        self,
        who: int | None,
        days_ago: float = 0,
        text: str = "Обычное сообщение в чате",
        *,
        minutes: float = 0,
        reply: int | None = None,
        name: str | None = None,
        **extra: Any,
    ) -> int:
        number = len(self.messages) + 1
        at = END - timedelta(days=days_ago) + timedelta(minutes=minutes)
        message: dict[str, Any] = {
            "id": number,
            "type": "message",
            "date": at.isoformat(),
            "from": (name or f"Участник {who}") if who is not None else None,
            "from_id": f"user{who}" if who is not None else None,
            "text": text,
            **extra,
        }
        if reply is not None:
            message["reply_to_message_id"] = reply
        self.messages.append(message)
        return number

    def store(self, session: Session, tmp_path: Path, corpus_id: str | None = None) -> str:
        if corpus_id is None:
            corpus = Corpus(name=f"Клуб {self.chat_id}", language="ru")
            session.add(corpus)
            session.commit()
        else:
            corpus = session.get(Corpus, corpus_id)
        ordered = sorted(self.messages, key=lambda m: (m["date"], m["id"]))
        payload = {"id": self.chat_id, "name": "Клуб", "messages": ordered}
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(
            io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        )
        ImportService(session).import_object(
            corpus, stored, "archive.json", "application/json", "telegram"
        )
        return corpus.id


def people(session: Session, corpus_id: str) -> dict[int, str]:
    rows = session.execute(
        select(ParticipantIdentity.external_id, ParticipantIdentity.participant_id).where(
            ParticipantIdentity.corpus_id == corpus_id
        )
    )
    return {int(external.removeprefix("user")): pid for external, pid in rows}


def latest_snapshot(session: Session, corpus_id: str) -> str:
    return session.scalars(
        select(CorpusSnapshot.id)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    ).first()


def small_chat(chat_id: int = 900, members: tuple[int, ...] = (1, 2, 3, 4)) -> Chat:
    chat = Chat(chat_id)
    for offset, who in enumerate(members):
        chat.say(who, 3, minutes=offset)
    chat.say(members[0], 0)
    return chat
