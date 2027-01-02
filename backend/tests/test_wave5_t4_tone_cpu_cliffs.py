"""Golden parity and scaling checks for Wave 5 Track 4 tone CPU cliffs."""

from __future__ import annotations

import math
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.person_rules.harmless import is_harmless
from prometheus_observatory.tone.arcs import (
    MIN_ALTERNATIONS,
    MIN_SHARP_MESSAGES,
    MIN_SHARP_PEOPLE,
    MIN_WINDOW,
    _alternations,
    _is_sharp,
    _sharp_count,
    _step_back,
    _windows_for_talk,
    talk_arcs,
)
from prometheus_observatory.tone.chill import (
    AUDIENCE_WINDOW,
    COX_FLOOR,
    COX_ITERS,
    COX_RIDGE,
    RECENT_WINDOW,
    _audience,
    _gap_and_censor,
    _sender_recent,
    _talk_gaps,
    _window_audience,
    _window_sender_recent,
    breslow_baseline,
    fit_cox,
    hazard_at,
    reply_opportunities,
    snapshot_reply_opportunities,
)
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.signs import (
    FORM04_DELTA,
    MIN_DAYS,
    MIN_TALKS,
    MIN_USES,
    OUTCOME_KEYS,
    SENSITIVE_KINDS,
    SignSnapshotIndex,
    SignUseRecord,
    _build_sign_aggregates,
    choose_kappa,
    expected_share_e,
    form04_otherwise,
    person_expression,
)


def _naive_expected_share_e(
    rows: tuple[SignUseRecord, ...], participant_id: str, sign_key: str
) -> dict[str, float]:
    keys = list(OUTCOME_KEYS)
    others_sign: dict[str, list[SignUseRecord]] = defaultdict(list)
    others_all: dict[str, list[SignUseRecord]] = defaultdict(list)
    person_all: list[SignUseRecord] = []
    seen_person_messages: set[str] = set()
    seen_other_messages: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        sender_id = row.sender_id
        if sender_id is None:
            continue
        if sender_id == participant_id:
            if row.message_id not in seen_person_messages:
                person_all.append(row)
                seen_person_messages.add(row.message_id)
            continue
        if row.message_id not in seen_other_messages[sender_id]:
            others_all[sender_id].append(row)
            seen_other_messages[sender_id].add(row.message_id)
        if row.sign_key == sign_key:
            others_sign[sender_id].append(row)

    def outcome_table(facts: list[SignUseRecord]) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for fact in facts:
            counts[fact.after_class] += 1
        return dict(counts)

    def normalize(counts: dict[str, int]) -> dict[str, float]:
        total = sum(counts.get(key, 0) for key in keys)
        if total <= 0:
            return {key: 0.0 for key in keys}
        return {key: counts.get(key, 0) / total for key in keys}

    def capped_share(groups: dict[str, list[SignUseRecord]], cap: int) -> dict[str, float]:
        pooled: dict[str, float] = defaultdict(float)
        weight_sum = 0.0
        for facts in groups.values():
            if not facts:
                continue
            weight = min(1.0, cap / len(facts))
            share = normalize(outcome_table(facts[:cap] if len(facts) > cap else facts))
            for key in keys:
                pooled[key] += weight * share[key]
            weight_sum += weight
        if weight_sum <= 0:
            return {key: 0.0 for key in keys}
        return {key: pooled[key] / weight_sum for key in keys}

    m_k = capped_share(others_sign, 50)
    o_k = capped_share(others_all, 500)
    b_k = normalize(outcome_table(person_all))
    raw = {}
    for key in keys:
        denom = o_k[key] if o_k[key] > 0 else 1e-9
        raw[key] = (m_k[key] / denom) * b_k[key]
    total = sum(raw.values())
    if total > 0:
        return {key: raw[key] / total for key in keys}
    chat_sign: dict[str, int] = defaultdict(int)
    chat_all: dict[str, int] = defaultdict(int)
    seen_chat: set[str] = set()
    for row in rows:
        sender_id = row.sender_id
        if sender_id is None:
            continue
        if row.message_id not in seen_chat:
            chat_all[row.after_class] += 1
            seen_chat.add(row.message_id)
        if row.sign_key == sign_key:
            chat_sign[row.after_class] += 1
    for candidate in (
        m_k,
        normalize(dict(chat_sign)),
        b_k,
        normalize(dict(chat_all)),
    ):
        if sum(candidate.get(key, 0.0) for key in keys) > 0:
            mass = sum(candidate.get(key, 0.0) for key in keys)
            return {key: candidate.get(key, 0.0) / mass for key in keys}
    return {key: 1.0 / len(keys) for key in keys}


