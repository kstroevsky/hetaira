"""Frozen ``tone-to-profiles@0.3.0`` hard-vs-weak stance signs.

``hard_pos`` / ``hard_neg`` come only from owner-verified census Question 3
(``tone_of_thing``) or targeted span readings. Cue-only ``agree`` / ``argue`` /
``sharp_*`` stay in ``weak_pos`` / ``weak_neg`` and never increment hard counts.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import CorpusSnapshot, Participant
from ..models_profiles import PersonProfileSettings
from .cues import detect_cues, left_act_negated
from .tokens import nfc, split_tokens, word_tokens
from .voice import load_rows, owner_readings

HARD_POS = frozenset({"хорошо"})
HARD_NEG = frozenset({"плохо"})
UNRESOLVED_Q3 = frozenset({"и так и так", "без оценки", "не понять"})
_AGREE = ("согласен", "согласна", "согласны", "поддерживаю", "именно")


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def _person_ok(session: Session, corpus_id: str, participant_id: str) -> bool:
    person = session.get(Participant, participant_id)
    return person is not None and person.corpus_id == corpus_id


def _hidden_ids(session: Session, corpus_id: str) -> set[str]:
    off_ids = {
        str(item)
        for item in session.scalars(
            select(PersonProfileSettings.participant_id).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.profile_off.is_(True),
            )
        )
    }
    return off_ids | set(excluded_participants(session, corpus_id))


def _q3_label(value: dict[str, Any]) -> str:
    return str(
        value.get("label")
        or value.get("value")
        or value.get("stance")
        or value.get("evaluation")
        or ""
    )


def _has_target_span(value: dict[str, Any]) -> bool:
    start, end = value.get("target_start"), value.get("target_end")
    return type(start) is int and type(end) is int and 0 <= start < end


def _weak_polarity(own: str) -> str | None:
    names = detect_cues(own).names
    if names & {"sharp_you", "sharp_deny", "argue"}:
        return "weak_neg"
    source = nfc(own)
    words = word_tokens(split_tokens(source))
    agree_hit = False
    for index, token in enumerate(words):
        if token.text.casefold() not in _AGREE:
            continue
        if left_act_negated(source, words, index):
            continue
        agree_hit = True
        break
    if agree_hit or "soften" in names or "support" in names:
        return "weak_pos"
    return None


_EMPTY_SIGNS = {
    "hard_pos": 0,
    "hard_neg": 0,
    "weak_pos": 0,
    "weak_neg": 0,
    "unresolved": 0,
    "state": "unavailable",
}
_OK_ZERO_SIGNS = {**_EMPTY_SIGNS, "state": "ok"}


def _participant_ids(session: Session, corpus_id: str) -> set[str]:
    return {
        str(item)
        for item in session.scalars(
            select(Participant.id).where(Participant.corpus_id == corpus_id)
        )
    }


def _row_sign_bucket(row: Any, reading: dict[str, Any] | None) -> str:
    if reading:
        label = _q3_label(reading)
        if label in HARD_POS:
            return "hard_pos"
        if label in HARD_NEG:
            return "hard_neg"
        if _has_target_span(reading) and label in HARD_POS | HARD_NEG:
            return "hard_pos" if label in HARD_POS else "hard_neg"
        if label in UNRESOLVED_Q3 or not label:
            return "unresolved"
    weak = _weak_polarity(row.own)
    if weak == "weak_pos":
        return "weak_pos"
    if weak == "weak_neg":
        return "weak_neg"
    return "unresolved"


def _index_directed_pair_signs(
    rows: list[Any], readings: dict[str, dict[str, Any]]
) -> dict[tuple[str, str], dict[str, Any]]:
    by_external = {(row.conversation_id, row.external_id): row for row in rows}
    ordered = sorted(rows, key=lambda item: (item.conversation_id, item.sent_at, item.message_id))
    previous_by_conv: dict[str, Any] = {}
    counts: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {**_OK_ZERO_SIGNS}
    )
    for row in ordered:
        prior = previous_by_conv.get(row.conversation_id)
        previous_by_conv[row.conversation_id] = row
        if row.sender_id is None:
            continue
        destinations: set[str] = set()
        if row.reply_to:
            target = by_external.get((row.conversation_id, row.reply_to))
            if target is not None and target.sender_id is not None:
                destinations.add(target.sender_id)
        if prior is not None and prior.sender_id is not None:
            destinations.add(prior.sender_id)
        destinations.discard(row.sender_id)
        if not destinations:
            continue
        bucket = _row_sign_bucket(row, readings.get(row.message_id))
        for dst_id in destinations:
            counts[(row.sender_id, dst_id)][bucket] += 1
    return dict(counts)


@dataclass(frozen=True, slots=True)
class StanceSnapshotContext:
    """Request-scoped directed stance matrix for in-memory ``pair_signs`` lookups."""

    corpus_id: str
    snapshot_id: str
    snapshot_ok: bool
    participant_ids: frozenset[str]
    hidden_ids: frozenset[str]
    pair_counts: dict[tuple[str, str], dict[str, Any]]


def build_stance_snapshot_context(
    session: Session, corpus_id: str, snapshot_id: str
) -> StanceSnapshotContext:
    """Load ownership, hide-sets, rows, and owner readings once per snapshot."""
    snapshot_ok = _snapshot_ok(session, corpus_id, snapshot_id)
    if not snapshot_ok:
        return StanceSnapshotContext(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            snapshot_ok=False,
            participant_ids=frozenset(),
            hidden_ids=frozenset(),
            pair_counts={},
        )
    participant_ids = frozenset(_participant_ids(session, corpus_id))
    hidden_ids = frozenset(_hidden_ids(session, corpus_id))
    rows = load_rows(session, corpus_id, snapshot_id)
    readings = owner_readings(session, corpus_id, snapshot_id, "tone_of_thing")
    return StanceSnapshotContext(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        snapshot_ok=True,
        participant_ids=participant_ids,
        hidden_ids=hidden_ids,
        pair_counts=_index_directed_pair_signs(rows, readings),
    )


def _pair_signs_from_context(
    context: StanceSnapshotContext, src_id: str, dst_id: str
) -> dict[str, Any]:
    if not context.snapshot_ok:
        return dict(_EMPTY_SIGNS)
    if src_id not in context.participant_ids or dst_id not in context.participant_ids:
        return dict(_EMPTY_SIGNS)
    if src_id in context.hidden_ids or dst_id in context.hidden_ids:
        return dict(_EMPTY_SIGNS)
    if src_id == dst_id:
        return dict(_OK_ZERO_SIGNS)
    found = context.pair_counts.get((src_id, dst_id))
    if found is None:
        return dict(_OK_ZERO_SIGNS)
    return dict(found)


def pair_signs(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    src_id: str,
    dst_id: str,
    *,
    context: StanceSnapshotContext | None = None,
) -> dict[str, Any]:
    if context is not None:
        if context.corpus_id != corpus_id or context.snapshot_id != snapshot_id:
            return dict(_EMPTY_SIGNS)
        return _pair_signs_from_context(context, src_id, dst_id)
    empty = dict(_EMPTY_SIGNS)
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return empty
    if not _person_ok(session, corpus_id, src_id) or not _person_ok(session, corpus_id, dst_id):
        return empty
    hidden = _hidden_ids(session, corpus_id)
    if src_id in hidden or dst_id in hidden:
        return empty
    if src_id == dst_id:
        return {**empty, "state": "ok"}
    rows = load_rows(session, corpus_id, snapshot_id)
    readings = owner_readings(session, corpus_id, snapshot_id, "tone_of_thing")
    indexed = _index_directed_pair_signs(rows, readings)
    found = indexed.get((src_id, dst_id))
    if found is None:
        return dict(_OK_ZERO_SIGNS)
    return dict(found)


def pair_signs_batch(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    pairs: list[tuple[str, str]] | None = None,
    *,
    context: StanceSnapshotContext | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Score directed stance pairs from one request-scoped snapshot context."""
    ctx = context or build_stance_snapshot_context(session, corpus_id, snapshot_id)
    if pairs is None:
        people = sorted(ctx.participant_ids)
        pairs = [(src, dst) for src in people for dst in people if src != dst]
    return {
        (src, dst): pair_signs(
            session, corpus_id, snapshot_id, src, dst, context=ctx
        )
        for src, dst in pairs
    }
