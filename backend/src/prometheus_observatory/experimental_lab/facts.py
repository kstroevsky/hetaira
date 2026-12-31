"""Single-pass ``lab_message_facts`` scan. Own words only; NFC е≠ё; pymorphy3 lemmas."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

import pymorphy3
from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from chat_rules.own_words import own_text

from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..models_profiles import LabMessageFact
from ..shared_rules.own_words import activity_day, quietest_hour
from ..snapshot_facts import OWN_WORDS_COLUMNS
from ..text import text_hash
from .gate import RULES_VERSION, _as_utc, nfc, require_snapshot

_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)

# PLAN §5.3 absolutist list. Literal NFC; ``е`` and ``ё`` stay distinct.
ABSOLUTIST_FORMS = frozenset(
    {
        "всегда",
        "никогда",
        "всё",
        "ничего",
        "никто",
        "абсолютно",
        "совершенно",
        "полностью",
    }
)

I_TALK_LEMMAS = frozenset({"я", "мой"})
I_TALK_FORMS = frozenset(
    {
        "я",
        "меня",
        "мне",
        "мной",
        "мною",
        "мой",
        "моя",
        "моё",
        "мои",
        "моего",
        "моей",
        "моих",
        "моему",
        "моим",
        "моими",
        "мою",
    }
)

EMOTION_LEMMAS = frozenset(
    {
        "грусть",
        "радость",
        "злость",
        "страх",
        "тревога",
        "печаль",
        "счастье",
        "гнев",
        "обида",
        "стыд",
        "вина",
        "любовь",
        "ненависть",
        "тоска",
        "восторг",
        "ужас",
        "отчаяние",
        "надежда",
        "ревность",
        "зависть",
        "скука",
        "интерес",
        "удивление",
        "спокойствие",
        "грустный",
        "радостный",
        "злой",
        "страшный",
        "тревожный",
        "печальный",
        "счастливый",
        "обиженный",
    }
)

NEGATION = frozenset({"не", "ни"})


@dataclass(frozen=True, slots=True)
class LabScanRow:
    message_id: str
    revision_id: str
    conversation_id: str
    sender_id: str | None
    sent_at: datetime
    reply_to_external_id: str | None
    external_id: str
    message_type: str
    text: str
    own: str
    forwarded: bool


@lru_cache(maxsize=1)
def _morph() -> pymorphy3.MorphAnalyzer:
    return pymorphy3.MorphAnalyzer()


def lemma_of(word: str) -> str:
    parsed = _morph().parse(word)
    if not parsed:
        return word
    return nfc(str(parsed[0].normal_form))


def tokenize(text: str) -> list[str]:
    return _WORD.findall(nfc(text))


def _forwarded(forwarded_from: Any, forwarded_from_id: Any) -> bool:
    return bool(
        (isinstance(forwarded_from, str) and forwarded_from)
        or (isinstance(forwarded_from_id, str) and forwarded_from_id)
    )


def own_from_row(
    body: str,
    forwarded_from: Any,
    forwarded_from_id: Any,
    spans: Any,
    spans_of: Any,
) -> str:
    forwarded = _forwarded(forwarded_from, forwarded_from_id)
    if not isinstance(spans, list) or spans_of != text_hash(body):
        spans = ()
    return nfc(own_text(body, forwarded=forwarded, spans=spans))


def _resolved_sender(sender_id: str | None, participant_id: str | None) -> str | None:
    if sender_id is None or participant_id is None:
        return None
    return participant_id


def scan_lab_rows(session: Session, corpus_id: str, snapshot_id: str) -> tuple[LabScanRow, ...]:
    snapshot = require_snapshot(session, corpus_id, snapshot_id)
    forwarded_from, forwarded_from_id, spans, spans_of = OWN_WORDS_COLUMNS
    stmt = (
        select(
            Message.id,
            MessageRevision.id,
            Message.conversation_id,
            Message.sender_id,
            Participant.id,
            Message.sent_at,
            Message.reply_to_external_id,
            Message.external_id,
            Message.message_type,
            MessageRevision.text,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            MessageRevision,
            and_(
                MessageRevision.id == SnapshotMessageRevision.revision_id,
                MessageRevision.message_id == Message.id,
            ),
        )
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .outerjoin(
            Participant,
            and_(
                Participant.id == Message.sender_id,
                Participant.corpus_id == corpus_id,
            ),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot.id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.sent_at.asc(), Message.id.asc())
    )
    rows: list[LabScanRow] = []
    for item in session.execute(stmt):
        (
            message_id,
            revision_id,
            conversation_id,
            sender_id,
            participant_id,
            sent_at,
            reply_to,
            external_id,
            message_type,
            text,
            fwd_from,
            fwd_from_id,
            span_marks,
            span_hash,
        ) = item
        if (message_type or "message") == "service":
            continue
        body = nfc(text or "")
        own = own_from_row(body, fwd_from, fwd_from_id, span_marks, span_hash)
        rows.append(
            LabScanRow(
                message_id=message_id,
                revision_id=revision_id,
                conversation_id=conversation_id,
                sender_id=_resolved_sender(sender_id, participant_id),
                sent_at=_as_utc(sent_at),
                reply_to_external_id=reply_to,
                external_id=external_id,
                message_type=message_type or "message",
                text=body,
                own=own,
                forwarded=_forwarded(fwd_from, fwd_from_id),
            )
        )
    return tuple(rows)


def _absolutist_hits(tokens: list[str]) -> int:
    hits = 0
    for index, token in enumerate(tokens):
        folded = nfc(token).casefold()
        lemma = lemma_of(folded)
        matched = folded in ABSOLUTIST_FORMS or lemma in ABSOLUTIST_FORMS
        if not matched:
            continue
        if index > 0 and nfc(tokens[index - 1]).casefold() in NEGATION:
            continue
        hits += 1
    return hits


def _i_talk_hits(tokens: list[str]) -> int:
    hits = 0
    for token in tokens:
        folded = nfc(token).casefold()
        lemma = lemma_of(folded)
        if folded in I_TALK_FORMS or lemma in I_TALK_LEMMAS:
            hits += 1
    return hits


def _emotion_lemma_count(tokens: list[str]) -> int:
    found: set[str] = set()
    for token in tokens:
        lemma = lemma_of(nfc(token).casefold())
        if lemma in EMOTION_LEMMAS:
            found.add(lemma)
    return len(found)


def quietest_hour_for(rows: tuple[LabScanRow, ...]) -> int:
    counts = [0] * 24
    for row in rows:
        if row.sender_id is None:
            continue
        counts[_as_utc(row.sent_at).hour] += 1
    return quietest_hour(counts)


def build_lab_fact_payloads(
    corpus_id: str, snapshot_id: str, rows: tuple[LabScanRow, ...]
) -> list[dict[str, Any]]:
    h0 = quietest_hour_for(rows)
    payloads: list[dict[str, Any]] = []
    for row in rows:
        tokens = tokenize(row.own)
        payloads.append(
            {
                "snapshot_id": snapshot_id,
                "message_id": row.message_id,
                "corpus_id": corpus_id,
                "revision_id": row.revision_id,
                "conversation_id": row.conversation_id,
                "activity_day": activity_day(row.sent_at, h0),
                "own_words": len(tokens),
                "absolutist_hits": _absolutist_hits(tokens),
                "i_talk_hits": _i_talk_hits(tokens),
                "emotion_lemma_count": _emotion_lemma_count(tokens),
                "hour_local": _as_utc(row.sent_at).hour,
                "rules_version": RULES_VERSION,
            }
        )
    payloads.sort(key=lambda item: (item["snapshot_id"], item["message_id"]))
    return payloads


def replace_lab_message_facts(session: Session, corpus_id: str, snapshot_id: str) -> int:
    require_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(LabMessageFact).where(
            LabMessageFact.corpus_id == corpus_id,
            LabMessageFact.snapshot_id == snapshot_id,
        )
    )
    rows = scan_lab_rows(session, corpus_id, snapshot_id)
    payloads = build_lab_fact_payloads(corpus_id, snapshot_id, rows)
    for payload in payloads:
        session.add(LabMessageFact(**payload))
    session.flush()
    return len(payloads)


def load_lab_message_facts(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[LabMessageFact]:
    rows = session.execute(
        select(LabMessageFact)
        .where(
            LabMessageFact.corpus_id == corpus_id,
            LabMessageFact.snapshot_id == snapshot_id,
        )
        .order_by(LabMessageFact.message_id.asc())
    ).scalars()
    return list(rows)
