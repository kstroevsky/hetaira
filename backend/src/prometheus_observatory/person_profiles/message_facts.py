"""Build D-1 ``person_message_facts`` rows from a scalar snapshot scan."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage
from chat_rules.questions import HELP, URL

from ..models import PersonMessageFact
from ..shared_rules.own_words import activity_day, own_text, quietest_hour
from ..shared_rules.talks import group_talks
from ..text import text_hash
from .gate import (
    KIND_CODE,
    KIND_FORWARDED,
    KIND_LINK,
    KIND_QUESTION,
    KIND_QUOTE,
    KIND_REPLY,
    KIND_STARTED_TALK,
    KIND_STORY,
    KIND_THANKS,
    RULES_VERSION,
)
from .scan import ArchiveScan, ScanRow, as_utc

_THANKS = re.compile(
    r"\b(спасибо|благодарю|благодарим|thanks|thank you)\b",
    re.IGNORECASE,
)
_QUOTE_LINE = re.compile(r"^[ \t]*>", re.MULTILINE)
_CODE = re.compile(r"```|`[^`\n]+`")
_FIRST_PERSON = re.compile(r"\bя\b", re.IGNORECASE)
_PAST_VERB = re.compile(r"\b[а-яё]+(?:лся|лась|лись|л|ла|ло|ли)\b", re.IGNORECASE)
_WORD = re.compile(r"\w+", re.UNICODE)
_BULK_INSERT_BATCH = 1000


def _bulk_insert_facts(session: Session, payloads: list[dict]) -> None:
    if not payloads:
        return
    table = PersonMessageFact.__table__
    for start in range(0, len(payloads), _BULK_INSERT_BATCH):
        session.execute(insert(table).values(payloads[start : start + _BULK_INSERT_BATCH]))


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _spans_for(row: ScanRow) -> list:
    if not isinstance(row.spans, list) or row.spans_of != text_hash(row.text):
        return []
    return row.spans


def own_words_of(row: ScanRow) -> str:
    return own_text(row.text, forwarded=row.is_forwarded, spans=_spans_for(row))


def _question_bit(own: str) -> bool:
    cleaned = URL.sub(" ", _nfc(own))
    return "?" in cleaned or bool(HELP.search(cleaned))


def _story_candidate(row: ScanRow, own: str) -> bool:
    if row.is_forwarded:
        return False
    text = _nfc(own)
    words = _WORD.findall(text)
    if len(words) < 40:
        return False
    if not _FIRST_PERSON.search(text):
        return False
    return len(_PAST_VERB.findall(text)) >= 3


def kinds_bitmap(row: ScanRow, own: str, *, started_talk: bool) -> int:
    text = _nfc(row.text)
    bits = 0
    if _question_bit(own):
        bits |= KIND_QUESTION
    if row.reply_to_external_id:
        bits |= KIND_REPLY
    if _THANKS.search(_nfc(own)):
        bits |= KIND_THANKS
    if URL.search(text) and not row.is_forwarded:
        bits |= KIND_LINK
    if row.is_forwarded:
        bits |= KIND_FORWARDED
    if _QUOTE_LINE.search(text) or any(
        isinstance(span, dict) and span.get("kind") in {"blockquote", "expandable_blockquote"}
        for span in _spans_for(row)
    ):
        bits |= KIND_QUOTE
    if _CODE.search(text) or any(
        isinstance(span, dict) and span.get("kind") in {"code", "pre"} for span in _spans_for(row)
    ):
        bits |= KIND_CODE
    if started_talk:
        bits |= KIND_STARTED_TALK
    if _story_candidate(row, own):
        bits |= KIND_STORY
    return bits


def quietest_hour_for(rows: tuple[ScanRow, ...]) -> int:
    counts = [0] * 24
    for row in rows:
        if row.sender_id is None:
            continue
        counts[as_utc(row.sent_at).hour] += 1
    return quietest_hour(counts)


def talk_ids_for(rows: tuple[ScanRow, ...]) -> dict[str, str]:
    by_ext: dict[tuple[str, str], str] = {}
    for row in rows:
        by_ext[(row.conversation_id, row.external_id)] = row.message_id
    messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=as_utc(row.sent_at),
            text="",
            reply_to=(
                by_ext.get((row.conversation_id, row.reply_to_external_id))
                if row.reply_to_external_id
                else None
            ),
            topic=row.conversation_id,
            forwarded=row.is_forwarded,
        )
        for row in rows
    ]
    mapping: dict[str, str] = {}
    for talk in group_talks(messages):
        for message_id in talk.message_ids:
            mapping[message_id] = talk.id
    return mapping


def build_fact_payloads(scan: ArchiveScan) -> list[dict]:
    h0 = quietest_hour_for(scan.rows)
    talks = talk_ids_for(scan.rows)
    first_of_talk: dict[str, str] = {}
    for row in scan.rows:
        talk_id = talks.get(row.message_id, row.message_id)
        first_of_talk.setdefault(talk_id, row.message_id)
    payloads: list[dict] = []
    for row in scan.rows:
        own = own_words_of(row)
        talk_id = talks.get(row.message_id, row.message_id)
        started_talk = first_of_talk.get(talk_id) == row.message_id
        payloads.append(
            {
                "snapshot_id": scan.snapshot_id,
                "message_id": row.message_id,
                "corpus_id": scan.corpus_id,
                "revision_id": row.revision_id,
                "rules_version": RULES_VERSION,
                "day": activity_day(row.sent_at, h0),
                "own_words": len(_WORD.findall(own)),
                "forwarded": row.is_forwarded,
                "kinds": kinds_bitmap(row, own, started_talk=started_talk),
                "talk_id": talk_id,
            }
        )
    payloads.sort(key=lambda item: (item["snapshot_id"], item["message_id"]))
    return payloads


def replace_message_facts(session: Session, scan: ArchiveScan) -> int:
    session.execute(
        delete(PersonMessageFact).where(
            PersonMessageFact.snapshot_id == scan.snapshot_id,
            PersonMessageFact.corpus_id == scan.corpus_id,
        )
    )
    payloads = build_fact_payloads(scan)
    _bulk_insert_facts(session, payloads)
    session.flush()
    return len(payloads)


def load_message_facts(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[PersonMessageFact]:
    rows = session.execute(
        select(PersonMessageFact)
        .where(
            PersonMessageFact.corpus_id == corpus_id,
            PersonMessageFact.snapshot_id == snapshot_id,
        )
        .order_by(PersonMessageFact.message_id.asc())
    ).scalars()
    return list(rows)


def census_counts(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, int]:
    facts = load_message_facts(session, corpus_id, snapshot_id)
    by_day: dict[int, int] = defaultdict(int)
    for fact in facts:
        by_day[fact.day] += 1
    return {"messages": len(facts), "days": len(by_day)}
