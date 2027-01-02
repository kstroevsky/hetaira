"""FORM-29 baseline-controlled reply opportunities and chill candidates.

Silence and archive end are right-censored. Censoring is never imputed as zero
and is never itself a chill. Person ranking is not provided.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage
from chat_rules.questions import is_question

from ..models import CorpusSnapshot
from ..models_tone import SnapshotReplyOpportunity
from ..shared_rules.talks import group_talks
from ..snapshot_facts import _as_utc
from .cues import detect_cues
from .voice import load_rows

HOUR_BINS = 6
COX_FLOOR = 400
CHILL_H = 0.90
AUDIENCE_WINDOW = timedelta(minutes=30)
RECENT_WINDOW = timedelta(hours=24)
NIGHT_HOURS = frozenset(range(0, 6))
COX_ITERS = 25
COX_RIDGE = 1e-4
_BULK_INSERT_BATCH = 1000
_IN_CHUNK = 5000


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def hour_bin(moment: datetime) -> int:
    hour = _as_utc(moment).hour
    return min(hour // 4, HOUR_BINS - 1)


def _weekend(moment: datetime) -> bool:
    return _as_utc(moment).weekday() >= 5


def quiet_hours(hour_counts: list[int]) -> set[int]:
    """Quiet hours from occupied traffic, plus low-traffic night hours.

    Empty hour 0 is not treated as the only quiet hour when later night hours
    actually carry the archive's lowest occupied traffic.
    """
    if len(hour_counts) != 24 or not any(hour_counts):
        return set(range(24))
    occupied = [hour for hour, count in enumerate(hour_counts) if count > 0]
    quiet = {hour for hour, count in enumerate(hour_counts) if count == 0}
    min_occupied = min(hour_counts[hour] for hour in occupied)
    quiet |= {hour for hour in occupied if hour_counts[hour] == min_occupied}
    occupied_counts = sorted(hour_counts[hour] for hour in occupied)
    median = occupied_counts[len(occupied_counts) // 2]
    quiet |= {
        hour
        for hour in NIGHT_HOURS
        if hour_counts[hour] == 0 or hour_counts[hour] <= median
    }
    return quiet


def _talks(rows: list[Any]) -> dict[str, list[Any]]:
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
    grouped: dict[str, list[Any]] = {}
    for talk in group_talks(messages):
        grouped[talk.id] = [by_id[message_id] for message_id in talk.message_ids]
    return grouped


def _audience(conv_rows: list[Any], moment: datetime) -> int:
    start = moment - AUDIENCE_WINDOW
    people = {
        row.sender_id
        for row in conv_rows
        if row.sender_id is not None and start <= row.sent_at < moment
    }
    return len(people)


def _sender_recent(conv_rows: list[Any], sender_id: str | None, moment: datetime) -> int:
    if sender_id is None:
        return 0
    start = moment - RECENT_WINDOW
    return sum(
        1
        for row in conv_rows
        if row.sender_id == sender_id and start <= row.sent_at < moment
    )


def _window_audience(conv_rows: list[Any]) -> list[int]:
    """Distinct resolved senders in ``[t-30m, t)`` for each conversation row."""
    n = len(conv_rows)
    result = [0] * n
    counts: dict[str, int] = {}
    distinct = 0
    left = 0
    add_ptr = 0
    for index, row in enumerate(conv_rows):
        moment = row.sent_at
        start = moment - AUDIENCE_WINDOW
        while add_ptr < n and conv_rows[add_ptr].sent_at < moment:
            sender_id = conv_rows[add_ptr].sender_id
            if sender_id is not None:
                previous = counts.get(sender_id, 0)
                counts[sender_id] = previous + 1
                if previous == 0:
                    distinct += 1
            add_ptr += 1
        while left < add_ptr and conv_rows[left].sent_at < start:
            sender_id = conv_rows[left].sender_id
            if sender_id is not None:
                remaining = counts[sender_id] - 1
                if remaining:
                    counts[sender_id] = remaining
                else:
                    del counts[sender_id]
                    distinct -= 1
            left += 1
        result[index] = distinct
    return result


def _window_sender_recent(conv_rows: list[Any]) -> list[int]:
    """Count of the same resolved sender in ``[t-24h, t)`` for each row."""
    n = len(conv_rows)
    result = [0] * n
    counts: dict[str, int] = {}
    left = 0
    add_ptr = 0
    for index, row in enumerate(conv_rows):
        moment = row.sent_at
        start = moment - RECENT_WINDOW
        while add_ptr < n and conv_rows[add_ptr].sent_at < moment:
            sender_id = conv_rows[add_ptr].sender_id
            if sender_id is not None:
                counts[sender_id] = counts.get(sender_id, 0) + 1
            add_ptr += 1
        while left < add_ptr and conv_rows[left].sent_at < start:
            sender_id = conv_rows[left].sender_id
            if sender_id is not None:
                remaining = counts[sender_id] - 1
                if remaining:
                    counts[sender_id] = remaining
                else:
                    del counts[sender_id]
            left += 1
        sender_id = row.sender_id
        result[index] = 0 if sender_id is None else counts.get(sender_id, 0)
    return result


def kaplan_meier(observations: list[tuple[float, bool]]) -> list[tuple[float, float]]:
    """Return ``(time, survival)`` steps. ``event=True`` means a reply was observed."""
    if not observations:
        return [(0.0, 1.0)]
    ordered = sorted(observations, key=lambda item: (item[0], not item[1]))
    survival = 1.0
    at_risk = len(ordered)
    curve: list[tuple[float, float]] = [(0.0, 1.0)]
    index = 0
    while index < len(ordered):
        time = ordered[index][0]
        deaths = 0
        censored = 0
        while index < len(ordered) and ordered[index][0] == time:
            if ordered[index][1]:
                deaths += 1
            else:
                censored += 1
            index += 1
        if at_risk > 0 and deaths:
            survival *= 1.0 - (deaths / at_risk)
        curve.append((time, survival))
        at_risk -= deaths + censored
    return curve


def nelson_aalen(observations: list[tuple[float, bool]]) -> list[tuple[float, float]]:
    if not observations:
        return [(0.0, 0.0)]
    ordered = sorted(observations, key=lambda item: (item[0], not item[1]))
    hazard = 0.0
    at_risk = len(ordered)
    curve: list[tuple[float, float]] = [(0.0, 0.0)]
    index = 0
    while index < len(ordered):
        time = ordered[index][0]
        deaths = 0
        censored = 0
        while index < len(ordered) and ordered[index][0] == time:
            if ordered[index][1]:
                deaths += 1
            else:
                censored += 1
            index += 1
        if at_risk > 0 and deaths:
            hazard += deaths / at_risk
        curve.append((time, hazard))
        at_risk -= deaths + censored
    return curve


def survival_at(curve: list[tuple[float, float]], time: float) -> float:
    if not curve:
        return 1.0
    index = bisect_right(curve, time, key=lambda item: item[0]) - 1
    if index < 0:
        return 1.0
    return curve[index][1]


def _covariates(item: dict[str, Any]) -> np.ndarray:
    cues = item["cues"]
    cue_class = getattr(cues, "cue_class", "none")
    return np.array(
        [
            float(item["hour_bin"]),
            1.0 if item["weekend"] else 0.0,
            float(item["audience"]),
            float(np.log1p(item["sender_recent"])),
            float(item["talk_len"]),
            1.0 if cue_class == "act" else 0.0,
            1.0 if cue_class == "sharp" else 0.0,
            1.0 if cue_class == "play" else 0.0,
            1.0 if item["question"] else 0.0,
        ],
        dtype=float,
    )


def _time_blocks(times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = len(times)
    if n == 0:
        empty = np.array([], dtype=int)
        return empty, empty
    starts = np.flatnonzero(np.concatenate(([True], times[1:] != times[:-1])))
    ends = np.concatenate((starts[1:], np.array([n])))
    return starts, ends


def _suffix_risk_moments(
    eta: np.ndarray,
    covariates: np.ndarray,
    block_starts: np.ndarray,
    block_ends: np.ndarray,
) -> list[tuple[float, float, np.ndarray, np.ndarray]]:
    """Running-max suffix moments with ``m = max(eta[index:])`` at each block."""
    p = covariates.shape[1]
    moments: list[tuple[float, float, np.ndarray, np.ndarray] | None] = [
        None
    ] * len(block_starts)
    running_max = float("-inf")
    s0 = 0.0
    s1 = np.zeros(p, dtype=float)
    s2 = np.zeros((p, p), dtype=float)
    for block in range(len(block_starts) - 1, -1, -1):
        start = int(block_starts[block])
        end = int(block_ends[block])
        eta_block = eta[start:end]
        x_block = covariates[start:end]
        block_max = float(np.max(eta_block))
        next_max = block_max if math.isinf(running_max) else max(running_max, block_max)
        if not math.isinf(running_max) and next_max > running_max:
            scale = math.exp(running_max - next_max)
            s0 *= scale
            s1 *= scale
            s2 *= scale
        weights = np.exp(eta_block - next_max)
        s0 += float(weights.sum())
        s1 = s1 + weights @ x_block
        s2 = s2 + (x_block * weights[:, None]).T @ x_block
        running_max = next_max
        moments[block] = (running_max, s0, s1.copy(), s2.copy())
    return [item for item in moments if item is not None]


def fit_cox(
    times: np.ndarray, events: np.ndarray, covariates: np.ndarray
) -> np.ndarray | None:
    """Efron-tie Cox partial likelihood. Returns beta or None on failure."""
    n, p = covariates.shape
    if n < COX_FLOOR or int(events.sum()) < 2:
        return None
    beta = np.zeros(p, dtype=float)
    order = np.argsort(times, kind="mergesort")
    times = times[order]
    events = events[order]
    covariates = covariates[order]
    block_starts, block_ends = _time_blocks(times)
    for _ in range(COX_ITERS):
        eta = covariates @ beta
        moments = _suffix_risk_moments(eta, covariates, block_starts, block_ends)
        gradient = np.zeros(p, dtype=float)
        hessian = np.zeros((p, p), dtype=float)
        for block, (start, end) in enumerate(zip(block_starts, block_ends, strict=True)):
            fail = [pos for pos in range(int(start), int(end)) if events[pos]]
            deaths = len(fail)
            if not deaths:
                continue
            scale, weight_sum, risk_sum_x, second_sum = moments[block]
            mean = risk_sum_x / max(weight_sum, 1e-12)
            second = second_sum / max(weight_sum, 1e-12)
            x_fail = covariates[fail]
            fail_w = np.exp(eta[fail] - scale)
            fail_sum = float(fail_w.sum())
            fail_sum_x = (fail_w[:, None] * x_fail).sum(axis=0)
            for step in range(deaths):
                frac = step / deaths
                adj_sum = max(weight_sum - frac * fail_sum, 1e-12)
                adj_mean = (risk_sum_x - frac * fail_sum_x) / adj_sum
                gradient += x_fail.mean(axis=0) - adj_mean
                hessian -= second - np.outer(mean, mean)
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


def breslow_baseline(
    times: np.ndarray, events: np.ndarray, covariates: np.ndarray, beta: np.ndarray
) -> list[tuple[float, float]]:
    order = np.argsort(times, kind="mergesort")
    times = times[order]
    events = events[order]
    covariates = covariates[order]
    eta = covariates @ beta
    n = len(times)
    curve: list[tuple[float, float]] = [(0.0, 0.0)]
    if n == 0:
        return curve
    block_starts, block_ends = _time_blocks(times)
    moments = _suffix_risk_moments(eta, covariates, block_starts, block_ends)
    global_max = float(np.max(eta))
    hazard = 0.0
    for block, start in enumerate(block_starts):
        end = int(block_ends[block])
        time = float(times[int(start)])
        deaths = 0
        for pos in range(int(start), end):
            if events[pos]:
                deaths += 1
        scale, weight_sum, _risk_sum_x, _second_sum = moments[block]
        # Keep the base global-max Breslow scale, restored from the suffix max.
        risk_sum = weight_sum * math.exp(scale - global_max)
        if deaths and risk_sum > 0:
            hazard += deaths / risk_sum
        curve.append((time, hazard))
    return curve


def hazard_at(curve: list[tuple[float, float]], time: float) -> float:
    if not curve:
        return 0.0
    index = bisect_right(curve, time, key=lambda item: item[0]) - 1
    if index < 0:
        return 0.0
    return curve[index][1]


def _gap_and_censor(
    talk_rows: list[Any], index: int, snapshot_end: datetime
) -> tuple[int | None, bool]:
    current = talk_rows[index]
    for later in talk_rows[index + 1 :]:
        if later.sender_id is not None and later.sender_id != current.sender_id:
            gap = int((_as_utc(later.sent_at) - _as_utc(current.sent_at)).total_seconds())
            return max(gap, 0), False
    end = talk_rows[-1].sent_at if talk_rows else snapshot_end
    if snapshot_end > end:
        end = snapshot_end
    gap = int((_as_utc(end) - _as_utc(current.sent_at)).total_seconds())
    return max(gap, 0), True


def _talk_gaps(
    talk_rows: list[Any], snapshot_end: datetime
) -> list[tuple[int | None, bool]]:
    n = len(talk_rows)
    next_reply = [n] * n
    next_resolved = n
    for index in range(n - 1, -1, -1):
        sender_id = talk_rows[index].sender_id
        if next_resolved == n:
            next_reply[index] = n
        else:
            other = talk_rows[next_resolved].sender_id
            if sender_id is None or other != sender_id:
                next_reply[index] = next_resolved
            else:
                next_reply[index] = next_reply[next_resolved]
        if sender_id is not None:
            next_resolved = index
    end = talk_rows[-1].sent_at if talk_rows else snapshot_end
    if snapshot_end > end:
        end = snapshot_end
    gaps: list[tuple[int | None, bool]] = []
    for index, current in enumerate(talk_rows):
        reply_at = next_reply[index]
        if reply_at < n:
            later = talk_rows[reply_at]
            gap = int((_as_utc(later.sent_at) - _as_utc(current.sent_at)).total_seconds())
            gaps.append((max(gap, 0), False))
        else:
            gap = int((_as_utc(end) - _as_utc(current.sent_at)).total_seconds())
            gaps.append((max(gap, 0), True))
    return gaps


def _build_records(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[str, Any]]:
    rows = load_rows(session, corpus_id, snapshot_id)
    if not rows:
        return {}
    snapshot_end = max(row.sent_at for row in rows)
    hour_counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            hour_counts[row.sent_at.hour] += 1
    quiet = quiet_hours(hour_counts)
    talks = _talks(rows)
    by_conv: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_conv[row.conversation_id].append(row)
    audience_by_id: dict[str, int] = {}
    recent_by_id: dict[str, int] = {}
    for conv_id, conv_rows in by_conv.items():
        ordered_conv = sorted(conv_rows, key=lambda item: (item.sent_at, item.message_id))
        by_conv[conv_id] = ordered_conv
        audiences = _window_audience(ordered_conv)
        recents = _window_sender_recent(ordered_conv)
        for row, audience, recent in zip(ordered_conv, audiences, recents, strict=True):
            audience_by_id[row.message_id] = audience
            recent_by_id[row.message_id] = recent
    pending: list[dict[str, Any]] = []
    strata: dict[tuple[int, bool], list[tuple[float, bool]]] = defaultdict(list)
    for talk_rows in talks.values():
        ordered = sorted(talk_rows, key=lambda item: (item.sent_at, item.message_id))
        gaps = _talk_gaps(ordered, snapshot_end)
        for index, row in enumerate(ordered):
            gap, censored = gaps[index]
            bin_id = hour_bin(row.sent_at)
            weekend = _weekend(row.sent_at)
            audience = audience_by_id[row.message_id]
            pending.append(
                {
                    "row": row,
                    "gap_seconds": gap,
                    "censored": censored,
                    "hour_bin": bin_id,
                    "weekend": weekend,
                    "audience": audience,
                    "hour": row.sent_at.hour,
                    "cues": detect_cues(row.own),
                    "sender_recent": recent_by_id[row.message_id],
                    "talk_len": index + 1,
                    "question": is_question(row.own, forwarded=row.forwarded),
                }
            )
            if row.sender_id is not None and gap is not None:
                strata[(bin_id, weekend)].append((float(gap), not censored))
    curves = {key: kaplan_meier(values) for key, values in strata.items()}
    resolved = [
        item
        for item in pending
        if item["row"].sender_id is not None and item["gap_seconds"] is not None
    ]
    cox_beta = None
    cox_curve: list[tuple[float, float]] | None = None
    if len(resolved) >= COX_FLOOR:
        times = np.array([float(item["gap_seconds"]) for item in resolved], dtype=float)
        events = np.array([0.0 if item["censored"] else 1.0 for item in resolved], dtype=float)
        covariates = np.vstack([_covariates(item) for item in resolved])
        cox_beta = fit_cox(times, events, covariates)
        if cox_beta is not None:
            cox_curve = breslow_baseline(times, events, covariates, cox_beta)
    records: dict[str, dict[str, Any]] = {}
    for item in pending:
        row = item["row"]
        gap = item["gap_seconds"]
        hazard = None
        if gap is not None:
            if cox_beta is not None and cox_curve is not None:
                baseline = hazard_at(cox_curve, float(gap))
                survival = float(np.exp(-baseline * np.exp(_covariates(item) @ cox_beta)))
                hazard = 1.0 - survival
            else:
                curve = curves.get((item["hour_bin"], item["weekend"]), [(0.0, 1.0)])
                hazard = 1.0 - survival_at(curve, float(gap))
        chill = bool(
            (not item["censored"])
            and hazard is not None
            and hazard >= CHILL_H
            and item["hour"] not in quiet
            and item["audience"] >= 2
        )
        records[row.message_id] = {
            "gap_seconds": gap,
            "censored": item["censored"],
            "hour_bin": item["hour_bin"],
            "audience": item["audience"],
            "hazard_h": hazard,
            "chill_candidate": chill,
            "state": "ok",
            "revision_id": row.revision_id,
            "sender_id": row.sender_id,
        }
    return records


def snapshot_reply_opportunities(session: Session, corpus_id: str, snapshot_id: str) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    records = _build_records(session, corpus_id, snapshot_id)
    session.execute(
        delete(SnapshotReplyOpportunity).where(
            SnapshotReplyOpportunity.snapshot_id == snapshot_id,
            SnapshotReplyOpportunity.corpus_id == corpus_id,
        )
    )
    insert_rows = [
        {
            "snapshot_id": snapshot_id,
            "message_id": message_id,
            "corpus_id": corpus_id,
            "revision_id": payload["revision_id"],
            "gap_seconds": payload["gap_seconds"],
            "censored": payload["censored"],
            "hour_bin": payload["hour_bin"],
            "audience": payload["audience"],
            "hazard_h": payload["hazard_h"],
            "chill_candidate": payload["chill_candidate"],
            "state": payload["state"],
        }
        for message_id, payload in records.items()
    ]
    table = SnapshotReplyOpportunity.__table__
    for start in range(0, len(insert_rows), _BULK_INSERT_BATCH):
        session.execute(insert(table).values(insert_rows[start : start + _BULK_INSERT_BATCH]))
    session.flush()
    return len(records)


def reply_opportunities(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> dict[str, dict[str, Any]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    wanted = [item for item in message_ids if isinstance(item, str)]
    stored: dict[str, SnapshotReplyOpportunity] = {}
    lookup_ids = wanted or [""]
    for start in range(0, len(lookup_ids), _IN_CHUNK):
        chunk = lookup_ids[start : start + _IN_CHUNK]
        for row in session.scalars(
            select(SnapshotReplyOpportunity).where(
                SnapshotReplyOpportunity.snapshot_id == snapshot_id,
                SnapshotReplyOpportunity.corpus_id == corpus_id,
                SnapshotReplyOpportunity.message_id.in_(chunk),
            )
        ):
            stored[row.message_id] = row
    if len(stored) < len(set(wanted)):
        records = _build_records(session, corpus_id, snapshot_id)
    else:
        records = {
            message_id: {
                "gap_seconds": row.gap_seconds,
                "censored": bool(row.censored),
                "hour_bin": row.hour_bin,
                "audience": row.audience,
                "hazard_h": row.hazard_h,
                "chill_candidate": bool(row.chill_candidate),
                "state": row.state,
            }
            for message_id, row in stored.items()
        }
    result: dict[str, dict[str, Any]] = {}
    for message_id in wanted:
        payload = records.get(message_id)
        if payload is None:
            continue
        result[message_id] = {
            "gap_seconds": payload["gap_seconds"],
            "censored": payload["censored"],
            "hour_bin": payload["hour_bin"],
            "audience": payload["audience"],
            "hazard_h": payload["hazard_h"],
            "chill_candidate": payload["chill_candidate"],
            "state": payload["state"],
        }
    return result


def talk_chills(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    """Non-contract alias. Profiles must not call this."""
    records = _build_records(session, corpus_id, snapshot_id)
    items = [
        {"message_id": message_id, **{key: payload[key] for key in (
            "gap_seconds",
            "censored",
            "hour_bin",
            "audience",
            "hazard_h",
            "chill_candidate",
            "state",
        )}}
        for message_id, payload in records.items()
        if payload["chill_candidate"]
    ]
    items.sort(key=lambda item: item["message_id"])
    return items


def person_chill_rates(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[str, int]]:
    """Person chill rates. Unresolved senders stay out. No ranking."""
    records = _build_records(session, corpus_id, snapshot_id)
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"opportunities": 0, "chills": 0})
    for payload in records.values():
        sender = payload.get("sender_id")
        if sender is None:
            continue
        counts[sender]["opportunities"] += 1
        if payload["chill_candidate"]:
            counts[sender]["chills"] += 1
    return {person: dict(values) for person, values in sorted(counts.items())}
