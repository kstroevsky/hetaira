"""FORM-31 zero-vision sticker and custom-emoji pragmatics.

No vision model, no guessed captions, no default polarity (DEF-12). Recurring
ids are reaction-like keys ``sticker:{id}`` and ``custom:{id}``. Empty custom
ids stay counted.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageObservation,
    SnapshotMessageRevision,
)
from ..models_tone import ReactionGlossEntry, SnapshotReactionEvent
from ..snapshot_facts import _as_utc
from .tokens import nfc, split_tokens, word_tokens
from .voice import load_rows

BIT_STICKER_ONLY = 13
BIT_TEXT_THEN_STICKER = 14
BIT_REPLY_TO_STICKER = 15
TOP_N = 12
_CUSTOM = re.compile(r"custom:([A-Za-z0-9_\-]*)")


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def _set_bit(mask: int, bit: int) -> int:
    return mask | (1 << bit)


def sticker_key(meta: dict[str, Any] | None, text: str) -> str | None:
    payload = meta or {}
    source = payload.get("source") if isinstance(payload.get("source"), dict) else payload
    media = str(source.get("media_type") or payload.get("media_type") or "")
    file_id = (
        source.get("file_id")
        or payload.get("file_id")
        or source.get("sticker_id")
        or payload.get("sticker_id")
        or source.get("file")
        or payload.get("file")
    )
    if "sticker" in media.casefold() or (
        isinstance(file_id, str) and file_id.casefold().endswith((".tgs", ".webm", ".webp"))
    ):
        ident = str(file_id or source.get("sticker_emoji") or payload.get("sticker_emoji") or "")
        return f"sticker:{ident}"
    match = _CUSTOM.search(nfc(text))
    if match:
        return f"custom:{match.group(1)}"
    if source.get("custom_emoji_id") is not None or payload.get("custom_emoji_id") is not None:
        ident = source.get("custom_emoji_id")
        if ident is None:
            ident = payload.get("custom_emoji_id")
        return f"custom:{ident or ''}"
    return None


def reaction_sticker_key(item: dict[str, Any]) -> str | None:
    kind = str(item.get("type") or item.get("kind") or "")
    ident = item.get("id") or item.get("file_id") or item.get("custom_emoji_id") or ""
    emoji = str(item.get("emoji") or item.get("reaction") or "")
    if kind in {"sticker", "custom_emoji"} or emoji.startswith(("sticker:", "custom:")):
        if emoji.startswith(("sticker:", "custom:")):
            return emoji
        prefix = "sticker" if kind == "sticker" else "custom"
        return f"{prefix}:{ident}"
    if emoji.startswith("custom:"):
        return emoji
    return None


def _is_sticker_turn(row: Any, meta: dict[str, Any] | None) -> bool:
    key = sticker_key(meta, row.text)
    if key:
        return True
    tokens = word_tokens(split_tokens(row.own))
    return (not tokens) and bool(sticker_key(meta, row.text) or (meta or {}).get("sticker_emoji"))


def grounding_bits_for_turn(
    *,
    current_sticker: bool,
    current_own: str,
    previous_sender: str | None,
    previous_own: str,
    previous_at,
    current_sender: str | None,
    current_at,
    next_own: str,
    next_reply_to: str | None,
    current_external_id: str,
) -> int:
    bits = 0
    tokens = word_tokens(split_tokens(current_own))
    if current_sticker and not tokens:
        bits = _set_bit(bits, BIT_STICKER_ONLY)
    if (
        current_sticker
        and previous_sender is not None
        and previous_sender == current_sender
        and previous_own.strip()
        and (_as_utc(current_at) - _as_utc(previous_at)) <= timedelta(seconds=60)
    ):
        bits = _set_bit(bits, BIT_TEXT_THEN_STICKER)
    if current_sticker and next_own.strip() and next_reply_to == current_external_id:
        bits = _set_bit(bits, BIT_REPLY_TO_STICKER)
    return bits


_STICKER_META_COLUMNS = (
    Message.raw_metadata["media_type"].as_string(),
    Message.raw_metadata["file_id"].as_string(),
    Message.raw_metadata["sticker_id"].as_string(),
    Message.raw_metadata["file"].as_string(),
    Message.raw_metadata["sticker_emoji"].as_string(),
    Message.raw_metadata["custom_emoji_id"].as_string(),
    Message.raw_metadata[("source", "media_type")].as_string(),
    Message.raw_metadata[("source", "file_id")].as_string(),
    Message.raw_metadata[("source", "sticker_id")].as_string(),
    Message.raw_metadata[("source", "file")].as_string(),
    Message.raw_metadata[("source", "sticker_emoji")].as_string(),
    Message.raw_metadata[("source", "custom_emoji_id")].as_string(),
)


def _meta_from_extracts(
    media_type: Any,
    file_id: Any,
    sticker_id: Any,
    file_name: Any,
    sticker_emoji: Any,
    custom_emoji_id: Any,
    source_media_type: Any,
    source_file_id: Any,
    source_sticker_id: Any,
    source_file: Any,
    source_sticker_emoji: Any,
    source_custom_emoji_id: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if media_type is not None:
        payload["media_type"] = media_type
    if file_id is not None:
        payload["file_id"] = file_id
    if sticker_id is not None:
        payload["sticker_id"] = sticker_id
    if file_name is not None:
        payload["file"] = file_name
    if sticker_emoji is not None:
        payload["sticker_emoji"] = sticker_emoji
    if custom_emoji_id is not None:
        payload["custom_emoji_id"] = custom_emoji_id
    source: dict[str, Any] = {}
    if source_media_type is not None:
        source["media_type"] = source_media_type
    if source_file_id is not None:
        source["file_id"] = source_file_id
    if source_sticker_id is not None:
        source["sticker_id"] = source_sticker_id
    if source_file is not None:
        source["file"] = source_file
    if source_sticker_emoji is not None:
        source["sticker_emoji"] = source_sticker_emoji
    if source_custom_emoji_id is not None:
        source["custom_emoji_id"] = source_custom_emoji_id
    if source:
        payload["source"] = source
    return payload


def _metadata_map(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[str, Any]]:
    statement = (
        select(Message.id, *_STICKER_META_COLUMNS)
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
            Message.raw_metadata.is_not(None),
        )
    )
    found: dict[str, dict[str, Any]] = {}
    for item in session.execute(statement):
        message_id = item[0]
        found[message_id] = _meta_from_extracts(*item[1:])
    return found


def sticker_grounding(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, int]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    rows = load_rows(session, corpus_id, snapshot_id)
    meta = _metadata_map(session, corpus_id, snapshot_id)
    ordered = sorted(rows, key=lambda item: (item.conversation_id, item.sent_at, item.message_id))
    bits: dict[str, int] = {}
    for index, row in enumerate(ordered):
        previous = ordered[index - 1] if index else None
        nxt = ordered[index + 1] if index + 1 < len(ordered) else None
        if previous is not None and previous.conversation_id != row.conversation_id:
            previous = None
        if nxt is not None and nxt.conversation_id != row.conversation_id:
            nxt = None
        current_sticker = _is_sticker_turn(row, meta.get(row.message_id))
        bits[row.message_id] = grounding_bits_for_turn(
            current_sticker=current_sticker,
            current_own=row.own,
            previous_sender=previous.sender_id if previous else None,
            previous_own=previous.own if previous else "",
            previous_at=previous.sent_at if previous else row.sent_at,
            current_sender=row.sender_id,
            current_at=row.sent_at,
            next_own=nxt.own if nxt else "",
            next_reply_to=nxt.reply_to if nxt else None,
            current_external_id=row.external_id,
        )
    return bits


def _glosses(session: Session, corpus_id: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for row in session.scalars(
        select(ReactionGlossEntry).where(
            ReactionGlossEntry.corpus_id == corpus_id,
            ReactionGlossEntry.status == "active",
            ReactionGlossEntry.participant_id.is_(None),
        )
    ):
        found[row.sign_key] = row.gloss
    return found


def sticker_cards(
    session: Session, corpus_id: str, snapshot_id: str, *, limit: int = TOP_N
) -> dict[str, Any]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {"items": [], "other": 0, "state": "unavailable"}
    counts: dict[str, int] = defaultdict(int)
    rows = load_rows(session, corpus_id, snapshot_id)
    meta = _metadata_map(session, corpus_id, snapshot_id)
    for row in rows:
        key = sticker_key(meta.get(row.message_id), row.text)
        if key:
            counts[key] += 1
    observations = session.execute(
        select(SnapshotMessageObservation.reactions, SnapshotMessageObservation.message_id)
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.snapshot_id == SnapshotMessageObservation.snapshot_id)
            & (SnapshotMessageRevision.message_id == SnapshotMessageObservation.message_id),
        )
        .join(Message, Message.id == SnapshotMessageObservation.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageObservation.snapshot_id)
        .where(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
    )
    for reactions, _message_id in observations:
        if not isinstance(reactions, list):
            continue
        for item in reactions:
            if not isinstance(item, dict):
                continue
            key = reaction_sticker_key(item)
            if key:
                counts[key] += int(item.get("count") or 1)
    events = session.scalars(
        select(SnapshotReactionEvent).where(
            SnapshotReactionEvent.snapshot_id == snapshot_id,
            SnapshotReactionEvent.corpus_id == corpus_id,
        )
    )
    for event in events:
        if event.reaction_key.startswith(("sticker:", "custom:")):
            counts[event.reaction_key] += int(event.names_total or event.names_listed or 0)
    glosses = _glosses(session, corpus_id)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    top = ranked[:limit]
    other = sum(count for _key, count in ranked[limit:])
    items = [
        {
            "reaction_key": key,
            "uses": uses,
            "gloss": glosses.get(key),
            "caption": None,
            "polarity": None,
        }
        for key, uses in top
    ]
    return {"items": items, "other": other, "state": "ok"}
