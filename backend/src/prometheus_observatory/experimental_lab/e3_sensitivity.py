"""E3 topic/partner sensitivity. Tone facts optional; absent → state=unavailable."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import Participant
from ..models_profiles import LabMessageFact, LabSensitivityRow
from ..models_profiles import new_id as profile_new_id
from ..models_tone import SnapshotToneFact
from ..person_rules.days import permute_days
from .facts import lemma_of, scan_lab_rows, tokenize
from .gate import (
    bootstrap_interval,
    finite_or_none,
    median,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

PERMUTATIONS = 1000
FDR = 0.05
MIN_CONDITION_DAYS = 3
E3_COMPETING = (
    "тема разговора сама по себе короче или длиннее",
    "собеседник задаёт другой темп",
    "событие всего чата",
    "усталость или спешка",
    "шутка / ирония",
)

SHIFT_KEYS = ("tone_cliff", "length_shift", "latency_shift")


def tone_facts_present(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    count = session.scalar(
        select(func.count())
        .select_from(SnapshotToneFact)
        .where(
            SnapshotToneFact.corpus_id == corpus_id,
            SnapshotToneFact.snapshot_id == snapshot_id,
        )
    )
    return bool(count)


def _bh_adjust(p_values: list[float]) -> list[float]:
    n = len(p_values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: (p_values[i], i))
    adjusted = [1.0] * n
    running = 1.0
    for rank_from_end, index in enumerate(reversed(order), start=1):
        rank = n - rank_from_end + 1
        raw = p_values[index]
        value = min(1.0, raw * n / rank)
        running = min(running, value)
        adjusted[index] = running
    return adjusted


def _eligible(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    return {pid for pid in people if pid not in suppressed}


def _write_unavailable(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    people: set[str],
) -> int:
    written = 0
    for participant_id in sorted(people):
        session.add(
            LabSensitivityRow(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=participant_id,
                condition_kind="topic",
                condition_key="snapshot_tone_facts",
                shift_key="tone_cliff",
                observed_delta=None,
                p_raw=None,
                p_adj=None,
                days_conditioned=None,
                days_unconditioned=None,
                boot_low=None,
                boot_high=None,
                state="unavailable",
                competing={"explanations": list(E3_COMPETING), "reason": "tone_facts_absent"},
                evidence=[],
            )
        )
        written += 1
    session.flush()
    return written


def _day_permutation_p(
    conditioned: list[float],
    unconditioned: list[float],
    observed: float,
    seed: bytes,
) -> float:
    pool = list(conditioned) + list(unconditioned)
    n_c = len(conditioned)
    if n_c == 0 or not unconditioned:
        return 1.0
    labels = list(range(len(pool)))
    extreme = 0
    for draw in range(PERMUTATIONS):
        shuffled = permute_days(labels, seed + draw.to_bytes(4, "big"))
        left = [pool[index] for index in shuffled[:n_c]]
        right = [pool[index] for index in shuffled[n_c:]]
        left_m = median(left)
        right_m = median(right)
        if left_m is None or right_m is None:
            continue
        delta = left_m - right_m
        if abs(delta) >= abs(observed) - 1e-12:
            extreme += 1
    return (extreme + 1) / (PERMUTATIONS + 1)


def compute_sensitivity_rows(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    session.execute(
        delete(LabSensitivityRow).where(
            LabSensitivityRow.corpus_id == corpus_id,
            LabSensitivityRow.snapshot_id == snapshot_id,
            LabSensitivityRow.run_id == run_id,
        )
    )
    people = _eligible(session, corpus_id, snapshot_id)
    scan = scan_lab_rows(session, corpus_id, snapshot_id)
    present_people = {
        row.sender_id for row in scan if row.sender_id is not None and row.sender_id in people
    }
    if not tone_facts_present(session, corpus_id, snapshot_id):
        return _write_unavailable(session, corpus_id, snapshot_id, run_id, present_people)

    facts = {
        row.message_id: row
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    tone = {
        row.message_id: row
        for row in session.execute(
            select(SnapshotToneFact).where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    by_ext: dict[tuple[str, str], str | None] = {}
    for row in scan:
        by_ext[(row.conversation_id, row.external_id)] = row.sender_id

    # person -> condition_kind -> condition_key -> day -> list of measures
    measures: dict[str, dict[str, dict[str, dict[int, dict[str, list[float]]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list))))
    )
    evidence_map: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    unresolved_latency: dict[str, int] = defaultdict(int)

    for row in scan:
        if row.sender_id is None or row.sender_id not in people or row.forwarded:
            continue
        fact = facts.get(row.message_id)
        tone_row = tone.get(row.message_id)
        if fact is None:
            continue
        day = fact.activity_day
        sharp = 0.0
        if tone_row is not None and (
            tone_row.cue_class == "sharp" or tone_row.after_class == "спор"
        ):
            sharp = 1.0
        length = float(fact.own_words)
        latency: float | None
        if tone_row is None or tone_row.next_gap_seconds is None:
            latency = None
            unresolved_latency[row.sender_id] += 1
        else:
            latency = float(tone_row.next_gap_seconds)
        tokens = tokenize(row.own)
        topic_key = row.conversation_id
        for token in tokens:
            lemma = lemma_of(token.casefold())
            if len(lemma) >= 4:
                topic_key = lemma[:120]
                break
        partner = None
        if row.reply_to_external_id:
            partner = by_ext.get((row.conversation_id, row.reply_to_external_id))
        speech_act = "question" if "?" in row.own else "statement"
        conditions = [("topic", topic_key), ("speech_act", speech_act)]
        if partner:
            conditions.append(("interlocutor", partner))
        for kind, key in conditions:
            bucket = measures[row.sender_id][kind][key][day]
            bucket["tone_cliff"].append(sharp)
            bucket["length_shift"].append(length)
            if latency is not None:
                bucket["latency_shift"].append(latency)
            evidence_map[(row.sender_id, kind, key)].append(
                {"message_id": row.message_id, "revision_id": row.revision_id}
            )

    tests: list[dict[str, Any]] = []
    for participant_id in sorted(measures):
        person_days: dict[int, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for kind_map in measures[participant_id].values():
            for cond_map in kind_map.values():
                for day, payload in cond_map.items():
                    for shift_key, values in payload.items():
                        person_days[day][shift_key].extend(values)
        for kind in sorted(measures[participant_id]):
            for condition_key in sorted(measures[participant_id][kind]):
                cond_days = measures[participant_id][kind][condition_key]
                for shift_key in SHIFT_KEYS:
                    conditioned_vals: list[float] = []
                    unconditioned_vals: list[float] = []
                    conditioned_day_ids: list[int] = []
                    for day, payload in person_days.items():
                        day_vals = payload.get(shift_key, [])
                        if not day_vals:
                            continue
                        day_median = median(day_vals)
                        if day_median is None:
                            continue
                        if day in cond_days and cond_days[day].get(shift_key):
                            conditioned_vals.append(day_median)
                            conditioned_day_ids.append(day)
                        else:
                            unconditioned_vals.append(day_median)
                    if (
                        len(conditioned_day_ids) < MIN_CONDITION_DAYS
                        or len(unconditioned_vals) < MIN_CONDITION_DAYS
                    ):
                        continue
                    cond_med = median(conditioned_vals)
                    uncond_med = median(unconditioned_vals)
                    if cond_med is None or uncond_med is None:
                        continue
                    observed = cond_med - uncond_med
                    seed = seed_bytes(run_id, participant_id, kind, condition_key, shift_key)
                    p_raw = _day_permutation_p(
                        conditioned_vals, unconditioned_vals, observed, seed
                    )
                    _, boot_low, boot_high = bootstrap_interval(
                        [value - uncond_med for value in conditioned_vals],
                        seed=seed + b"|d",
                    )
                    tests.append(
                        {
                            "participant_id": participant_id,
                            "condition_kind": kind,
                            "condition_key": condition_key[:120],
                            "shift_key": shift_key,
                            "observed_delta": observed,
                            "p_raw": p_raw,
                            "days_conditioned": len(conditioned_day_ids),
                            "days_unconditioned": len(unconditioned_vals),
                            "boot_low": boot_low,
                            "boot_high": boot_high,
                            "evidence": evidence_map[(participant_id, kind, condition_key)][:3],
                            "counter": evidence_map[(participant_id, kind, condition_key)][3:5],
                        }
                    )

    adjusted = _bh_adjust([float(item["p_raw"]) for item in tests])
    written = 0
    for item, p_adj in zip(tests, adjusted, strict=True):
        boot_excludes_zero = (
            item["boot_low"] is not None
            and item["boot_high"] is not None
            and (item["boot_low"] > 0 or item["boot_high"] < 0)
        )
        keep = p_adj < FDR and boot_excludes_zero
        state = "shown" if keep else "unstable"
        session.add(
            LabSensitivityRow(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=item["participant_id"],
                condition_kind=item["condition_kind"],
                condition_key=item["condition_key"],
                shift_key=item["shift_key"],
                observed_delta=finite_or_none(item["observed_delta"]),
                p_raw=finite_or_none(item["p_raw"]),
                p_adj=finite_or_none(p_adj),
                days_conditioned=item["days_conditioned"],
                days_unconditioned=item["days_unconditioned"],
                boot_low=finite_or_none(item["boot_low"]),
                boot_high=finite_or_none(item["boot_high"]),
                state=state,
                competing={
                    "explanations": list(E3_COMPETING),
                    "copy": (
                        "Это наблюдаемый сдвиг относительно обычных дней участника, не ярлык."
                    ),
                    "latency_unresolved": unresolved_latency[item["participant_id"]],
                },
                evidence={"fits": item["evidence"], "counterexamples": item["counter"]},
            )
        )
        written += 1
    if written == 0:
        for participant_id in sorted(present_people):
            session.add(
                LabSensitivityRow(
                    id=profile_new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=participant_id,
                    condition_kind="topic",
                    condition_key="tone_present",
                    shift_key="tone_cliff",
                    observed_delta=None,
                    p_raw=None,
                    p_adj=None,
                    days_conditioned=None,
                    days_unconditioned=None,
                    boot_low=None,
                    boot_high=None,
                    state="little_data",
                    competing={
                        "explanations": list(E3_COMPETING),
                        "reason": "too_few_conditioned_days",
                        "latency_unresolved": unresolved_latency[participant_id],
                    },
                    evidence=[],
                )
            )
            written += 1
    session.flush()
    return written


def read_sensitivity_rows(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str, participant_id: str
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(LabSensitivityRow)
        .where(
            LabSensitivityRow.corpus_id == corpus_id,
            LabSensitivityRow.snapshot_id == snapshot_id,
            LabSensitivityRow.run_id == run_id,
            LabSensitivityRow.participant_id == participant_id,
        )
        .order_by(
            LabSensitivityRow.condition_kind.asc(),
            LabSensitivityRow.condition_key.asc(),
            LabSensitivityRow.shift_key.asc(),
        )
    ).scalars()
    payload = []
    for row in rows:
        item = {
            "id": row.id,
            "participant_id": row.participant_id,
            "condition_kind": row.condition_kind,
            "condition_key": row.condition_key,
            "shift_key": row.shift_key,
            "observed_delta": row.observed_delta,
            "p_raw": row.p_raw,
            "p_adj": row.p_adj,
            "days_conditioned": row.days_conditioned,
            "days_unconditioned": row.days_unconditioned,
            "boot_low": row.boot_low,
            "boot_high": row.boot_high,
            "state": row.state,
            "competing": row.competing or {"explanations": list(E3_COMPETING)},
            "evidence": row.evidence or [],
        }
        payload.append(sanitize_lab_payload(item))
    return payload
