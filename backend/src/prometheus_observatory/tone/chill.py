"""FORM-29 baseline-controlled reply opportunities and chill candidates.

Silence and archive end are right-censored. Censoring is never imputed as zero
and is never itself a chill. Person ranking is not provided.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import delete, select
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
    survival = 1.0
    for stamp, value in curve:
        if stamp <= time:
            survival = value
        else:
            break
    return survival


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
                second = (weights[:, None, None] * x_risk[:, :, None] * x_risk[:, None, :]).sum(
                    axis=0
                ) / max(weight_sum, 1e-12)
                # Efron: average the risk set after removing a fraction of tied failures.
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


def breslow_baseline(
    times: np.ndarray, events: np.ndarray, covariates: np.ndarray, beta: np.ndarray
) -> list[tuple[float, float]]:
    order = np.argsort(times, kind="mergesort")
    times = times[order]
    events = events[order]
    covariates = covariates[order]
    eta = covariates @ beta
    weights = np.exp(eta - np.max(eta))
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
        risk_sum = float(weights[index:].sum())
        if deaths and risk_sum > 0:
            hazard += deaths / risk_sum
        curve.append((time, hazard))
        index = end
    return curve


def hazard_at(curve: list[tuple[float, float]], time: float) -> float:
    value = 0.0
    for stamp, hazard in curve:
        if stamp <= time:
            value = hazard
        else:
            break
    return value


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
    for conv_id, conv_rows in by_conv.items():
        by_conv[conv_id] = sorted(conv_rows, key=lambda item: (item.sent_at, item.message_id))
    pending: list[dict[str, Any]] = []
    strata: dict[tuple[int, bool], list[tuple[float, bool]]] = defaultdict(list)
    for talk_rows in talks.values():
        ordered = sorted(talk_rows, key=lambda item: (item.sent_at, item.message_id))
        conv_rows = by_conv[ordered[0].conversation_id] if ordered else []
        for index, row in enumerate(ordered):
            gap, censored = _gap_and_censor(ordered, index, snapshot_end)
            bin_id = hour_bin(row.sent_at)
            weekend = _weekend(row.sent_at)
            audience = _audience(conv_rows, row.sent_at)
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
                    "sender_recent": _sender_recent(conv_rows, row.sender_id, row.sent_at),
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
    for message_id, payload in records.items():
        session.add(
            SnapshotReplyOpportunity(
                snapshot_id=snapshot_id,
                message_id=message_id,
                corpus_id=corpus_id,
                revision_id=payload["revision_id"],
                gap_seconds=payload["gap_seconds"],
                censored=payload["censored"],
                hour_bin=payload["hour_bin"],
                audience=payload["audience"],
                hazard_h=payload["hazard_h"],
                chill_candidate=payload["chill_candidate"],
                state=payload["state"],
            )
        )
    session.flush()
    return len(records)


def reply_opportunities(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> dict[str, dict[str, Any]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    wanted = [item for item in message_ids if isinstance(item, str)]
    stored = {
        row.message_id: row
        for row in session.scalars(
            select(SnapshotReplyOpportunity).where(
                SnapshotReplyOpportunity.snapshot_id == snapshot_id,
                SnapshotReplyOpportunity.corpus_id == corpus_id,
                SnapshotReplyOpportunity.message_id.in_(wanted or [""]),
            )
        )
    }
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