def _old_form04_otherwise(
    counts: dict[str, int],
    expected: dict[str, float],
    kappa: int,
    *,
    seed: str,
    draws: int = 2_000,
    threshold: float = 0.95,
) -> dict[str, Any]:
    import hashlib

    keys = list(expected) or list(OUTCOME_KEYS)
    observed = np.array([float(counts.get(key, 0)) for key in keys], dtype=float)
    prior = np.array([kappa * float(expected.get(key, 0.0)) for key in keys], dtype=float)
    alpha = observed + prior
    if float(alpha.sum()) <= 0:
        return {"passes": False, "outcome": None, "probability": 0.0, "kappa": kappa}
    material = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    samples = rng.dirichlet(alpha, size=draws)
    expected_vec = np.array([float(expected.get(key, 0.0)) for key in keys], dtype=float)
    best_key = None
    best_prob = 0.0
    for index, key in enumerate(keys):
        probability = float(np.mean(samples[:, index] - expected_vec[index] >= FORM04_DELTA))
        if probability > best_prob:
            best_prob = probability
            best_key = key
    return {
        "passes": best_prob >= threshold,
        "outcome": best_key,
        "probability": best_prob,
        "kappa": kappa,
        "threshold": threshold,
    }


def _old_windows_for_talk(talk_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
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
            score = sum(
                _sharp_count(item["cues"]) + int(_is_sharp(item)) for item in window[lo:hi]
            )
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


def _old_fit_cox(
    times: np.ndarray, events: np.ndarray, covariates: np.ndarray
) -> np.ndarray | None:
    n, p = covariates.shape
    if n < COX_FLOOR or int(events.sum()) < 2:
        return None
    beta = np.zeros(p, dtype=float)
    order = np.argsort(times, kind="mergesort")
    times = times[order]
    events = events[order]
    covariates = covariates[order]
    for _ in range(COX_ITERS):
        gradient = np.zeros(p, dtype=float)
        hessian = np.zeros((p, p), dtype=float)
        index = 0
        while index < n:
            time = times[index]
            end = index
            while end < n and times[end] == time:
                end += 1
            risk = slice(index, n)
            fail = [pos for pos in range(index, end) if events[pos]]
            deaths = len(fail)
            if deaths:
                x_risk = covariates[risk]
                eta = x_risk @ beta
                weights = np.exp(eta - eta.max())
                weight_sum = float(weights.sum())
                x_fail = covariates[fail]
                eta_fail = x_fail @ beta
                fail_w = np.exp(eta_fail - eta.max())
                fail_sum = float(fail_w.sum())
                mean = (weights[:, None] * x_risk).sum(axis=0) / max(weight_sum, 1e-12)
                second = (
                    weights[:, None, None] * x_risk[:, :, None] * x_risk[:, None, :]
                ).sum(axis=0) / max(weight_sum, 1e-12)
                for step in range(deaths):
                    frac = step / deaths
                    adj_sum = max(weight_sum - frac * fail_sum, 1e-12)
                    risk_sum_x = (weights[:, None] * x_risk).sum(axis=0)
                    fail_sum_x = (fail_w[:, None] * x_fail).sum(axis=0)
                    adj_mean = (risk_sum_x - frac * fail_sum_x) / adj_sum
                    gradient += x_fail.mean(axis=0) - adj_mean
                    hessian -= second - np.outer(mean, mean)
            index = end
        hessian -= COX_RIDGE * np.eye(p)
        try:
            step = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError:
            return None
        beta = beta - step
        if float(np.max(np.abs(step))) < 1e-6:
            break
    if not np.all(np.isfinite(beta)):
        return None
    return beta


def _stable_breslow_baseline(
    times: np.ndarray, events: np.ndarray, covariates: np.ndarray, beta: np.ndarray
) -> list[tuple[float, float]]:
    """Slice Breslow with per-risk-set max, restored to the base global scale."""
    order = np.argsort(times, kind="mergesort")
    times = times[order]
    events = events[order]
    covariates = covariates[order]
    eta = covariates @ beta
    global_max = float(np.max(eta))
    curve: list[tuple[float, float]] = [(0.0, 0.0)]
    hazard = 0.0
    index = 0
    n = len(times)
    while index < n:
        time = float(times[index])
        end = index
        deaths = 0
        while end < n and times[end] == times[index]:
            if events[end]:
                deaths += 1
            end += 1
        scale = float(np.max(eta[index:]))
        weight_sum = float(np.exp(eta[index:] - scale).sum())
        risk_sum = weight_sum * math.exp(scale - global_max)
        if deaths and risk_sum > 0:
            hazard += deaths / risk_sum
        curve.append((time, hazard))
        index = end
    return curve


def _cox_hazards(
    times: np.ndarray,
    covariates: np.ndarray,
    beta: np.ndarray,
    curve: list[tuple[float, float]],
) -> np.ndarray:
    values = []
    for index in range(len(times)):
        baseline = hazard_at(curve, float(times[index]))
        survival = float(np.exp(-baseline * np.exp(covariates[index] @ beta)))
        values.append(1.0 - survival)
    return np.array(values, dtype=float)


def _chill_like_sample(
    n: int, talk_max: int, *, seed: int, talk_coef: float = 0.22
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    talk = rng.integers(1, talk_max + 1, size=n).astype(float)
    covariates = np.column_stack(
        [
            rng.integers(0, 6, size=n).astype(float),
            rng.integers(0, 2, size=n).astype(float),
            rng.integers(0, 8, size=n).astype(float),
            np.log1p(rng.integers(0, 40, size=n).astype(float)),
            talk,
            rng.integers(0, 2, size=n).astype(float),
            rng.integers(0, 2, size=n).astype(float),
            rng.integers(0, 2, size=n).astype(float),
            rng.integers(0, 2, size=n).astype(float),
        ]
    )
    times = rng.exponential(scale=np.exp(-talk_coef * talk), size=n) * 1000.0 + 1.0
    events = (rng.random(n) > 0.25).astype(float)
    return times, events, covariates


def _assert_cox_breslow_parity(
    times: np.ndarray,
    events: np.ndarray,
    covariates: np.ndarray,
    *,
    beta_tol: float = 1e-10,
    hazard_tol: float = 1e-10,
) -> dict[str, float]:
    fast_beta = fit_cox(times, events, covariates)
    slow_beta = _old_fit_cox(times, events, covariates)
    assert fast_beta is not None and slow_beta is not None
    beta_diff = float(np.max(np.abs(fast_beta - slow_beta)))
    assert beta_diff <= beta_tol
    fast_curve = breslow_baseline(times, events, covariates, fast_beta)
    stable_curve = _stable_breslow_baseline(times, events, covariates, slow_beta)
    breslow_diff = max(
        abs(left[1] - right[1]) for left, right in zip(fast_curve, stable_curve, strict=True)
    )
    scale = max(1.0, max(abs(item[1]) for item in stable_curve))
    assert breslow_diff <= 1e-10 or breslow_diff <= 1e-12 * scale
    fast_h = _cox_hazards(times, covariates, fast_beta, fast_curve)
    slow_h = _cox_hazards(times, covariates, slow_beta, stable_curve)
    h_diff = float(np.max(np.abs(fast_h - slow_h)))
    assert h_diff <= hazard_tol
    flips = int(np.sum((fast_h >= 0.90) != (slow_h >= 0.90)))
    assert flips == 0
    eta = covariates @ slow_beta
    return {
        "beta": beta_diff,
        "breslow": breslow_diff,
        "hazard": h_diff,
        "eta_span": float(eta.max() - eta.min()),
        "flips": float(flips),
    }


def _sign_row(
    *,
    sender_id: str | None,
    message_id: str,
    sign_key: str,
    after_class: str,
    sent_at: datetime,
    talk_id: str = "t0",
    activity_day: int = 1,
    ordinal: int = 0,
    sign_kind: str = "word",
) -> SignUseRecord:
    return SignUseRecord(
        corpus_id="c",
        snapshot_id="s",
        sender_id=sender_id,
        message_id=message_id,
        sign_key=sign_key,
        sign_kind=sign_kind,
        after_class=after_class,
        talk_id=talk_id,
        activity_day=activity_day,
        sent_at=sent_at,
        ordinal=ordinal,
        start_codepoint=0,
        end_codepoint=4,
    )


def _index_for(
    rows: tuple[SignUseRecord, ...],
    people: list[str],
    hidden: frozenset[str] = frozenset(),
) -> SignSnapshotIndex:
    ordered = tuple(
        sorted(rows, key=lambda row: (row.sent_at, row.message_id, row.sign_key, row.ordinal))
    )
    return SignSnapshotIndex(
        corpus_id="c",
        snapshot_id="s",
        rows=ordered,
        participant_ids=frozenset(people),
        hidden_ids=hidden,
        aggregates=_build_sign_aggregates(ordered),
    )


def test_expected_share_matches_naive_caps_unresolved_and_order() -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    outcomes = list(OUTCOME_KEYS)
    rows: list[SignUseRecord] = []
    people = [f"p{index}" for index in range(6)]
    for index in range(80):
        rows.append(
            _sign_row(
                sender_id="p0",
                message_id=f"cap-{index:03d}",
                sign_key="стенд",
                after_class=outcomes[0] if index < 50 else outcomes[1],
                sent_at=start + timedelta(minutes=index),
                talk_id=f"t{index // 5}",
                activity_day=index // 4,
            )
        )
    for index in range(540):
        sender = people[index % 6]
        rows.append(
            _sign_row(
                sender_id=sender,
                message_id=f"m{index:04d}",
                sign_key="стенд" if index % 2 == 0 else "ага",
                after_class=outcomes[index % 6],
                sent_at=start + timedelta(minutes=200 + index),
                talk_id=f"t{index // 7}",
                activity_day=index // 18,
                sign_kind="echo" if index % 2 else "word",
            )
        )
        if index % 11 == 0:
            rows.append(
                _sign_row(
                    sender_id=None,
                    message_id=f"m{index:04d}",
                    sign_key="скрытый",
                    after_class=outcomes[0],
                    sent_at=start + timedelta(minutes=200 + index),
                    ordinal=1,
                )
            )
    rows.append(
        _sign_row(
            sender_id="p1",
            message_id="tie-b",
            sign_key="стенд",
            after_class=outcomes[2],
            sent_at=start,
        )
    )
    rows.append(
        _sign_row(
            sender_id="p1",
            message_id="tie-a",
            sign_key="стенд",
            after_class=outcomes[3],
            sent_at=start,
        )
    )
    index = _index_for(tuple(rows), people, hidden=frozenset({"p5"}))
    dummy = SimpleNamespace()
    for person in people:
        for sign_key in ("стенд", "ага", "скрытый", "нет"):
            fast = expected_share_e(dummy, "c", "s", person, sign_key, index=index)
            naive = _naive_expected_share_e(index.rows, person, sign_key)
            for key in OUTCOME_KEYS:
                assert fast[key] == pytest.approx(naive[key], abs=1e-12)
    visible = expected_share_e(dummy, "c", "s", "p0", "стенд", index=index)
    hidden_index = _index_for(tuple(rows), people, hidden=frozenset({"p5"}))
    still = expected_share_e(dummy, "c", "s", "p0", "стенд", index=hidden_index)
    assert visible == still
    unresolved_only = expected_share_e(dummy, "c", "s", "p0", "скрытый", index=index)
    assert unresolved_only == _naive_expected_share_e(index.rows, "p0", "скрытый")


def test_person_expression_matches_reference_gates() -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    outcomes = list(OUTCOME_KEYS)
    people = ["p0", "p1", "p2"]
    rows: list[SignUseRecord] = []
    for day in range(12):
        for turn in range(3):
            for offset, person in enumerate(people):
                stamp = start + timedelta(days=day, minutes=turn * 5 + offset)
                rows.append(
                    _sign_row(
                        sender_id=person,
                        message_id=f"{person}-{day}-{turn}",
                        sign_key="стенд",
                        after_class=outcomes[(day + turn + offset) % 6],
                        sent_at=stamp,
                        talk_id=f"talk-{day}-{turn}",
                        activity_day=day + 1,
                    )
                )
    index = _index_for(tuple(rows), people)
    dummy = SimpleNamespace()
    result = person_expression(dummy, "c", "s", "p0", index=index)
    grouped = index.aggregates.grouped_by_person["p0"]
    person_rows = index.aggregates.person_rows["p0"]
    expected_items = []
    saw_floor = False
    for (sign_key, sign_kind), sign_rows in grouped.items():
        uses = len(sign_rows)
        talks = {row.talk_id for row in sign_rows}
        days = {row.activity_day for row in sign_rows}
        if uses < MIN_USES or len(talks) < MIN_TALKS or len(days) < MIN_DAYS:
            continue
        saw_floor = True
        if sign_kind in SENSITIVE_KINDS and not is_harmless(sign_key):
            continue
        expected = _naive_expected_share_e(index.rows, "p0", sign_key)
        raw_counts = index.aggregates.person_sign_after[sign_key]
        person_counts = {person: dict(counts) for person, counts in raw_counts.items()}
        expected_by_person = {
            person: _naive_expected_share_e(index.rows, person, sign_key)
            for person in person_counts
        }
        kappa = choose_kappa(person_counts, expected_by_person)
        counts = dict(person_counts.get("p0") or {})
        gate = _old_form04_otherwise(
            counts,
            expected,
            kappa,
            seed=f"c:s:p0:{sign_key}",
        )
        if not gate["passes"]:
            continue
        expected_items.append(
            {
                "sign_key": sign_key,
                "uses": uses,
                "kappa": kappa,
                "chat_share": expected,
                "person_share": uses / max(len(person_rows), 1),
            }
        )
    expected_items.sort(key=lambda item: (-item["uses"], item["sign_key"]))
    if not expected_items:
        assert result["items"] == []
        assert result["reason"] == (
            "no_personal_difference" if saw_floor else "too_few_uses"
        )
    else:
        assert result["reason"] is None
        assert [item["sign_key"] for item in result["items"]] == [
            item["sign_key"] for item in expected_items[:5]
        ]
        for item, gold in zip(result["items"], expected_items, strict=True):
            assert item["kappa"] == gold["kappa"]
            assert item["uses"] == gold["uses"]
            for key in OUTCOME_KEYS:
                assert item["chat_share"][key] == pytest.approx(
                    gold["chat_share"][key], abs=1e-12
                )


def test_form04_otherwise_matches_scalar_scan() -> None:
    counts = {
        "смех": 18,
        "тепло": 1,
        "спор": 0,
        "переспрос": 0,
        "обычный ответ": 1,
        "никто не ответил": 0,
    }
    expected = {key: 1.0 / 6.0 for key in OUTCOME_KEYS}
    seed = "c:s:p0:стенд"
    fast = form04_otherwise(counts, expected, 10, seed=seed)
    slow = _old_form04_otherwise(counts, expected, 10, seed=seed)
    assert fast == slow


def test_chill_windows_and_gaps_match_quadratic_reference() -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    conv = []
    moment = start
    for index in range(400):
        moment = moment + timedelta(seconds=20 + (index % 7) * 15)
        conv.append(
            SimpleNamespace(
                sender_id=None if index % 19 == 0 else f"p{index % 8}",
                sent_at=moment,
                message_id=f"m{index}",
            )
        )
    audiences = _window_audience(conv)
    recents = _window_sender_recent(conv)
    for index, row in enumerate(conv):
        assert audiences[index] == _audience(conv, row.sent_at)
        assert recents[index] == _sender_recent(conv, row.sender_id, row.sent_at)
        start_audience = row.sent_at - AUDIENCE_WINDOW
        start_recent = row.sent_at - RECENT_WINDOW
        assert audiences[index] == len(
            {
                item.sender_id
                for item in conv
                if item.sender_id is not None
                and start_audience <= item.sent_at < row.sent_at
            }
        )
        if row.sender_id is None:
            assert recents[index] == 0
        else:
            assert recents[index] == sum(
                1
                for item in conv
                if item.sender_id == row.sender_id
                and start_recent <= item.sent_at < row.sent_at
            )
    talk = []
    moment = start
    senders = [None, "A", "A", "B", None, "C", "C"]
    for index in range(80):
        moment = moment + timedelta(seconds=11)
        talk.append(
            SimpleNamespace(
                sender_id=senders[index % len(senders)],
                sent_at=moment,
                message_id=f"t{index}",
            )
        )
    snapshot_end = talk[-1].sent_at + timedelta(minutes=4)
    fast = _talk_gaps(talk, snapshot_end)
    slow = [_gap_and_censor(talk, index, snapshot_end) for index in range(len(talk))]
    assert fast == slow


def test_cox_fit_matches_slice_reference() -> None:
    rng = np.random.default_rng(7)
    n = 420
    covariates = rng.normal(size=(n, 4))
    times = rng.integers(1, 40, size=n).astype(float)
    events = (rng.random(n) > 0.25).astype(float)
    fast = fit_cox(times, events, covariates)
    slow = _old_fit_cox(times, events, covariates)
    assert fast is not None and slow is not None
    assert fast == pytest.approx(slow, abs=1e-10)


def test_cox_wide_eta_long_talks_match_slice_reference() -> None:
    reports = []
    for talk_max, n, seed in ((80, 900, 11), (200, 1200, 23)):
        times, events, covariates = _chill_like_sample(n, talk_max, seed=seed)
        report = _assert_cox_breslow_parity(times, events, covariates)
        reports.append((talk_max, report))
        if talk_max == 200:
            assert report["eta_span"] >= 40.0
    print("W5_T4_COX_WIDE_ETA", reports)


def test_cox_collinear_and_tied_events_match_slice_reference() -> None:
    rng = np.random.default_rng(19)
    n = 480
    base = rng.normal(size=n)
    covariates = np.column_stack([base, 2.0 * base, np.ones(n)])
    times = rng.integers(1, 30, size=n).astype(float)
    events = (rng.random(n) > 0.2).astype(float)
    collinear = _assert_cox_breslow_parity(
        times, events, covariates, beta_tol=1e-8, hazard_tol=1e-8
    )

    covariates = rng.normal(size=(n, 9))
    times = np.repeat(np.arange(1, 97, dtype=float), 5)
    events = np.ones(n, dtype=float)
    # 2/3/5-way event ties, plus censored rows sharing those event times.
    events[1::5] = 0.0
    events[3::5] = 0.0
    times = times[:n]
    _assert_cox_breslow_parity(times, events, covariates)

    tie_pattern = np.array([2, 3, 5, 2, 3, 5, 2, 3], dtype=int)
    blocks = []
    cursor = 1.0
    for width in np.resize(tie_pattern, 80):
        blocks.extend([cursor] * int(width))
        cursor += 1.0
    times = np.array(blocks[:n], dtype=float)
    if len(times) < n:
        times = np.concatenate([times, np.full(n - len(times), cursor)])
    events = (rng.random(n) > 0.35).astype(float)
    events[::7] = 0.0
    tied = _assert_cox_breslow_parity(times, events, covariates)
    print("W5_T4_COX_COLLINEAR_TIES", {"collinear": collinear, "tied": tied})


def test_reply_opportunities_round_trip_and_chunk_lookup(db_session: Session) -> None:
    start = datetime(2024, 4, 1, 12, 0, tzinfo=UTC)
    rows = []
    people = ("Аня", "Борис", "Вера")
    for index in range(36):
        rows.append(
            {
                "sender": people[index % 3],
                "text": f"Реплика {index} про стенд.",
                "external_id": str(index + 1),
                "sent_at": start + timedelta(minutes=index),
            }
        )
    archive = build_tone_archive(db_session, rows=rows, people=people, chat_id="chat-w5-chill")
    written = snapshot_reply_opportunities(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    db_session.commit()
    assert written == 36
    ids = [archive.messages[str(index)].id for index in range(1, 37)]
    payload = reply_opportunities(
        db_session, archive.corpus.id, archive.snapshot.id, ids
    )
    assert len(payload) == 36
    last = payload[archive.messages["36"].id]
    assert last["censored"] is True
    assert last["chill_candidate"] is False


def test_arcs_match_quadratic_reference_and_full_talk_merge() -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rng = np.random.default_rng(3)
    senders = ["A", "B", "C", None]
    mismatches = 0
    for trial in range(80):
        n = int(rng.integers(0, 28))
        talk_rows = []
        for index in range(n):
            sharp = bool(rng.random() < 0.4)
            talk_rows.append(
                {
                    "message_id": f"m{trial}-{index}",
                    "sender_id": senders[int(rng.integers(0, 4))],
                    "sent_at": start + timedelta(minutes=index),
                    "conversation_id": "conv",
                    "talk_id": f"talk-{trial}",
                    "activity_day": 1,
                    "cues": (1 << 10) if sharp else 0,
                    "cue_class": "sharp" if sharp else "none",
                    "before_class": "спор",
                    "after_class": "обычный ответ",
                    "next_turn_missing": False,
                    "next_message_id": None,
                }
            )
        if _old_windows_for_talk(talk_rows) != _windows_for_talk(talk_rows):
            mismatches += 1
    assert mismatches == 0
    constructed = []
    for index in range(18):
        constructed.append(
            {
                "message_id": f"c{index}",
                "sender_id": "A" if index % 2 == 0 else "B",
                "sent_at": start + timedelta(minutes=index),
                "conversation_id": "conv",
                "talk_id": "talk-c",
                "activity_day": 1,
                "cues": (1 << 10) if 4 <= index < 12 else 0,
                "cue_class": "sharp" if 4 <= index < 12 else "none",
                "before_class": "спор",
                "after_class": "обычный ответ",
                "next_turn_missing": index == 17,
                "next_message_id": None,
            }
        )
    assert _windows_for_talk(constructed) == _old_windows_for_talk(constructed)
    assert _windows_for_talk(constructed)[0]["start_message_id"] == "c0"
    assert _windows_for_talk(constructed)[0]["end_message_id"] == "c17"


def test_talk_arcs_archive_parity(db_session: Session) -> None:
    start = datetime(2024, 4, 1, 12, 0, tzinfo=UTC)
    texts = [
        ("Аня", "Не согласен с этим сроком."),
        ("Борис", "С чего ты взял, что это готово?"),
        ("Аня", "Ты вообще читал задачу? Это бред."),
        ("Борис", "Не согласен, ты снова мимо."),
        ("Аня", "С чего ты взял?"),
        ("Борис", "Ладно, проехали."),
        ("Аня", "В смысле?"),
        ("Борис", "Я имел в виду другой файл."),
    ]
    rows = [
        {
            "sender": sender,
            "text": text,
            "external_id": str(index),
            "sent_at": start + timedelta(minutes=index),
        }
        for index, (sender, text) in enumerate(texts, start=1)
    ]
    archive = build_tone_archive(db_session, chat_id="chat-w5-arcs", rows=rows)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    result = talk_arcs(db_session, archive.corpus.id, archive.snapshot.id)
    assert result["form"] == "FORM-09"
    assert result["talk_count"] >= 1
    for arc in result["arcs"]:
        assert arc["descriptive_only"] is True
        assert arc["risk_predicted"] is False


def test_tone_cpu_cliffs_finish_quickly() -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    outcomes = list(OUTCOME_KEYS)
    people = [f"p{index}" for index in range(40)]
    rows: list[SignUseRecord] = []
    for index in range(8_000):
        sender = people[index % 40]
        for ordinal in range(3):
            rows.append(
                _sign_row(
                    sender_id=sender,
                    message_id=f"m{index}",
                    sign_key=f"s{(index + ordinal) % 30}",
                    after_class=outcomes[(index + ordinal) % 6],
                    sent_at=start + timedelta(minutes=index),
                    talk_id=f"t{index // 8}",
                    activity_day=index // 30,
                    ordinal=ordinal,
                )
            )
    index = _index_for(tuple(rows), people)
    dummy = SimpleNamespace()
    started = time.perf_counter()
    for person in people[:8]:
        person_expression(dummy, "c", "s", person, index=index)
        expected_share_e(dummy, "c", "s", person, "s0", index=index)
    signs_elapsed = time.perf_counter() - started
    assert signs_elapsed < 2.5

    conv = []
    moment = start
    for index in range(6_000):
        moment = moment + timedelta(seconds=25)
        conv.append(
            SimpleNamespace(
                sender_id=f"p{index % 12}",
                sent_at=moment,
                message_id=f"c{index}",
            )
        )
    started = time.perf_counter()
    _window_audience(conv)
    _window_sender_recent(conv)
    chill_elapsed = time.perf_counter() - started
    assert chill_elapsed < 0.5

    talk_rows = []
    for index in range(2_500):
        sharp = index % 3 == 0
        talk_rows.append(
            {
                "message_id": f"a{index}",
                "sender_id": "A" if index % 2 == 0 else "B",
                "sent_at": start + timedelta(minutes=index),
                "conversation_id": "conv",
                "talk_id": "long",
                "activity_day": 1,
                "cues": (1 << 10) if sharp else 0,
                "cue_class": "sharp" if sharp else "none",
                "before_class": "спор",
                "after_class": "обычный ответ",
                "next_turn_missing": False,
                "next_message_id": None,
            }
        )
    started = time.perf_counter()
    arcs = _windows_for_talk(talk_rows)
    arcs_elapsed = time.perf_counter() - started
    assert arcs
    assert arcs_elapsed < 0.5
    print(
        "W5_T4_TIMING "
        f"signs_s={signs_elapsed:.4f} chill_s={chill_elapsed:.4f} arcs_s={arcs_elapsed:.4f}"
    )
