"""FORM-26 talk-level trajectory archetypes. Never person types."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage

from ..models import CorpusSnapshot
from ..models_tone import SnapshotReplyOpportunity, SnapshotTalkShape
from ..shared_rules.talks import group_talks
from .cues import detect_cues
from .voice import load_rows

BINS = 8
MIN_MESSAGES = 8
MIN_SENDERS = 2
MIN_ALTERNATIONS = 4
ARCHETYPES = (
    "warm_converge",
    "banter_osc",
    "escalation",
    "rupture_repair",
    "cold_drop",
    "flat",
)


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def _scores(own: str) -> tuple[float, float, float]:
    names = detect_cues(own).names
    tension = 0.0
    if names & {"sharp_you", "sharp_deny"}:
        tension += 1.0
    if "shout" in names:
        tension += 0.5
    if "argue" in names:
        tension += 0.5
    warmth = 0.0
    if "laugh" in names:
        warmth += 1.0
    if names & {"thanks", "support", "care"}:
        warmth += 1.0
    repair = 0.0
    if names & {"soften", "sorry"}:
        repair += 1.0
    if names & {"sharp_you", "sharp_deny"}:
        repair -= 1.0
    return tension, warmth, repair


def _turn_bin(index: int, n_messages: int, bins: int = BINS) -> int:
    """Map turn index onto interpolated 8-bin curve. Last two bins are 6 and 7."""
    if n_messages <= 1:
        return bins - 1
    pos = index * (bins - 1) / (n_messages - 1)
    return min(bins - 1, int(pos))


def _interpolate(values: list[float], bins: int = BINS) -> list[float]:
    if not values:
        return [0.0] * bins
    if len(values) == 1:
        return [values[0]] * bins
    last = len(values) - 1
    curve: list[float] = []
    for index in range(bins):
        pos = index * last / (bins - 1)
        left = int(pos)
        right = min(left + 1, last)
        frac = pos - left
        curve.append(values[left] * (1.0 - frac) + values[right] * frac)
    return curve


def _alternations(senders: list[str | None]) -> int:
    count = 0
    previous = None
    for sender in senders:
        if sender is None:
            continue
        if previous is not None and sender != previous:
            count += 1
        previous = sender
    return count


def _sign_changes(curve: list[float]) -> int:
    deltas = [curve[index + 1] - curve[index] for index in range(len(curve) - 1)]
    changes = 0
    previous = 0.0
    for delta in deltas:
        if delta == 0:
            continue
        if previous != 0 and (delta > 0) != (previous > 0):
            changes += 1
        previous = delta
    return changes


def classify_archetype(
    tension: list[float],
    warmth: list[float],
    repair: list[float],
    *,
    talk_chill: bool,
) -> str:
    if warmth[-1] >= warmth[0] + 0.15 and tension[-1] <= tension[0]:
        return "warm_converge"
    if _sign_changes(warmth) >= 3 and max(tension) < 0.5:
        return "banter_osc"
    slope = tension[-1] - tension[0]
    if slope > 0 and tension[-1] >= 0.6:
        return "escalation"
    peak_index = max(range(1, 6), key=lambda index: tension[index])
    if (
        tension[peak_index] == max(tension[1:6])
        and (repair[-1] - repair[peak_index]) >= 0.3
        and max(tension[1:6]) > tension[0]
    ):
        return "rupture_repair"
    if tension[-1] == 0 and tension[-2] == 0 and warmth[-1] == 0 and warmth[-2] == 0 and talk_chill:
        return "cold_drop"
    return "flat"


def _talk_groups(rows: list[Any]) -> list[tuple[str, list[Any]]]:
    by_external = {(row.conversation_id, row.external_id): row.message_id for row in rows}
    messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=row.sent_at,
            text=row.own,
            reply_to=(
                by_external.get((row.conversation_id, row.reply_to)) if row.reply_to else None
            ),
            topic=row.conversation_id,
            forwarded=row.forwarded,
        )
        for row in rows
    ]
    by_id = {row.message_id: row for row in rows}
    groups: list[tuple[str, list[Any]]] = []
    for talk in group_talks(messages):
        ordered = [by_id[message_id] for message_id in talk.message_ids]
        groups.append((talk.id, ordered))
    return groups


def snapshot_talk_shapes(session: Session, corpus_id: str, snapshot_id: str) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    rows = load_rows(session, corpus_id, snapshot_id)
    chill_ids = {
        row.message_id
        for row in session.scalars(
            select(SnapshotReplyOpportunity).where(
                SnapshotReplyOpportunity.snapshot_id == snapshot_id,
                SnapshotReplyOpportunity.corpus_id == corpus_id,
                SnapshotReplyOpportunity.chill_candidate.is_(True),
            )
        )
    }
    session.execute(
        delete(SnapshotTalkShape).where(
            SnapshotTalkShape.snapshot_id == snapshot_id,
            SnapshotTalkShape.corpus_id == corpus_id,
        )
    )
    written = 0
    for talk_id, talk_rows in _talk_groups(rows):
        ordered = sorted(talk_rows, key=lambda item: (item.sent_at, item.message_id))
        senders = [row.sender_id for row in ordered]
        resolved = {sender for sender in senders if sender is not None}
        eligible = (
            len(ordered) >= MIN_MESSAGES
            and len(resolved) >= MIN_SENDERS
            and _alternations(senders) >= MIN_ALTERNATIONS
        )
        tension_raw = [_scores(row.own)[0] for row in ordered]
        warmth_raw = [_scores(row.own)[1] for row in ordered]
        repair_raw = [_scores(row.own)[2] for row in ordered]
        tension = _interpolate(tension_raw)
        warmth = _interpolate(warmth_raw)
        repair = _interpolate(repair_raw)
        last_bin_ids = {
            row.message_id
            for index, row in enumerate(ordered)
            if _turn_bin(index, len(ordered)) >= BINS - 2
        }
        talk_chill = bool(chill_ids & last_bin_ids)
        archetype = (
            classify_archetype(tension, warmth, repair, talk_chill=talk_chill)
            if eligible
            else "flat"
        )
        first = ordered[0]
        session.add(
            SnapshotTalkShape(
                snapshot_id=snapshot_id,
                talk_id=talk_id,
                corpus_id=corpus_id,
                first_message_id=first.message_id,
                revision_id=first.revision_id,
                archetype=archetype,
                n_messages=len(ordered),
                state="ok" if eligible else "partial",
            )
        )
        written += 1
    session.flush()
    return written


def talk_shapes(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return []
    stored = list(
        session.scalars(
            select(SnapshotTalkShape).where(
                SnapshotTalkShape.snapshot_id == snapshot_id,
                SnapshotTalkShape.corpus_id == corpus_id,
            )
        )
    )
    if not stored:
        snapshot_talk_shapes(session, corpus_id, snapshot_id)
        stored = list(
            session.scalars(
                select(SnapshotTalkShape).where(
                    SnapshotTalkShape.snapshot_id == snapshot_id,
                    SnapshotTalkShape.corpus_id == corpus_id,
                )
            )
        )
    items = [
        {
            "talk_id": row.talk_id,
            "first_message_id": row.first_message_id,
            "archetype": row.archetype,
            "n_messages": row.n_messages,
            "state": row.state,
        }
        for row in stored
    ]
    items.sort(key=lambda item: item["talk_id"])
    return items
