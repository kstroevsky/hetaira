"""FORM-10 after-act outcomes. Two estimands stay separate.

Estimand 1 is a descriptive ``after_class`` form count, including
«никто не ответил». Estimand 2 is tone/uptake: a missing next turn is
unresolved and enters Manski bounds. Silence is never consensus.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Conversation, CorpusSnapshot, Message, MessageRevision, SnapshotMessageRevision
from ..models_tone import SnapshotToneFact
from ..snapshot_facts import _as_utc
from .cues import ACT_CUES, has_cue
from .facts import AFTER_LAUGH, AFTER_NONE, AFTER_WARM
from .quantify import manski_unresolved_bounds

FOLLOW_ACTS = frozenset({"thanks", "sorry", "support", "welcome"})
MATCH_LIMIT = 3
REPLY_WINDOW = timedelta(minutes=60)
TALK_AGAIN = timedelta(days=7)
FORM10_DRAWS = 2_000


def _length_group(text: str) -> str:
    n = len(text or "")
    if n < 40:
        return "short"
    if n < 120:
        return "medium"
    return "long"


def _part_of_day(moment) -> int:
    return _as_utc(moment).hour // 6


def _isolated_rows(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            Message.id,
            Message.conversation_id,
            Message.external_id,
            Message.sender_id,
            Message.sent_at,
            Message.reply_to_external_id,
            Message.source_tombstone,
            MessageRevision.text,
            SnapshotToneFact.talk_id,
            SnapshotToneFact.activity_day,
            SnapshotToneFact.cues,
            SnapshotToneFact.after_class,
            SnapshotToneFact.next_message_id,
            SnapshotToneFact.next_gap_seconds,
            SnapshotToneFact.next_turn_missing,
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
    talk_seen: dict[str, int] = defaultdict(int)
    for item in session.execute(statement):
        (
            message_id,
            conversation_id,
            external_id,
            sender_id,
            sent_at,
            reply_to,
            source_tombstone,
            text,
            talk_id,
            activity_day,
            cues,
            after_class,
            next_message_id,
            next_gap_seconds,
            next_turn_missing,
        ) = item
        before = talk_seen[talk_id]
        talk_seen[talk_id] += 1
        rows.append(
            {
                "message_id": message_id,
                "conversation_id": conversation_id,
                "external_id": external_id,
                "sender_id": sender_id,
                "sent_at": _as_utc(sent_at),
                "reply_to_external_id": reply_to,
                "source_tombstone": bool(source_tombstone),
                "is_reply": bool(reply_to),
                "text": text or "",
                "talk_id": talk_id,
                "activity_day": int(activity_day),
                "cues": int(cues or 0),
                "after_class": after_class,
                "next_message_id": next_message_id,
                "next_gap_seconds": next_gap_seconds,
                "next_turn_missing": bool(next_turn_missing),
                "length_group": _length_group(text or ""),
                "part_of_day": _part_of_day(sent_at),
                "talk_before": before,
                "parent_unresolved": False,
            }
        )
    present = {
        (row["conversation_id"], row["external_id"]): row for row in rows
    }
    for row in rows:
        parent_ext = row["reply_to_external_id"]
        if not parent_ext:
            continue
        parent = present.get((row["conversation_id"], parent_ext))
        if parent is None or parent["source_tombstone"]:
            row["parent_unresolved"] = True
    return rows


def _act_names(mask: int) -> list[str]:
    return [name for name in sorted(FOLLOW_ACTS) if has_cue(mask, name)]


def _match_controls(act: dict[str, Any], pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for row in pool:
        if row["message_id"] == act["message_id"]:
            continue
        if _act_names(row["cues"]):
            continue
        if row["is_reply"] != act["is_reply"]:
            continue
        if row["length_group"] != act["length_group"]:
            continue
        if row["part_of_day"] != act["part_of_day"]:
            continue
        if row["talk_before"] != act["talk_before"]:
            continue
        matched.append(row)
        if len(matched) >= MATCH_LIMIT:
            break
    return matched


def _answered_within_60(row: dict[str, Any]) -> bool:
    if row["next_turn_missing"] or row["next_message_id"] is None:
        return False
    gap = row["next_gap_seconds"]
    return gap is not None and int(gap) <= int(REPLY_WINDOW.total_seconds())


def _talk_again(
    row: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    later: list[dict[str, Any]],
) -> bool | None:
    if row["sender_id"] is None:
        return None
    nxt = by_id.get(row["next_message_id"] or "")
    if nxt is None or nxt["sender_id"] is None:
        return None
    pair = {row["sender_id"], nxt["sender_id"]}
    if len(pair) < 2:
        return False
    horizon = row["sent_at"] + TALK_AGAIN
    for item in later:
        if item["sent_at"] <= row["sent_at"]:
            continue
        if item["sent_at"] > horizon:
            break
        if item["sender_id"] in pair and item["talk_id"] != row["talk_id"]:
            return True
    return False


def _share(rows: list[dict[str, Any]], predicate: Callable[[dict[str, Any]], bool]) -> float | None:
    if not rows:
        return None
    return sum(1 for row in rows if predicate(row)) / len(rows)


def _warm_or_laugh(row: dict[str, Any]) -> bool:
    return row["after_class"] in {AFTER_WARM, AFTER_LAUGH}


def _talk_again_marked(row: dict[str, Any]) -> bool:
    return bool(row.get("talk_again"))


def _outcome_bootstrap(
    act_rows: list[dict[str, Any]],
    control_rows: list[dict[str, Any]],
    predicate: Callable[[dict[str, Any]], bool],
    *,
    seed: str,
    draws: int = FORM10_DRAWS,
) -> dict[str, Any]:
    """Resample whole activity days; FORM-10 range is the 90% interval of the share difference."""
    days = sorted(
        {int(row["activity_day"]) for row in act_rows}
        | {int(row["activity_day"]) for row in control_rows}
    )
    observed_act = _share(act_rows, predicate)
    observed_control = _share(control_rows, predicate)
    observed = (
        None
        if observed_act is None or observed_control is None
        else observed_act - observed_control
    )
    empty = {
        "draws": draws,
        "difference": observed,
        "low": None,
        "high": None,
        "act_share": observed_act,
        "control_share": observed_control,
        "seed": seed,
    }
    if not days or observed is None:
        return empty
    material = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    diffs: list[float] = []
    act_by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
    control_by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in act_rows:
        act_by_day[int(row["activity_day"])].append(row)
    for row in control_rows:
        control_by_day[int(row["activity_day"])].append(row)
    for _ in range(draws):
        sampled = rng.choice(days, size=len(days), replace=True)
        drawn_acts: list[dict[str, Any]] = []
        drawn_controls: list[dict[str, Any]] = []
        for day in sampled:
            drawn_acts.extend(act_by_day[int(day)])
            drawn_controls.extend(control_by_day[int(day)])
        act_share = _share(drawn_acts, predicate)
        control_share = _share(drawn_controls, predicate)
        if act_share is None or control_share is None:
            continue
        diffs.append(act_share - control_share)
    if not diffs:
        return empty
    low, high = np.quantile(np.asarray(diffs, dtype=float), [0.05, 0.95])
    return {
        "draws": draws,
        "accepted_draws": len(diffs),
        "difference": float(observed),
        "low": float(low),
        "high": float(high),
        "act_share": float(observed_act),
        "control_share": float(observed_control),
        "seed": seed,
    }


def _day_bootstrap_difference(
    act_rows: list[dict[str, Any]],
    control_rows: list[dict[str, Any]],
    *,
    seed: str = "form10",
    draws: int = FORM10_DRAWS,
) -> dict[str, Any]:
    answered = _outcome_bootstrap(
        act_rows, control_rows, _answered_within_60, seed=f"{seed}:answered", draws=draws
    )
    warmth = _outcome_bootstrap(
        act_rows, control_rows, _warm_or_laugh, seed=f"{seed}:warmth", draws=draws
    )
    again = _outcome_bootstrap(
        act_rows, control_rows, _talk_again_marked, seed=f"{seed}:talk_again", draws=draws
    )
    return {
        "draws": draws,
        "seed": seed,
        "answered_within_60": answered,
        "warmth_or_laughter": warmth,
        "talk_again": again,
        "difference": answered["difference"],
        "low": answered["low"],
        "high": answered["high"],
        "act_share": answered["act_share"],
        "control_share": answered["control_share"],
    }


def after_act_outcomes(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    seed: str = "form10",
) -> dict[str, Any]:
    rows = _isolated_rows(session, corpus_id, snapshot_id)
    by_id = {row["message_id"]: row for row in rows}
    later = sorted(rows, key=lambda item: (item["sent_at"], item["message_id"]))
    acts = [row for row in rows if _act_names(row["cues"])]
    ordinary = [row for row in rows if not _act_names(row["cues"])]

    form_counts: dict[str, int] = defaultdict(int)
    answered = 0
    unanswered = 0
    uptake_marked = 0
    uptake_unresolved = 0
    uptake_unmarked = 0
    talk_again_marked = 0
    talk_again_unresolved = 0
    talk_again_unmarked = 0
    matched_n = 0
    control_answered = 0
    items: list[dict[str, Any]] = []

    for act in acts:
        form_counts[act["after_class"]] += 1
        missing = act["next_turn_missing"] or act["after_class"] == AFTER_NONE
        parent_unresolved = bool(act.get("parent_unresolved"))
        if missing:
            unanswered += 1
        else:
            if _answered_within_60(act):
                answered += 1
            else:
                unanswered += 1
        # Estimand 1: missing next turn is the form outcome «никто не ответил».
        # A deleted/missing parent is not silence and does not rewrite the form.
        descriptive = {
            "after_class": AFTER_NONE if missing else act["after_class"],
            "answered_within_60": False if missing else _answered_within_60(act),
            "form_outcome": True,
            "parent_unresolved": parent_unresolved,
        }
        # Estimand 2: missing next turn or a deleted/missing parent is unresolved.
        if missing or parent_unresolved:
            uptake_unresolved += 1
            talk_again_unresolved += 1
            uptake_state = "unresolved"
            talk_state = "unresolved"
            act["talk_again"] = False
        else:
            warm = act["after_class"] in {AFTER_WARM, AFTER_LAUGH}
            if warm:
                uptake_marked += 1
                uptake_state = "marked"
            else:
                uptake_unmarked += 1
                uptake_state = "unmarked"
            again = _talk_again(act, by_id, later)
            if again is None:
                talk_again_unresolved += 1
                talk_state = "unresolved"
            elif again:
                talk_again_marked += 1
                talk_state = "marked"
            else:
                talk_again_unmarked += 1
                talk_state = "unmarked"
            act["talk_again"] = again is True
        controls = _match_controls(act, ordinary)
        matched_n += len(controls)
        control_answered += sum(1 for item in controls if _answered_within_60(item))
        items.append(
            {
                "message_id": act["message_id"],
                "acts": _act_names(act["cues"]),
                "sender_id": act["sender_id"],
                "estimand_1": descriptive,
                "estimand_2": {
                    "uptake": uptake_state,
                    "talk_again": talk_state,
                    "missing_next_is_unresolved": missing,
                    "parent_unresolved": parent_unresolved,
                },
                "matched_control_ids": [item["message_id"] for item in controls],
            }
        )

    n_acts = len(acts)
    uptake_bounds = manski_unresolved_bounds(uptake_marked, uptake_unmarked, uptake_unresolved)
    talk_bounds = manski_unresolved_bounds(
        talk_again_marked, talk_again_unmarked, talk_again_unresolved
    )
    matched_controls: list[dict[str, Any]] = []
    seen_controls: set[str] = set()
    for item in items:
        for control_id in item["matched_control_ids"]:
            if control_id in seen_controls:
                continue
            seen_controls.add(control_id)
            control = next((row for row in ordinary if row["message_id"] == control_id), None)
            if control is not None:
                again = _talk_again(control, by_id, later)
                control["talk_again"] = again is True
                matched_controls.append(control)
    bootstrap = _day_bootstrap_difference(acts, matched_controls, seed=seed)
    return {
        "form": "FORM-10",
        "wording": "следом",
        "causal": False,
        "act_count": n_acts,
        "estimand_1_descriptive": {
            "after_class_counts": dict(sorted(form_counts.items())),
            "answered_within_60": answered,
            "никто_не_ответил": int(form_counts.get(AFTER_NONE, 0) + unanswered - answered)
            if n_acts
            else 0,
            "unanswered_or_late": unanswered,
            "reply_rate": None if n_acts == 0 else answered / n_acts,
            "matched_controls": matched_n,
            "control_answered_within_60": control_answered,
            "act_share": bootstrap["act_share"],
            "control_share": bootstrap["control_share"],
            "share_difference": bootstrap["difference"],
            "bootstrap": bootstrap,
            "note": "описательный исход формы, не доля тона",
        },
        "estimand_2_uptake": {
            "warmth_or_laughter_marked": uptake_marked,
            "unmarked": uptake_unmarked,
            "unresolved": uptake_unresolved,
            "manski": uptake_bounds,
            "talk_again": talk_bounds,
            "silence_is_consensus": False,
            "imputed_missing_as_zero": False,
        },
        "items": items,
        "act_cues_considered": sorted(FOLLOW_ACTS & ACT_CUES),
    }
