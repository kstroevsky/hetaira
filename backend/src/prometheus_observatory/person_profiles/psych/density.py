"""Fleeson Whole Trait Theory density parameters. No trait labels, no clock hours."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychDensityParam, new_id, now_utc
from ...person_rules.days import reliability
from ..gate import (
    BOOTSTRAP_90,
    EvidenceRef,
    chat_level_icc,
    day_bootstrap_interval,
    seed_bytes,
    select_counterexamples,
)
from .observables import DENSITY_FAMILIES, OFF_FAMILIES, SnapshotCoding

TAU2_MIN = 1e-4
SHAPE_MIN_DAYS = 40
LOCATION_FLOOR = 20


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    return float(np.median(np.asarray(values, dtype=float)))


def _iqr(values: list[float]) -> float | None:
    if not values:
        return None
    arr = np.asarray(values, dtype=float)
    return float(np.quantile(arr, 0.75, method="linear") - np.quantile(arr, 0.25, method="linear"))


def _skew(values: list[float]) -> float | None:
    if len(values) < SHAPE_MIN_DAYS:
        return None
    arr = np.asarray(values, dtype=float)
    sigma = float(np.std(arr, ddof=1)) if arr.size > 1 else 0.0
    if sigma <= 0.0:
        return 0.0
    centered = arr - float(np.mean(arr))
    return float(np.mean(centered**3) / (sigma**3))


def _day_rates(rows: list[dict[str, Any]]) -> list[tuple[int, float, int, int]]:
    rates: list[tuple[int, float, int, int]] = []
    for row in rows:
        n = int(row["n"])
        if n < 1:
            continue
        rates.append((int(row["day"]), float(row["k"]) / float(n), int(row["k"]), n))
    rates.sort(key=lambda item: item[0])
    return rates


def compute_density_rows(
    coding: SnapshotCoding,
    day_rows: list[dict[str, Any]],
    *,
    run_id: str,
    extra_families: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    families = tuple(sorted(set(DENSITY_FAMILIES) | set(extra_families)))
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in day_rows:
        grouped[(row["participant_id"], row["family_id"])].append(row)

    mu_raw_by_family: dict[str, list[float]] = defaultdict(list)
    prepared: dict[tuple[str, str], dict[str, Any]] = {}
    for person_id in sorted(coding.by_person):
        for family_id in families:
            rates = _day_rates(grouped.get((person_id, family_id), []))
            values = [item[1] for item in rates]
            mu_raw = _median(values)
            prepared[(person_id, family_id)] = {
                "rates": rates,
                "values": values,
                "mu_raw": mu_raw,
            }
            if mu_raw is not None:
                mu_raw_by_family[family_id].append(mu_raw)

    tau2: dict[str, float] = {}
    mu0: dict[str, float] = {}
    for family_id, samples in mu_raw_by_family.items():
        arr = np.asarray(samples, dtype=float)
        tau2[family_id] = max(float(np.var(arr, ddof=1)) if arr.size > 1 else 0.0, TAU2_MIN)
        mu0[family_id] = float(np.median(arr))

    person_day_values: dict[str, dict[str, list[float]]] = defaultdict(dict)
    for (person_id, family_id), blob in prepared.items():
        person_day_values[family_id][person_id] = blob["values"]

    evidence_index = _evidence_index(coding)
    out: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        for family_id in families:
            blob = prepared[(person_id, family_id)]
            values = blob["values"]
            rates = blob["rates"]
            days = len(values)
            cases = int(sum(item[3] for item in rates))
            mu_raw = blob["mu_raw"]
            mu_mean = float(np.mean(values)) if values else None
            sigma = float(np.std(values, ddof=1)) if len(values) > 1 else (0.0 if values else None)
            pairs = [(item[2], item[3]) for item in rates]
            seed = seed_bytes(run_id, person_id, f"density:{family_id}")
            _point, low, high = day_bootstrap_interval(
                pairs, seed=seed, draws=BOOTSTRAP_90, middle=0.90
            )
            rho1 = chat_level_icc(person_day_values.get(family_id, {}))
            rel = reliability(days, rho1)
            s2 = float(np.var(values, ddof=1)) if len(values) > 1 else 0.0
            weight = None
            mu_eb = None
            if mu_raw is not None and days > 0:
                tau = tau2.get(family_id, TAU2_MIN)
                weight = tau / (tau + (s2 / days))
                mu_eb = weight * mu_raw + (1.0 - weight) * mu0.get(family_id, mu_raw)
            if family_id in OFF_FAMILIES:
                state = "off"
            elif days < LOCATION_FLOOR:
                state = "little_data"
            elif rel < 0.60:
                state = "unstable"
            else:
                state = "shown"
            refs = evidence_index.get((person_id, family_id), [])
            evidence, counter = select_counterexamples(refs)
            payload = {
                "participant_id": person_id,
                "family_id": family_id,
                "tier": 1,
                "mu_raw": mu_raw,
                "mu_eb": mu_eb,
                "mu_mean": mu_mean,
                "sigma": sigma,
                "iqr": _iqr(values),
                "skew": _skew(values),
                "peak_hi": max(values) if values else None,
                "peak_lo": min(values) if values else None,
                "low": low,
                "high": high,
                "days": days,
                "cases": cases,
                "reliability": rel,
                "shrink_weight": weight,
                "state": state,
                "evidence": evidence,
                "counter": counter,
            }
            _assert_no_trait_or_hours(payload)
            out.append(payload)
    return out


def _evidence_index(
    coding: SnapshotCoding,
) -> dict[tuple[str, str], list[EvidenceRef]]:
    index: dict[tuple[str, str], list[EvidenceRef]] = defaultdict(list)
    for turn in coding.turns:
        fitting_families = []
        if turn.is_question:
            fitting_families.append("cur_questions")
        if "thanks" in turn.acts:
            fitting_families.append("comp_thanks")
        if "hedge" in turn.acts:
            fitting_families.append("anx_hedge")
        if "direct" in turn.acts:
            fitting_families.append("assert_direct")
        if "hh_fair" in turn.acts:
            fitting_families.append("hh_fair")
        for family_id in fitting_families:
            index[(turn.participant_id, family_id)].append(
                EvidenceRef(
                    turn.message_id,
                    turn.revision_id,
                    turn.day,
                    turn.sent_at,
                    True,
                    length=turn.word_count,
                )
            )
        index[(turn.participant_id, "energy_rate")].append(
            EvidenceRef(
                turn.message_id,
                turn.revision_id,
                turn.day,
                turn.sent_at,
                True,
                length=turn.word_count,
            )
        )
    return index


FORBIDDEN_KEYS = frozenset(
    {
        "trait",
        "label",
        "hour_histogram",
        "clock_hours",
        "peak_hour",
        "экстраверт",
        "honest",
        "dishonest",
    }
)


def _assert_no_trait_or_hours(payload: dict[str, Any]) -> None:
    blob = str(payload).lower()
    for token in ("экстраверт", "hour_histogram", "clock_hour", "честный"):
        if token in blob:
            raise RuntimeError("density_payload_forbidden_token")
    if any(key in payload for key in FORBIDDEN_KEYS):
        raise RuntimeError("density_payload_forbidden_key")


def replace_density_params(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: list[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychDensityParam).where(
            PsychDensityParam.corpus_id == corpus_id,
            PsychDensityParam.run_id == run_id,
        )
    )
    stamp = now_utc()
    for row in rows:
        session.add(
            PsychDensityParam(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                family_id=row["family_id"],
                tier=1,
                mu_raw=row["mu_raw"],
                mu_eb=row["mu_eb"],
                mu_mean=row["mu_mean"],
                sigma=row["sigma"],
                iqr=row["iqr"],
                skew=row["skew"],
                peak_hi=row["peak_hi"],
                peak_lo=row["peak_lo"],
                low=row["low"],
                high=row["high"],
                days=row["days"],
                cases=row["cases"],
                reliability=row["reliability"],
                shrink_weight=row["shrink_weight"],
                state=row["state"],
                evidence=row["evidence"],
                counter=row["counter"],
            )
        )
    session.flush()
    return len(rows)
