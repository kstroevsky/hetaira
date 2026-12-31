"""Frozen ``tone-to-profiles@0.3.0`` hard-vs-weak stance signs.

``hard_pos`` / ``hard_neg`` come only from owner-verified census Question 3
(``tone_of_thing``) or targeted span readings. Cue-only ``agree`` / ``argue`` /
``sharp_*`` stay in ``weak_pos`` / ``weak_neg`` and never increment hard counts.
"""

from __future__ import annotations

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


def pair_signs(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    src_id: str,
    dst_id: str,
) -> dict[str, Any]:
    empty = {
        "hard_pos": 0,
        "hard_neg": 0,
        "weak_pos": 0,
        "weak_neg": 0,
        "unresolved": 0,
        "state": "unavailable",
    }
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
    by_external = {(row.conversation_id, row.external_id): row for row in rows}
    readings = owner_readings(session, corpus_id, snapshot_id, "tone_of_thing")
    counts = {
        "hard_pos": 0,
        "hard_neg": 0,
        "weak_pos": 0,
        "weak_neg": 0,
        "unresolved": 0,
        "state": "ok",
    }
    ordered = sorted(rows, key=lambda item: (item.conversation_id, item.sent_at, item.message_id))
    previous_by_conv: dict[str, Any] = {}
    for row in ordered:
        prior = previous_by_conv.get(row.conversation_id)
        previous_by_conv[row.conversation_id] = row
        if row.sender_id is None or row.sender_id != src_id:
            continue
        addressed = False
        if row.reply_to:
            target = by_external.get((row.conversation_id, row.reply_to))
            if target is not None and target.sender_id == dst_id:
                addressed = True
        if prior is not None and prior.sender_id == dst_id:
            addressed = True
        if not addressed:
            continue
        reading = readings.get(row.message_id)
        if reading:
            label = _q3_label(reading)
            if label in HARD_POS:
                counts["hard_pos"] += 1
                continue
            if label in HARD_NEG:
                counts["hard_neg"] += 1
                continue
            if _has_target_span(reading) and label in HARD_POS | HARD_NEG:
                if label in HARD_POS:
                    counts["hard_pos"] += 1
                else:
                    counts["hard_neg"] += 1
                continue
            if label in UNRESOLVED_Q3 or not label:
                counts["unresolved"] += 1
                continue
        weak = _weak_polarity(row.own)
        if weak == "weak_pos":
            counts["weak_pos"] += 1
        elif weak == "weak_neg":
            counts["weak_neg"] += 1
        else:
            counts["unresolved"] += 1
    return counts
