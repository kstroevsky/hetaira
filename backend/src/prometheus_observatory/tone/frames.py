"""FORM-24 competing topic frames. Community/period surfaces only."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import CorpusSnapshot
from ..models_tone import SnapshotFrameFact
from .cues import detect_cues
from .tokens import nfc, split_tokens, word_tokens
from .voice import load_rows, owner_readings

FRAME_CODES = ("moral", "ironic", "technical", "personal", "cynical", "none", "unclear")
_MORAL = frozenset({"надо", "должен", "должна", "должны", "норма", "нельзя", "правильно"})
_TECH = frozenset({"устроено", "почему", "схема", "алгоритм", "разбор", "потому"})
_PERSONAL = frozenset({"я", "мне", "меня", "мы", "нас", "нам", "мой", "наш"})
_CYNICAL = frozenset({"бесполезно", "всё равно", "все равно", "пофиг", "плевать"})
_STOP = frozenset(
    {"и", "в", "на", "не", "что", "это", "а", "но", "же", "ли", "бы", "то", "как", "я"}
)


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def _topic_key(own: str) -> str:
    lemmas = [
        (token.lemma or token.text.casefold())
        for token in word_tokens(split_tokens(own))
        if (token.lemma or token.text.casefold()) not in _STOP
    ]
    if not lemmas:
        return "topic:none"
    counts: dict[str, int] = defaultdict(int)
    for lemma in lemmas:
        counts[lemma] += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return f"topic:{ranked[0][0]}"[:120]


def _cue_frame(own: str) -> str:
    text = nfc(own).casefold()
    cues = detect_cues(own)
    lemmas = {
        (token.lemma or token.text.casefold()) for token in word_tokens(split_tokens(own))
    }
    if cues.names & {"laugh", "echo", "play_words", "deadpan"} or "стёб" in text or "стеб" in text:
        return "ironic"
    if any(phrase in text for phrase in _CYNICAL) or lemmas & {"бесполезно"}:
        return "cynical"
    if lemmas & _MORAL:
        return "moral"
    if lemmas & _TECH:
        return "technical"
    if lemmas & _PERSONAL:
        return "personal"
    return "none"


def _frame_for(own: str, owner: dict[str, Any] | None) -> tuple[str, str]:
    if owner:
        code = str(owner.get("frame_code") or owner.get("label") or owner.get("value") or "")
        if code in FRAME_CODES:
            return code, "owner"
    return _cue_frame(own), "cue"


def snapshot_frame_facts(session: Session, corpus_id: str, snapshot_id: str) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    rows = load_rows(session, corpus_id, snapshot_id)
    owners = owner_readings(session, corpus_id, snapshot_id, "tone_frame")
    session.execute(
        delete(SnapshotFrameFact).where(
            SnapshotFrameFact.snapshot_id == snapshot_id,
            SnapshotFrameFact.corpus_id == corpus_id,
        )
    )
    written = 0
    for row in rows:
        owner = owners.get(row.message_id)
        topic = "topic:none"
        if owner and isinstance(owner.get("topic_key"), str) and owner["topic_key"]:
            topic = str(owner["topic_key"])[:120]
        else:
            topic = _topic_key(row.own or row.text)
        code, basis = _frame_for(row.own or row.text, owner)
        session.add(
            SnapshotFrameFact(
                snapshot_id=snapshot_id,
                message_id=row.message_id,
                corpus_id=corpus_id,
                revision_id=row.revision_id,
                topic_key=topic,
                frame_code=code,
                frame_basis=basis,
                state="ok",
            )
        )
        written += 1
    session.flush()
    return written


def message_frames(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> dict[str, list[dict[str, Any]]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    wanted = [item for item in message_ids if isinstance(item, str)]
    stored = list(
        session.scalars(
            select(SnapshotFrameFact).where(
                SnapshotFrameFact.snapshot_id == snapshot_id,
                SnapshotFrameFact.corpus_id == corpus_id,
                SnapshotFrameFact.message_id.in_(wanted or [""]),
            )
        )
    )
    if not stored:
        snapshot_frame_facts(session, corpus_id, snapshot_id)
        stored = list(
            session.scalars(
                select(SnapshotFrameFact).where(
                    SnapshotFrameFact.snapshot_id == snapshot_id,
                    SnapshotFrameFact.corpus_id == corpus_id,
                    SnapshotFrameFact.message_id.in_(wanted or [""]),
                )
            )
        )
    grouped: dict[str, list[dict[str, Any]]] = {message_id: [] for message_id in wanted}
    for row in stored:
        grouped.setdefault(row.message_id, []).append(
            {
                "topic_key": row.topic_key,
                "frame_code": row.frame_code,
                "frame_basis": row.frame_basis,
                "state": row.state,
            }
        )
    for message_id, items in grouped.items():
        items.sort(key=lambda item: (item["topic_key"], item["frame_code"]))
        grouped[message_id] = items
    return {message_id: grouped.get(message_id, []) for message_id in wanted}


def topic_frames(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[str, int]]:
    """Non-contract community counts. Profiles must not call this alias."""
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    rows = list(
        session.scalars(
            select(SnapshotFrameFact).where(
                SnapshotFrameFact.snapshot_id == snapshot_id,
                SnapshotFrameFact.corpus_id == corpus_id,
            )
        )
    )
    if not rows:
        snapshot_frame_facts(session, corpus_id, snapshot_id)
        rows = list(
            session.scalars(
                select(SnapshotFrameFact).where(
                    SnapshotFrameFact.snapshot_id == snapshot_id,
                    SnapshotFrameFact.corpus_id == corpus_id,
                )
            )
        )
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        counts[row.topic_key][row.frame_code] += 1
    return {
        topic: dict(sorted(frames.items()))
        for topic, frames in sorted(counts.items())
    }
