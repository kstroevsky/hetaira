"""Critical Slowing Down windows. Experimental patterns, never a mood diagnosis."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Participant
from ..models_profiles import LabCsdWindow, LabMessageFact
from ..models_profiles import new_id as profile_new_id
from .facts import scan_lab_rows, tokenize
from .gate import (
    E1_PPV_CAVEAT,
    finite_or_none,
    mad,
    median,
    require_snapshot,
    require_submodule,
    rng_from_seed,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

BASELINE_FLOOR = 40
WINDOW_DAYS = 14
EFFECT_GATE = 2.5
EPS = 1e-9
PERMUTATIONS = 1000
BOOTSTRAP_DRAWS = 1000
LATE_NIGHT_HOURS = frozenset(range(0, 6))
SIGNAL_KEYS = (
    "activity",
    "late_night",
    "withdraw",
    "hedge",
    "named_distress_share",
)
HEDGE_FORMS = frozenset(
    {"кажется", "вроде", "типа", "наверное", "хз", "может"}
)
DISTRESS_FORMS = frozenset({"устал", "устала", "надоело"})
_MAYBE = re.compile(r"может\s+быть", re.IGNORECASE)

CSD_HELMICH_CAVEAT = (
    "ранние предупреждающие сигналы в психопатологии не готовы к клиническому "
    "использованию (Helmich 2024); это экспериментальный паттерн ряда, не оценка состояния"
)
CSD_COMPETING = (
    "рабочая перегрузка или дедлайн",
    "ссора или конфликтная нить",
    "поездка или смена режима",
    "шутка / ролевая игра / цитата",
    "событие всего чата",
)


def _competing_payload() -> dict[str, Any]:
    return {
        "helmich_caveat": CSD_HELMICH_CAVEAT,
        "ppv_caveat": E1_PPV_CAVEAT,
        "explanations": list(CSD_COMPETING),
        "clinical_use": False,
    }


def _eligible_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    return {pid for pid in people if pid not in suppressed}


def lag1_acf(values: list[float] | np.ndarray) -> float | None:
    array = np.asarray(list(values), dtype=float)
    if array.size < 3:
        return None
    left, right = array[:-1], array[1:]
    if float(np.std(left)) < EPS or float(np.std(right)) < EPS:
        return 0.0
    corr = float(np.corrcoef(left, right)[0, 1])
    if not math.isfinite(corr):
        return None
    return corr


def rolling_variance(values: list[float] | np.ndarray) -> float | None:
    array = np.asarray(list(values), dtype=float)
    if array.size < 2:
        return None
    return float(np.var(array, ddof=1))


def sample_skewness(values: list[float] | np.ndarray) -> float | None:
    array = np.asarray(list(values), dtype=float)
    if array.size < 3:
        return None
    centred = array - float(np.mean(array))
    moment2 = float(np.mean(centred**2))
    if moment2 < EPS:
        return 0.0
    moment3 = float(np.mean(centred**3))
    return moment3 / (moment2**1.5)


def kendall_tau(values: list[float] | np.ndarray) -> float | None:
    array = np.asarray(list(values), dtype=float)
    n = int(array.size)
    if n < 3:
        return None
    concordant = 0
    discordant = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            delta = float(array[j] - array[i])
            if delta > 0:
                concordant += 1
            elif delta < 0:
                discordant += 1
    denom = n * (n - 1) / 2.0
    if denom <= 0:
        return None
    return (concordant - discordant) / denom


def permutation_kendall_p(
    values: list[float] | np.ndarray, *, seed: bytes, draws: int = PERMUTATIONS
) -> float | None:
    observed = kendall_tau(values)
    if observed is None:
        return None
    array = np.asarray(list(values), dtype=float)
    rng = rng_from_seed(seed)
    extreme = 0
    target = abs(observed)
    for _ in range(draws):
        shuffled = rng.permutation(array)
        tau = kendall_tau(shuffled)
        if tau is not None and abs(tau) >= target - 1e-15:
            extreme += 1
    return (extreme + 1) / (draws + 1)


def active_day_values(day_map: dict[int, float]) -> tuple[list[int], list[float]]:
    """Keep only days with an observation. Missing calendar days stay missing."""
    days = sorted(day_map)
    return days, [float(day_map[day]) for day in days]


def _hedge_hits(text: str) -> int:
    tokens = [token.casefold() for token in tokenize(text)]
    hits = sum(1 for token in tokens if token in HEDGE_FORMS)
    if _MAYBE.search(text):
        hits += 1
    return hits


def _distress_hits(text: str) -> int:
    tokens = [token.casefold() for token in tokenize(text)]
    return sum(1 for token in tokens if token in DISTRESS_FORMS)


def person_signal_days(
    session: Session, corpus_id: str, snapshot_id: str, eligible: set[str]
) -> dict[str, dict[str, dict[int, float]]]:
    facts = {
        row.message_id: row
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    buckets: dict[str, dict[int, dict[str, float]]] = defaultdict(
        lambda: defaultdict(
            lambda: {
                "messages": 0.0,
                "late_night": 0.0,
                "replies": 0.0,
                "hedge": 0.0,
                "distress": 0.0,
                "own_words": 0.0,
            }
        )
    )
    for row in scan_lab_rows(session, corpus_id, snapshot_id):
        if row.sender_id is None or row.sender_id not in eligible or row.forwarded:
            continue
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        day = buckets[row.sender_id][fact.activity_day]
        day["messages"] += 1.0
        day["own_words"] += float(fact.own_words)
        hour = fact.hour_local
        if hour is not None and hour in LATE_NIGHT_HOURS:
            day["late_night"] += 1.0
        if row.reply_to_external_id:
            day["replies"] += 1.0
        day["hedge"] += float(_hedge_hits(row.own))
        day["distress"] += float(_distress_hits(row.own))
    series: dict[str, dict[str, dict[int, float]]] = {}
    for person_id, days in buckets.items():
        person_series: dict[str, dict[int, float]] = {key: {} for key in SIGNAL_KEYS}
        for day, payload in days.items():
            messages = payload["messages"]
            if messages <= 0:
                continue
            person_series["activity"][day] = messages
            person_series["late_night"][day] = payload["late_night"] / messages
            person_series["withdraw"][day] = 1.0 - (payload["replies"] / messages)
            words = payload["own_words"]
            person_series["hedge"][day] = (payload["hedge"] / words) if words > 0 else 0.0
            person_series["named_distress_share"][day] = payload["distress"] / messages
        series[person_id] = person_series
    return series


def _window_indicators(values: list[float]) -> dict[str, float | None]:
    return {
        "variance": rolling_variance(values),
        "acf1": lag1_acf(values),
        "skewness": sample_skewness(values),
    }


def _quantile_bounds(samples: list[float]) -> tuple[float | None, float | None]:
    if not samples:
        return None, None
    array = np.asarray(samples, dtype=float)
    return (
        float(np.quantile(array, 0.05, method="linear")),
        float(np.quantile(array, 0.95, method="linear")),
    )


def _block_resample(values: np.ndarray, rng: np.random.Generator, block: int = 4) -> np.ndarray:
    """Moving-block day bootstrap that keeps short lag structure."""
    n = int(values.size)
    width = max(2, min(block, n))
    drawn: list[float] = []
    last_start = max(1, n - width + 1)
    while len(drawn) < n:
        start = int(rng.integers(0, last_start))
        drawn.extend(float(item) for item in values[start : start + width])
    return np.asarray(drawn[:n], dtype=float)


def day_bootstrap_rise_ci(
    baseline_vals: list[float],
    window_vals: list[float],
    *,
    seed: bytes,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, float | None]:
    """Day-bootstrap 90% CIs for variance and lag-1 ACF rises."""
    empty = {
        "var_low": None,
        "var_high": None,
        "acf_low": None,
        "acf_high": None,
    }
    if len(baseline_vals) < 3 or len(window_vals) < 3:
        return empty
    rng = rng_from_seed(seed)
    base = np.asarray(baseline_vals, dtype=float)
    window = np.asarray(window_vals, dtype=float)
    var_rises: list[float] = []
    acf_rises: list[float] = []
    for _ in range(draws):
        drawn_base = _block_resample(base, rng)
        drawn_window = _block_resample(window, rng)
        var_base = rolling_variance(drawn_base)
        var_window = rolling_variance(drawn_window)
        acf_base = lag1_acf(drawn_base)
        acf_window = lag1_acf(drawn_window)
        if var_base is not None and var_window is not None:
            var_rises.append(var_window - var_base)
        if acf_base is not None and acf_window is not None:
            acf_rises.append(acf_window - acf_base)
    var_low, var_high = _quantile_bounds(var_rises)
    acf_low, acf_high = _quantile_bounds(acf_rises)
    return {
        "var_low": finite_or_none(var_low),
        "var_high": finite_or_none(var_high),
        "acf_low": finite_or_none(acf_low),
        "acf_high": finite_or_none(acf_high),
    }


def chat_wide_signal_days(
    series: dict[str, dict[str, dict[int, float]]], signal_key: str
) -> dict[int, float]:
    """Chat-wide day values are medians of people who posted. Missing stays missing."""
    by_day: dict[int, list[float]] = defaultdict(list)
    for person in series.values():
        for day, value in person.get(signal_key, {}).items():
            by_day[int(day)].append(float(value))
    chat: dict[int, float] = {}
    for day, values in by_day.items():
        centre = median(values)
        if centre is not None:
            chat[day] = float(centre)
    return chat


def _rolling_baseline_mads(baseline_vals: list[float]) -> tuple[float, float]:
    var_samples: list[float] = []
    acf_samples: list[float] = []
    last = max(1, len(baseline_vals) - WINDOW_DAYS + 1)
    for index in range(0, last):
        chunk = baseline_vals[index : index + WINDOW_DAYS]
        if len(chunk) != WINDOW_DAYS:
            continue
        var_w = rolling_variance(chunk)
        acf_w = lag1_acf(chunk)
        if var_w is not None:
            var_samples.append(var_w)
        if acf_w is not None:
            acf_samples.append(acf_w)
    return mad(var_samples), mad(acf_samples)


def _mad_rises(
    baseline_vals: list[float], window_vals: list[float]
) -> tuple[float | None, float | None, float | None, float | None, float | None, float | None]:
    base_ind = _window_indicators(baseline_vals)
    win_ind = _window_indicators(window_vals)
    var_base = base_ind["variance"]
    var_window = win_ind["variance"]
    acf_base = base_ind["acf1"]
    acf_window = win_ind["acf1"]
    var_mad, acf_mad = _rolling_baseline_mads(baseline_vals)
    var_rise = None
    acf_rise = None
    if var_base is not None and var_window is not None:
        var_rise = (var_window - var_base) / max(var_mad, EPS)
    if acf_base is not None and acf_window is not None:
        acf_rise = (acf_window - acf_base) / max(acf_mad, EPS)
    return var_base, var_window, acf_base, acf_window, var_rise, acf_rise


def chat_wide_joint_rise(chat_days: dict[int, float]) -> bool:
    days, values = active_day_values(chat_days)
    if len(days) < BASELINE_FLOOR + WINDOW_DAYS:
        return False
    baseline_vals = values[:-WINDOW_DAYS]
    window_vals = values[-WINDOW_DAYS:]
    _vb, _vw, _ab, _aw, var_rise, acf_rise = _mad_rises(baseline_vals, window_vals)
    return (
        var_rise is not None
        and acf_rise is not None
        and var_rise >= EFFECT_GATE
        and acf_rise >= EFFECT_GATE
    )


def compute_csd_windows(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    require_submodule(session, corpus_id, "csd_patterns")
    require_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(LabCsdWindow).where(
            LabCsdWindow.corpus_id == corpus_id,
            LabCsdWindow.snapshot_id == snapshot_id,
            LabCsdWindow.run_id == run_id,
        )
    )
    eligible = _eligible_ids(session, corpus_id, snapshot_id)
    series = person_signal_days(session, corpus_id, snapshot_id, eligible)
    written = 0
    for participant_id in sorted(eligible):
        person = series.get(participant_id, {key: {} for key in SIGNAL_KEYS})
        for signal_key in SIGNAL_KEYS:
            days, values = active_day_values(person.get(signal_key, {}))
            competing = sanitize_lab_payload(_competing_payload())
            if len(days) < BASELINE_FLOOR + WINDOW_DAYS:
                if days:
                    session.add(
                        LabCsdWindow(
                            id=profile_new_id(),
                            corpus_id=corpus_id,
                            run_id=run_id,
                            snapshot_id=snapshot_id,
                            participant_id=participant_id,
                            signal_key=signal_key,
                            window_start_day=days[0],
                            window_end_day=days[-1],
                            var_base=None,
                            var_window=None,
                            acf_base=None,
                            acf_window=None,
                            boot_low=None,
                            boot_high=None,
                            state="little_data",
                            competing=competing,
                            evidence=sanitize_lab_payload(
                                {
                                    "active_days": len(days),
                                    "imputed_missing_days": False,
                                    "calendar_span": (days[-1] - days[0] + 1) if days else 0,
                                }
                            ),
                        )
                    )
                    written += 1
                continue
            baseline_vals = values[:-WINDOW_DAYS]
            window_vals = values[-WINDOW_DAYS:]
            window_days = days[-WINDOW_DAYS:]
            base_ind = _window_indicators(baseline_vals)
            win_ind = _window_indicators(window_vals)
            var_base, var_window, acf_base, acf_window, var_rise, acf_rise = _mad_rises(
                baseline_vals, window_vals
            )
            rolling_var: list[float] = []
            rolling_acf: list[float] = []
            for start in range(0, len(values) - WINDOW_DAYS + 1):
                chunk = values[start : start + WINDOW_DAYS]
                var_w = rolling_variance(chunk)
                acf_w = lag1_acf(chunk)
                if var_w is not None:
                    rolling_var.append(var_w)
                if acf_w is not None:
                    rolling_acf.append(acf_w)
            seed = seed_bytes(run_id, participant_id, signal_key, "csd")
            tau_var = kendall_tau(rolling_var)
            tau_acf = kendall_tau(rolling_acf)
            p_var = permutation_kendall_p(rolling_var, seed=seed)
            p_acf = permutation_kendall_p(
                rolling_acf, seed=seed_bytes(run_id, participant_id, signal_key, "acf")
            )
            boot = day_bootstrap_rise_ci(
                baseline_vals,
                window_vals,
                seed=seed_bytes(run_id, participant_id, signal_key, "boot"),
            )
            chat_rise = chat_wide_joint_rise(
                chat_wide_signal_days(series, signal_key)
            )
            var_ci_excludes_zero = boot["var_low"] is not None and boot["var_low"] > 0
            acf_ci_excludes_zero = boot["acf_low"] is not None and boot["acf_low"] > 0
            personal_joint = (
                var_rise is not None
                and acf_rise is not None
                and var_rise >= EFFECT_GATE
                and acf_rise >= EFFECT_GATE
                and var_ci_excludes_zero
                and acf_ci_excludes_zero
            )
            flagged = personal_joint and not chat_rise
            boot_low = boot["var_low"]
            boot_high = boot["var_high"]
            state = "shown" if flagged else "unstable"
            evidence = sanitize_lab_payload(
                {
                    "active_days": len(days),
                    "imputed_missing_days": False,
                    "calendar_span": days[-1] - days[0] + 1,
                    "skew_base": finite_or_none(base_ind["skewness"]),
                    "skew_window": finite_or_none(win_ind["skewness"]),
                    "kendall_tau_var": finite_or_none(tau_var),
                    "kendall_tau_acf": finite_or_none(tau_acf),
                    "perm_p_var": finite_or_none(p_var),
                    "perm_p_acf": finite_or_none(p_acf),
                    "var_rise_mad": finite_or_none(var_rise),
                    "acf_rise_mad": finite_or_none(acf_rise),
                    "var_boot_low": boot["var_low"],
                    "var_boot_high": boot["var_high"],
                    "acf_boot_low": boot["acf_low"],
                    "acf_boot_high": boot["acf_high"],
                    "bootstrap_draws": BOOTSTRAP_DRAWS,
                    "chat_wide_joint_rise": chat_rise,
                    "window_days": WINDOW_DAYS,
                    "pattern": "csd_pattern" if flagged else "no_joint_rise",
                }
            )
            session.add(
                LabCsdWindow(
                    id=profile_new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=participant_id,
                    signal_key=signal_key,
                    window_start_day=window_days[0],
                    window_end_day=window_days[-1],
                    var_base=finite_or_none(var_base),
                    var_window=finite_or_none(var_window),
                    acf_base=finite_or_none(acf_base),
                    acf_window=finite_or_none(acf_window),
                    boot_low=boot_low,
                    boot_high=boot_high,
                    state=state,
                    competing=competing,
                    evidence=evidence,
                )
            )
            written += 1
    session.flush()
    return written


def read_csd_windows(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str, participant_id: str
) -> list[dict[str, Any]]:
    require_submodule(session, corpus_id, "csd_patterns")
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    if participant_id in suppressed:
        return []
    rows = session.execute(
        select(LabCsdWindow)
        .where(
            LabCsdWindow.corpus_id == corpus_id,
            LabCsdWindow.snapshot_id == snapshot_id,
            LabCsdWindow.run_id == run_id,
            LabCsdWindow.participant_id == participant_id,
        )
        .order_by(LabCsdWindow.signal_key.asc(), LabCsdWindow.window_start_day.asc())
    ).scalars()
    payload = []
    for row in rows:
        item = {
            "id": row.id,
            "participant_id": row.participant_id,
            "signal_key": row.signal_key,
            "window_start_day": row.window_start_day,
            "window_end_day": row.window_end_day,
            "var_base": row.var_base,
            "var_window": row.var_window,
            "acf_base": row.acf_base,
            "acf_window": row.acf_window,
            "boot_low": row.boot_low,
            "boot_high": row.boot_high,
            "state": row.state,
            "competing": row.competing or _competing_payload(),
            "evidence": row.evidence or {},
        }
        payload.append(sanitize_lab_payload(item))
    return payload
