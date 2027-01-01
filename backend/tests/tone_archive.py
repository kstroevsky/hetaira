"""Invented tone archive. No private export text."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.text import text_hash


@dataclass
class ToneArchive:
    corpus: Corpus
    snapshot: CorpusSnapshot
    conversation: Conversation
    participants: dict[str, Participant]
    messages: dict[str, Message] = field(default_factory=dict)
    revisions: dict[str, MessageRevision] = field(default_factory=dict)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def build_tone_archive(
    session: Session,
    *,
    name: str = "Вымышленный тон",
    chat_id: str = "chat-invented-1",
    people: tuple[str, ...] = ("Аня", "Борис", "Вера"),
    rows: list[dict[str, Any]] | None = None,
) -> ToneArchive:
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=0,
        label="tone-invented",
    )
    session.add(snapshot)
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id=chat_id,
        title="Вымышленный чат",
    )
    session.add(conversation)
    participants = {
        person: Participant(
            corpus_id=corpus.id,
            display_name=person,
            pseudonym=person.casefold(),
        )
        for person in people
    }
    session.add_all(participants.values())
    session.flush()
    archive = ToneArchive(corpus, snapshot, conversation, participants)
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    default_rows = rows or default_rows_fixture()
    for index, row in enumerate(default_rows, start=1):
        sender_name = row.get("sender")
        sender = participants.get(sender_name) if sender_name else None
        sent_at = row.get("sent_at") or (start + timedelta(minutes=index))
        text = row["text"]
        message = Message(
            id=row.get("id") or new_id(),
            conversation_id=conversation.id,
            external_id=str(row.get("external_id") or index),
            sender_id=None if sender is None else sender.id,
            sent_at=sent_at,
            source_local_timestamp=_stamp(sent_at),
            resolved_timestamp=sent_at,
            reply_to_external_id=row.get("reply_to"),
            message_type=row.get("message_type") or "message",
            raw_metadata=row.get("raw_metadata") or {},
        )
        revision = MessageRevision(
            message_id=message.id,
            text=text,
            text_hash=text_hash(text),
            language="ru",
        )
        session.add_all([message, revision])
        session.flush()
        session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        archive.messages[message.external_id] = message
        archive.revisions[message.external_id] = revision
    snapshot.message_count = len(default_rows)
    session.commit()
    return archive


def default_rows_fixture() -> list[dict[str, Any]]:
    return [
        {"sender": "Аня", "text": "Привет, стенд сегодня живой?", "external_id": "1"},
        {
            "sender": "Борис",
            "text": "Ахаха, опять этот стенд.",
            "external_id": "2",
            "reply_to": "1",
        },
        {"sender": "Вера", "text": "Спасибо, я проверю логи.", "external_id": "3"},
        {"sender": "Аня", "text": "Не согласен с этим сроком.", "external_id": "4"},
        {"sender": None, "text": "Сообщение без автора про стенд.", "external_id": "5"},
        {
            "sender": "Борис",
            "text": "Пересланный текст про стенд.",
            "external_id": "6",
            "raw_metadata": {"forwarded_from": "Вымышленный канал"},
        },
        {
            "sender": "Вера",
            "text": "Системная запись",
            "external_id": "7",
            "message_type": "service",
        },
        {"sender": "Аня", "text": "Домик у реки, нууу ладно.", "external_id": "8"},
        {"sender": "Борис", "text": "Need more coffee, кек.", "external_id": "9"},
        {"sender": "Вера", "text": "Стенд готов.", "external_id": "10"},
    ]
