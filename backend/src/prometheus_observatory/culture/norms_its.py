"""Candidate norm events and descriptive segmented interrupted time series."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any

import numpy as np
from scipy import stats
from sqlalchemy.orm import Session

from ..investigations import StratumInput, compute_comparison_result
from ..tone.tokens import nfc
from .lineages import CultureRow, person_visible, scan_snapshot_rows

NORM_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tak_ne_delayut", ("так не делают", "так нельзя")),
    ("u_nas_ne_prinyato", ("у нас так не принято",)),
    ("pravila_chata", ("правила чата", "по правилам")),
    ("offtop", ("не оффтоп", "это оффтоп", "не по теме")),
    ("flood", ("хватит флудить", "не флуди")),
    ("oskorbleniya", ("без оскорблений", "не оскорбляй")),
    ("vernis_k_teme", ("вернись к теме",)),
    ("narushenie", ("это нарушение",)),
    ("preduprezhdayu", ("предупреждаю",)),
    ("moderator", ("модератор",)),
)
META_MARKERS = ("правила", "тон", "оффтоп", "как надо")
COMPETING = (
    "holiday",
    "newcomer_wave",
    "one_heavy_poster",
    "export_gap",
    "topic_shock",
)
_HAC_LAGS = (1, 2)
_Z90 = float(stats.norm.ppf(0.95))
_MIN_PRE = 8
_MIN_POST = 8
_PLACEBO_GUARD = 7
_COND_MAX = 1e12


def _pattern_hits(text: str) -> list[str]:
    folded = nfc(text).casefold()
    hits: list[str] = []
    for key, needles in NORM_PATTERNS:
        if key == "moderator":
            if "модератор" in folded and any(
                marker in folded for marker in ("правил", "чат", "флуд", "оффтоп", "тем")
            ):
                hits.append(key)
            continue
        if any(needle in folded for needle in needles):
            hits.append(key)
    if not hits and any(marker in folded for marker in META_MARKERS):
        hits.append("meta_chat")
    return hits


def detect_norm_events(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    declared_events: list[dict[str, Any]] | None = None,
    rows: Sequence[CultureRow] | None = None,
) -> list[dict[str, Any]]:
    if rows is None:
        rows = scan_snapshot_rows(session, corpus_id, snapshot_id)
    if not rows:
        return []
    activity_days = {row.activity_day for row in rows}
    by_talk: dict[str, list[CultureRow]] = defaultdict(list)
    for row in rows:
        by_talk[row.talk_id].append(row)
    events: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for talk_id, talk_rows in by_talk.items():
        talk_rows = sorted(talk_rows, key=lambda item: (item.sent_at, item.message_id))
        hits = 0
        speakers: set[str] = set()
        keys: list[str] = []
        for row in talk_rows:
            found = _pattern_hits(row.own)
            if not found:
                continue
            hits += len(found)
            keys.extend(found)
            if row.sender_id is not None:
                speakers.add(row.sender_id)
        t0 = talk_rows[0].activity_day
        later_days = len({day for day in activity_days if day > t0})
        if hits < 3 or len(speakers) < 3 or later_days < 14:
            continue
        counts: dict[str, int] = defaultdict(int)
        first_seen: dict[str, int] = {}
        for index, key in enumerate(keys):
            counts[key] += 1
            first_seen.setdefault(key, index)
        behaviour = sorted(counts, key=lambda key: (-counts[key], first_seen[key], key))[0][:40]
        pair = (talk_id, behaviour)
        if pair in seen:
            continue
        seen.add(pair)
        events.append(
            {
                "talk_id": talk_id,
                "t0_day": t0,
                "pattern_hits": hits,
                "speaker_count": len(speakers),
                "behaviour_key": behaviour,
                "state": "candidate",
            }
        )
    for declared in declared_events or []:
        talk_id = str(declared.get("talk_id") or "")
        behaviour = str(declared.get("behaviour_key") or "owner_declared")[:40]
        if not talk_id:
            continue
        pair = (talk_id, behaviour)
        if pair in seen:
            continue
        seen.add(pair)
        talk_rows = by_talk.get(talk_id) or []
        t0 = int(declared.get("t0_day") or (talk_rows[0].activity_day if talk_rows else 0))
        speakers = {row.sender_id for row in talk_rows if row.sender_id is not None}
        events.append(
            {
                "talk_id": talk_id,
                "t0_day": t0,
                "pattern_hits": int(declared.get("pattern_hits") or 0),
                "speaker_count": len(speakers),
                "behaviour_key": behaviour,
                "state": "owner_declared",
            }
        )
    events.sort(key=lambda item: (item["t0_day"], item["talk_id"], item["behaviour_key"]))
    return events


def _outcome(row: CultureRow, behaviour_key: str) -> bool | None:
    if row.sender_id is None:
        return None
    hits = _pattern_hits(row.own)
    if behaviour_key == "owner_declared":
        return bool(hits)
    if behaviour_key == "meta_chat":
        return "meta_chat" in hits or any(marker in row.own.casefold() for marker in META_MARKERS)
    return behaviour_key in hits


def _daily_series(
    rows: list[CultureRow], behaviour_key: str
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int], dict[str, Any]]:
    missing = {
        "empty_days": 0,
        "unresolved_only_days": 0,
        "observed_days": 0,
        "unresolved_messages": 0,
        "calendar_days": 0,
        "missingness_policy": "complete_case_days_dropping_unresolved_only",
    }
    if not rows:
        empty = np.zeros(0)
        return empty, empty, empty, [], missing
    first = min(row.activity_day for row in rows)
    last = max(row.activity_day for row in rows)
    days = list(range(first, last + 1))
    missing["calendar_days"] = len(days)
    eligible = defaultdict(int)
    confirmed = defaultdict(int)
    unresolved = defaultdict(int)
    for row in rows:
        day = row.activity_day
        flag = _outcome(row, behaviour_key)
        if flag is None:
            unresolved[day] += 1
            eligible[day] += 1
            missing["unresolved_messages"] += 1
            continue
        eligible[day] += 1
        if flag:
            confirmed[day] += 1
    y: list[float] = []
    t: list[float] = []
    weekday: list[int] = []
    kept: list[int] = []
    for day in days:
        if eligible[day] == 0:
            missing["empty_days"] += 1
            continue
        denom = eligible[day] - unresolved[day]
        if denom <= 0:
            missing["unresolved_only_days"] += 1
            continue
        y.append(confirmed[day] / denom)
        t.append(float(day - first))
        weekday.append(day % 7)
        kept.append(day)
    missing["observed_days"] = len(kept)
    return (
        np.asarray(y, dtype=float),
        np.asarray(t, dtype=float),
        np.asarray(weekday, dtype=int),
        kept,
        missing,
    )


def _design(t: np.ndarray, weekday: np.ndarray, t0_index: int) -> np.ndarray:
    n = len(t)
    intercept = np.ones(n)
    t0_value = float(t[t0_index]) if 0 <= t0_index < n else 0.0
    post = (t >= t0_value).astype(float)
    slope_after = np.maximum(t - t0_value, 0.0)
    cols = [intercept, t, post, slope_after]
    for dummy in range(1, 7):
        column = (weekday == dummy).astype(float)
        if column.any() and not column.all():
            cols.append(column)
    return np.column_stack(cols)


def _ols(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    beta, *_ = np.linalg.lstsq(x, y, rcond=None)
    resid = y - x @ beta
    return beta, resid


def _rank_ok(x: np.ndarray) -> bool:
    if x.size == 0:
        return False
    rank = int(np.linalg.matrix_rank(x))
    if rank < x.shape[1]:
        return False
    try:
        cond = float(np.linalg.cond(x))
    except np.linalg.LinAlgError:
        return False
    return bool(np.isfinite(cond) and cond <= _COND_MAX)


def newey_west_se(x: np.ndarray, resid: np.ndarray, lag: int) -> np.ndarray:
    n, k = x.shape
    xtx = x.T @ x
    xtx_inv = np.linalg.inv(xtx)
    meat = np.zeros((k, k))
    for t in range(n):
        xt = x[t][:, None]
        meat += (resid[t] ** 2) * (xt @ xt.T)
    for ell in range(1, lag + 1):
        weight = 1.0 - ell / (lag + 1.0)
        gamma = np.zeros((k, k))
        for t in range(ell, n):
            xt = x[t][:, None]
            xl = x[t - ell][:, None]
            gamma += resid[t] * resid[t - ell] * (xt @ xl.T)
        meat += weight * (gamma + gamma.T)
    cov = xtx_inv @ meat @ xtx_inv
    scale = n / max(n - k, 1)
    variances = np.clip(np.diag(cov) * scale, 0.0, None)
    return np.sqrt(variances)


def _empty_fit(state: str) -> dict[str, Any]:
    return {
        "ok": False,
        "state": state,
        "beta_pre_slope": None,
        "beta_level": None,
        "beta_slope": None,
        "se_pre_slope": None,
        "se_level": None,
        "se_slope": None,
        "low": None,
        "high": None,
        "low_slope": None,
        "high_slope": None,
        "hac_lag": None,
    }


def fit_segmented_its(
    y: np.ndarray, t: np.ndarray, weekday: np.ndarray, t0_index: int
) -> dict[str, Any]:
    if len(y) < _MIN_PRE + _MIN_POST or t0_index < _MIN_PRE or (len(y) - t0_index) < _MIN_POST:
        return _empty_fit("insufficient_data")
    x = _design(t, weekday, t0_index)
    if not _rank_ok(x):
        return _empty_fit("rank_deficient")
    try:
        beta, resid = _ols(x, y)
        se_by_lag = {lag: newey_west_se(x, resid, lag) for lag in _HAC_LAGS}
    except np.linalg.LinAlgError:
        return _empty_fit("rank_deficient")
    se_pre = max(float(se_by_lag[lag][1]) for lag in _HAC_LAGS)
    se_level = max(float(se_by_lag[lag][2]) for lag in _HAC_LAGS)
    se_slope = max(float(se_by_lag[lag][3]) for lag in _HAC_LAGS)
    level = float(beta[2])
    slope = float(beta[3])
    return {
        "ok": True,
        "state": "descriptive",
        "beta_pre_slope": float(beta[1]),
        "beta_level": level,
        "beta_slope": slope,
        "se_pre_slope": se_pre,
        "se_level": se_level,
        "se_slope": se_slope,
        "low": level - _Z90 * se_level,
        "high": level + _Z90 * se_level,
        "low_slope": slope - _Z90 * se_slope,
        "high_slope": slope + _Z90 * se_slope,
        "hac_lag": 2,
        "beta": beta,
        "resid": resid,
        "design": x,
    }


def placebo_pvalue(
    y: np.ndarray, t: np.ndarray, weekday: np.ndarray, t0_index: int, observed: float
) -> float | None:
    stats_obs = abs(observed)
    placebo: list[float] = []
    for index in range(_MIN_PRE, len(y) - _MIN_POST):
        if abs(index - t0_index) < _PLACEBO_GUARD:
            continue
        fit = fit_segmented_its(y, t, weekday, index)
        if not fit["ok"] or fit["beta_level"] is None:
            continue
        placebo.append(abs(float(fit["beta_level"])))
    if not placebo:
        return None
    exceed = sum(1 for value in placebo if value >= stats_obs - 1e-12)
    return (1.0 + exceed) / (1.0 + len(placebo))


def _kitagawa_manski(
    rows: list[CultureRow], t0_day: int, behaviour_key: str
) -> dict[str, float | str | None]:
    before: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    after: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    unresolved_before = [0, 0, 0]
    unresolved_after = [0, 0, 0]
    for row in rows:
        bucket = before if row.activity_day < t0_day else after
        unresolved_bucket = unresolved_before if row.activity_day < t0_day else unresolved_after
        flag = _outcome(row, behaviour_key)
        if row.sender_id is None or flag is None:
            unresolved_bucket[0] += 1
            unresolved_bucket[2] += 1
            continue
        cell = bucket[row.sender_id]
        cell[0] += 1
        if flag:
            cell[1] += 1
    before_strata = [
        StratumInput(key, key, counts[0], counts[1], counts[2])
        for key, counts in sorted(before.items())
        if counts[0] > 0
    ]
    after_strata = [
        StratumInput(key, key, counts[0], counts[1], counts[2])
        for key, counts in sorted(after.items())
        if counts[0] > 0
    ]
    if unresolved_before[0]:
        before_strata.append(
            StratumInput(
                "unresolved",
                "unresolved",
                unresolved_before[0],
                0,
                unresolved_before[2],
            )
        )
    if unresolved_after[0]:
        after_strata.append(
            StratumInput(
                "unresolved",
                "unresolved",
                unresolved_after[0],
                0,
                unresolved_after[2],
            )
        )
    if not before_strata or not after_strata:
        return {
            "kitagawa_within": None,
            "kitagawa_mix": None,
            "manski_low": None,
            "manski_high": None,
            "missingness_policy": "unresolved_stratum_manski_bounds",
        }
    result, _limitations = compute_comparison_result(before_strata, after_strata)
    kitagawa = result.get("kitagawa_decomposition") or {}
    bounds = result.get("missingness_bounds") or {}
    within_pp = kitagawa.get("within_context_change_pp")
    mix_pp = kitagawa.get("composition_change_pp")
    low_pp = bounds.get("diff_lower_pp") if bounds else None
    high_pp = bounds.get("diff_upper_pp") if bounds else None
    return {
        "kitagawa_within": None if within_pp is None else float(within_pp) / 100.0,
        "kitagawa_mix": None if mix_pp is None else float(mix_pp) / 100.0,
        "manski_low": None if low_pp is None else float(low_pp) / 100.0,
        "manski_high": None if high_pp is None else float(high_pp) / 100.0,
        "missingness_policy": "unresolved_stratum_manski_bounds",
    }


def _matched_cohort_delta(
    rows: list[CultureRow],
    t0_day: int,
    behaviour_key: str,
    *,
    other_norm_days: set[int] | None = None,
) -> float | None:
    by_day: dict[int, list[CultureRow]] = defaultdict(list)
    for row in rows:
        by_day[row.activity_day].append(row)
    days = sorted(by_day)
    if t0_day not in days and days:
        t0_day = min(days, key=lambda day: abs(day - t0_day))
    post_days = [day for day in days if day >= t0_day]
    pre_days = [day for day in days if day < t0_day]
    if len(post_days) < 7 or len(pre_days) < 7:
        return None
    width = min(len(post_days), 14)
    post_window = post_days[:width]
    post_people = {
        row.sender_id
        for day in post_window
        for row in by_day[day]
        if row.sender_id is not None
    }
    post_mix = Counter(day % 7 for day in post_window)
    blocked = set(other_norm_days or ())
    best = None
    for start in range(0, len(pre_days) - width + 1):
        window = pre_days[start : start + width]
        if any(day in blocked for day in window):
            continue
        people = {
            row.sender_id
            for day in window
            for row in by_day[day]
            if row.sender_id is not None
        }
        if post_people:
            ratio = len(people) / max(len(post_people), 1)
            if ratio < 0.8 or ratio > 1.2:
                continue
        if Counter(day % 7 for day in window) != post_mix:
            continue
        best = window
        break
    if best is None:
        return None

    def _rate(window: list[int]) -> float | None:
        chosen = [row for day in window for row in by_day[day]]
        known = [row for row in chosen if _outcome(row, behaviour_key) is not None]
        if not known:
            return None
        hits = sum(1 for row in known if _outcome(row, behaviour_key))
        return hits / len(known)

    post_rate = _rate(post_window)
    pre_rate = _rate(best)
    if post_rate is None or pre_rate is None:
        return None
    return post_rate - pre_rate


def compute_its_for_event(
    rows: list[CultureRow],
    event: dict[str, Any],
    *,
    other_norm_days: set[int] | None = None,
) -> dict[str, Any]:
    y, t, weekday, days, missing = _daily_series(rows, event["behaviour_key"])
    t0_day = int(event["t0_day"])
    if t0_day in days:
        t0_index = days.index(t0_day)
    elif days:
        later = [index for index, day in enumerate(days) if day >= t0_day]
        t0_index = later[0] if later else len(days) - 1
    else:
        t0_index = 0
    fit = fit_segmented_its(y, t, weekday, t0_index)
    placebo = None
    if fit["ok"] and fit["beta_level"] is not None:
        placebo = placebo_pvalue(y, t, weekday, t0_index, float(fit["beta_level"]))
    km = _kitagawa_manski(rows, t0_day, event["behaviour_key"])
    matched = _matched_cohort_delta(
        rows, t0_day, event["behaviour_key"], other_norm_days=other_norm_days
    )
    state = fit["state"] if not fit["ok"] else "descriptive"
    return {
        "beta_pre_slope": fit["beta_pre_slope"],
        "beta_level": fit["beta_level"],
        "beta_slope": fit["beta_slope"],
        "se_pre_slope": fit["se_pre_slope"],
        "se_level": fit["se_level"],
        "se_slope": fit["se_slope"],
        "low": fit["low"],
        "high": fit["high"],
        "low_slope": fit["low_slope"],
        "high_slope": fit["high_slope"],
        "placebo_p": placebo,
        "kitagawa_within": km["kitagawa_within"],
        "kitagawa_mix": km["kitagawa_mix"],
        "manski_low": km["manski_low"],
        "manski_high": km["manski_high"],
        "matched_cohort_delta": matched,
        "missingness": missing,
        "missingness_policy": {
            "daily_its": "complete_case_days_dropping_unresolved_only",
            "kitagawa_manski": km.get(
                "missingness_policy", "unresolved_stratum_manski_bounds"
            ),
        },
        "state": state,
        "hac_lag": fit["hac_lag"],
        "competing_explanations": list(COMPETING),
        "causal_claim": False,
        "wording": "после этого разговора доля таких реплик изменилась рядом по времени",
    }


def compute_norm_its(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    declared_events: list[dict[str, Any]] | None = None,
    rows: Sequence[CultureRow] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if rows is None:
        rows = scan_snapshot_rows(session, corpus_id, snapshot_id)
    events = detect_norm_events(
        session,
        corpus_id,
        snapshot_id,
        declared_events=declared_events,
        rows=rows,
    )
    event_days = {int(event["t0_day"]) for event in events}
    results = []
    for event in events:
        others = event_days - {int(event["t0_day"])}
        payload = compute_its_for_event(rows, event, other_norm_days=others)
        payload["talk_id"] = event["talk_id"]
        payload["behaviour_key"] = event["behaviour_key"]
        results.append(payload)
    return events, results


def visible_speakers(
    rows: Sequence[CultureRow] | None,
    talk_id: str,
    hidden: set[str],
    live: set[str] | None = None,
    *,
    session: Session | None = None,
    corpus_id: str | None = None,
    snapshot_id: str | None = None,
) -> list[str]:
    if rows is None:
        if session is None or corpus_id is None or snapshot_id is None:
            return []
        rows = scan_snapshot_rows(session, corpus_id, snapshot_id)
    found = {
        row.sender_id
        for row in rows
        if row.talk_id == talk_id and person_visible(row.sender_id, hidden, live)
    }
    return sorted(item for item in found if item is not None)
