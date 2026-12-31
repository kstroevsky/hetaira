"""FORM-09 descriptive talk arcs. No quarrel prediction. Day cue counts only."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Conversation, CorpusSnapshot, Message, MessageRevision, SnapshotMessageRevision
from ..models_tone import SnapshotToneFact
from ..snapshot_facts import _as_utc
from .cues import CUE_BITS, SHARP_CUES, has_cue

MIN_WINDOW = 6
MIN_ALTERNATIONS = 4
MIN_SHARP_MESSAGES = 3
MIN_SHARP_PEOPLE = 2
STEP_BACK = (
    "clarified",
    "apologised",
    "agreed_in_part",
    "laughed_together",
    "changed_the_subject",
    "fell_silent",
)


def _isolated_rows(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            Message.id,
            Message.sender_id,
            Message.sent_at,
            Message.conversation_id,
            SnapshotToneFact.talk_id,
            SnapshotToneFact.activity_day,
            SnapshotToneFact.cues,
            SnapshotToneFact.cue_class,
            SnapshotToneFact.before_class,
            SnapshotToneFact.after_class,
            SnapshotToneFact.next_turn_missing,
            SnapshotToneFact.next_message_id,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .join(
            SnapshotToneFact,
            (SnapshotToneFact.message_id == Message.id)
            & (SnapshotToneFact.snapshot_id == snapshot_id)
            & (SnapshotToneFact.corpus_id == corpus_id),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.conversation_id, Message.sent_at, Message.id)
    )
    rows: list[dict[str, Any]] = []
    for item in session.execute(statement):
        (
            message_id,
            sender_id,
            sent_at,
            conversation_id,
            talk_id,
            activity_day,
            cues,
            cue_class,
            before_class,
            after_class,
            next_turn_missing,
            next_message_id,
        ) = item
        rows.append(
            {
                "message_id": message_id,
                "sender_id": sender_id,
                "sent_at": _as_utc(sent_at),
                "conversation_id": conversation_id,
                "talk_id": talk_id,
                "activity_day": int(activity_day),
                "cues": int(cues or 0),
                "cue_class": cue_class,
                "before_class": before_class,
                "after_class": after_class,
                "next_turn_missing": bool(next_turn_missing),
                "next_message_id": next_message_id,
            }
        )
    return rows


def _sharp_count(mask: int) -> int:
    return sum(1 for name in SHARP_CUES if has_cue(mask, name))


def _is_sharp(row: dict[str, Any]) -> bool:
    return row["cue_class"] == "sharp" or _sharp_count(row["cues"]) > 0


def _alternations(senders: list[str | None]) -> int:
    count = 0
    previous: str | None = None
    for sender in senders:
        if sender is None:
            continue
        if previous is not None and sender != previous:
            count += 1
        previous = sender
    return count


def _step_back(row: dict[str, Any]) -> str | None:
    mask = row["cues"]
    if has_cue(mask, "repair_ask"):
        return "clarified"
    if has_cue(mask, "sorry"):
        return "apologised"
    if has_cue(mask, "soften"):
        return "agreed_in_part"
    if has_cue(mask, "laugh"):
        return "laughed_together"
    if row["after_class"] == "никто не ответил" or row["next_turn_missing"]:
        return "fell_silent"
    if row["cue_class"] == "none" and row["before_class"] in {"спор", "неприятное"}:
        return "changed_the_subject"
    return None


def _windows_for_talk(talk_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[tuple[int, int]] = []
    n = len(talk_rows)
    for start in range(n):
        for end in range(start + MIN_WINDOW, n + 1):
            window = talk_rows[start:end]
            senders = [row["sender_id"] for row in window]
            people = {sender for sender in senders if sender is not None}
            if len(people) < 2:
                continue
            if _alternations(senders) < MIN_ALTERNATIONS:
                continue
            sharp_rows = [row for row in window if _is_sharp(row)]
            sharp_people = {row["sender_id"] for row in sharp_rows if row["sender_id"]}
            if len(sharp_rows) < MIN_SHARP_MESSAGES or len(sharp_people) < MIN_SHARP_PEOPLE:
                continue
            found.append((start, end))
    if not found:
        return []
    found.sort()
    joined: list[tuple[int, int]] = [found[0]]
    for start, end in found[1:]:
        last_start, last_end = joined[-1]
        if start <= last_end:
            joined[-1] = (last_start, max(last_end, end))
        else:
            joined.append((start, end))
    arcs: list[dict[str, Any]] = []
    for start, end in joined:
        window = talk_rows[start:end]
        peak_index = 0
        peak_score = -1
        for index, _row in enumerate(window):
            lo = max(0, index - 3)
            hi = min(len(window), index + 4)
            score = sum(_sharp_count(item["cues"]) + int(_is_sharp(item)) for item in window[lo:hi])
            if score > peak_score:
                peak_score = score
                peak_index = index
        step = None
        step_message_id = None
        for row in window[peak_index + 1 :]:
            label = _step_back(row)
            if label is not None:
                step = label
                step_message_id = row["message_id"]
                break
        peak = window[peak_index]
        arcs.append(
            {
                "talk_id": window[0]["talk_id"],
                "start_message_id": window[0]["message_id"],
                "peak_message_id": peak["message_id"],
                "end_message_id": window[-1]["message_id"],
                "length": len(window),
                "step_back": step,
                "step_back_message_id": step_message_id,
                "escalation": True,
                "deescalation": step is not None,
                "before_class_at_peak": peak["before_class"],
                "after_class_at_peak": peak["after_class"],
                "descriptive_only": True,
                "risk_predicted": False,
            }
        )
    return arcs


def talk_arcs(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    rows = _isolated_rows(session, corpus_id, snapshot_id)
    by_talk: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_talk[row["talk_id"]].append(row)
    arcs: list[dict[str, Any]] = []
    transitions = Counter()
    for talk_rows in by_talk.values():
        talk_rows.sort(key=lambda item: (item["sent_at"], item["message_id"]))
        for row in talk_rows:
            transitions[(row["before_class"], row["after_class"])] += 1
        arcs.extend(_windows_for_talk(talk_rows))
    arcs.sort(key=lambda item: (item["talk_id"], item["start_message_id"]))
    return {
        "arcs": arcs,
        "before_after_transitions": [
            {"before_class": before, "after_class": after, "count": count}
            for (before, after), count in sorted(transitions.items())
        ],
        "message_count": len(rows),
        "talk_count": len(by_talk),
        "tone_share_per_day": None,
        "form": "FORM-09",
    }


def day_cue_counts(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    """DEF-10: a day shows cue counts only, never tone shares."""
    rows = _isolated_rows(session, corpus_id, snapshot_id)
    by_day: dict[int, Counter[str]] = defaultdict(Counter)
    messages: Counter[int] = Counter()
    names = sorted(CUE_BITS, key=lambda name: CUE_BITS[name])
    for row in rows:
        day = row["activity_day"]
        messages[day] += 1
        for name in names:
            if has_cue(row["cues"], name):
                by_day[day][name] += 1
    days = []
    for day in sorted(messages):
        days.append(
            {
                "activity_day": day,
                "messages": int(messages[day]),
                "cue_counts": {name: int(by_day[day][name]) for name in names if by_day[day][name]},
            }
        )
    return {
        "days": days,
        "unit": "cue_count",
        "tone_share": None,
        "form": "DEF-10",
    }
