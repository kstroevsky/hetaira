"""E1 within-person linguistic signals. Non-diagnostic; competing explanations always."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Participant
from ..models_profiles import LabClinicalWindow, LabMessageFact
from ..models_profiles import new_id as profile_new_id
from .facts import scan_lab_rows
from .gate import (
    E1_BASELINE_CAVEAT,
    E1_COMPETING,
    E1_PPV_CAVEAT,
    bootstrap_interval,
    finite_or_none,
    intervals_overlap,
    mad,
    median,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

BASELINE_FLOOR = 20
WINDOW_FLOOR = 12
EPISODE_FLOOR = 3
EFFECT_GATE = 2.5
EPS = 1e-6
LATE_NIGHT_HOURS = frozenset(range(0, 6))

SIGNAL_KEYS = (
    "absolutist_rate",
    "i_talk_rate",
    "late_night_share",
    "emotion_lemma_density",
)


def _competing_payload() -> dict[str, Any]:
    return {
        "baseline_caveat": E1_BASELINE_CAVEAT,
        "ppv_caveat": E1_PPV_CAVEAT,
        "explanations": list(E1_COMPETING),
    }


def _eligible_people(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Participant]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant).where(Participant.corpus_id == corpus_id).order_by(Participant.id.asc())
    ).scalars()
    return {person.id: person for person in people if person.id not in suppressed}


def _person_day_series(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[int, dict[str, float]]]:
    facts = {
        row.message_id: row
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    scan = scan_lab_rows(session, corpus_id, snapshot_id)
    series: dict[str, dict[int, dict[str, float]]] = defaultdict(
        lambda: defaultdict(
            lambda: {
                "own_words": 0.0,
                "absolutist_hits": 0.0,
                "i_talk_hits": 0.0,
                "emotion_lemma_count": 0.0,
                "messages": 0.0,
                "late_night": 0.0,
            }
        )
    )
    for row in scan:
        if row.sender_id is None or row.forwarded:
            continue
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        day = series[row.sender_id][fact.activity_day]
        day["own_words"] += float(fact.own_words)
        day["absolutist_hits"] += float(fact.absolutist_hits)
        day["i_talk_hits"] += float(fact.i_talk_hits)
        day["emotion_lemma_count"] += float(fact.emotion_lemma_count)
        day["messages"] += 1.0
        hour = fact.hour_local
        if hour is not None and hour in LATE_NIGHT_HOURS:
            day["late_night"] += 1.0
    return series


def _daily_signal(day: dict[str, float], signal_key: str) -> float | None:
    if signal_key == "late_night_share":
        if day["messages"] <= 0:
            return None
        return day["late_night"] / day["messages"]
    words = day["own_words"]
    if words <= 0:
        return None
    if signal_key == "absolutist_rate":
        return day["absolutist_hits"] / words
    if signal_key == "i_talk_rate":
        return day["i_talk_hits"] / words
    if signal_key == "emotion_lemma_density":
        return day["emotion_lemma_count"] / words
    return None


def _chat_shift(
    series: dict[str, dict[int, dict[str, float]]],
    signal_key: str,
    baseline_days: list[int],
    window_days: list[int],
) -> tuple[float | None, float | None]:
    baseline_vals: list[float] = []
    window_vals: list[float] = []
    for person_days in series.values():
        for day in baseline_days:
            payload = person_days.get(day)
            if payload is None:
                continue
            value = _daily_signal(payload, signal_key)
            if value is not None:
                baseline_vals.append(value)
        for day in window_days:
            payload = person_days.get(day)
            if payload is None:
                continue
            value = _daily_signal(payload, signal_key)
            if value is not None:
                window_vals.append(value)
    base = median(baseline_vals)
    window = median(window_vals)
    if base is None or window is None:
        return None, None
    return window - base, None


def compute_clinical_windows(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
) -> int:
    session.execute(
        delete(LabClinicalWindow).where(
            LabClinicalWindow.corpus_id == corpus_id,
            LabClinicalWindow.snapshot_id == snapshot_id,
            LabClinicalWindow.run_id == run_id,
        )
    )
    people = _eligible_people(session, corpus_id, snapshot_id)
    series = _person_day_series(session, corpus_id, snapshot_id)
    written = 0
    for participant_id in sorted(people):
        days_map = series.get(participant_id, {})
        active_days = sorted(days_map)
        if len(active_days) < BASELINE_FLOOR + WINDOW_FLOOR:
            if active_days:
                session.add(
                    LabClinicalWindow(
                        id=profile_new_id(),
                        corpus_id=corpus_id,
                        run_id=run_id,
                        snapshot_id=snapshot_id,
                        participant_id=participant_id,
                        signal_key="absolutist_rate",
                        window_start_day=active_days[0],
                        window_end_day=active_days[-1],
                        baseline_median=None,
                        window_median=None,
                        mad=None,
                        effect=None,
                        boot_low=None,
                        boot_high=None,
                        days_baseline=max(0, len(active_days) - WINDOW_FLOOR),
                        days_window=min(WINDOW_FLOOR, len(active_days)),
                        state="little_data",
                        competing=_competing_payload(),
                        evidence=[],
                    )
                )
                written += 1
            continue
        window_days = active_days[-WINDOW_FLOOR:]
        baseline_days = active_days[:-WINDOW_FLOOR]
        if len(baseline_days) < BASELINE_FLOOR or len(window_days) < WINDOW_FLOOR:
            continue
        for signal_key in SIGNAL_KEYS:
            baseline_vals = [
                value
                for day in baseline_days
                if (value := _daily_signal(days_map[day], signal_key)) is not None
            ]
            window_vals = [
                value
                for day in window_days
                if (value := _daily_signal(days_map[day], signal_key)) is not None
            ]
            if len(window_vals) < EPISODE_FLOOR:
                state = "little_data"
                effect = None
                boot_low = None
                boot_high = None
                base_med = median(baseline_vals)
                win_med = median(window_vals)
                mad_u = mad(baseline_vals)
            else:
                base_med = median(baseline_vals)
                win_med = median(window_vals)
                mad_u = mad(baseline_vals)
                if base_med is None or win_med is None:
                    state = "little_data"
                    effect = None
                    boot_low = None
                    boot_high = None
                else:
                    seed = seed_bytes(run_id, participant_id, signal_key)
                    _, boot_low, boot_high = bootstrap_interval(
                        [value - base_med for value in window_vals],
                        seed=seed,
                    )
                    effect = (win_med - base_med) / max(mad_u, EPS)
                    chat_delta, _ = _chat_shift(series, signal_key, baseline_days, window_days)
                    flagged = abs(effect) >= EFFECT_GATE and (
                        (boot_low is not None and boot_low > 0)
                        or (boot_high is not None and boot_high < 0)
                    )
                    if (
                        flagged
                        and chat_delta is not None
                        and boot_low is not None
                        and boot_high is not None
                        and intervals_overlap(boot_low, boot_high, chat_delta, chat_delta)
                    ):
                        state = "unstable"
                    elif flagged:
                        state = "shown"
                    else:
                        state = "unstable"
            payload = sanitize_lab_payload(
                {
                    "signal_key": signal_key,
                    "competing": _competing_payload(),
                    "state": state,
                }
            )
            session.add(
                LabClinicalWindow(
                    id=profile_new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=participant_id,
                    signal_key=signal_key,
                    window_start_day=window_days[0],
                    window_end_day=window_days[-1],
                    baseline_median=finite_or_none(base_med),
                    window_median=finite_or_none(win_med),
                    mad=finite_or_none(mad_u),
                    effect=finite_or_none(effect),
                    boot_low=finite_or_none(boot_low),
                    boot_high=finite_or_none(boot_high),
                    days_baseline=len(baseline_days),
                    days_window=len(window_days),
                    state=str(payload["state"]),
                    competing=payload["competing"],
                    evidence=[],
                )
            )
            written += 1
    session.flush()
    return written


def read_clinical_windows(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str, participant_id: str
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(LabClinicalWindow)
        .where(
            LabClinicalWindow.corpus_id == corpus_id,
            LabClinicalWindow.snapshot_id == snapshot_id,
            LabClinicalWindow.run_id == run_id,
            LabClinicalWindow.participant_id == participant_id,
        )
        .order_by(LabClinicalWindow.signal_key.asc(), LabClinicalWindow.window_start_day.asc())
    ).scalars()
    payload = []
    for row in rows:
        item = {
            "id": row.id,
            "participant_id": row.participant_id,
            "signal_key": row.signal_key,
            "window_start_day": row.window_start_day,
            "window_end_day": row.window_end_day,
            "baseline_median": row.baseline_median,
            "window_median": row.window_median,
            "mad": row.mad,
            "effect": row.effect,
            "boot_low": row.boot_low,
            "boot_high": row.boot_high,
            "days_baseline": row.days_baseline,
            "days_window": row.days_window,
            "state": row.state,
            "competing": row.competing or _competing_payload(),
            "evidence": row.evidence or [],
        }
        payload.append(sanitize_lab_payload(item))
    return payload
