"""P-12 if-then signatures and P-14 dyadic interaction habits."""

from __future__ import annotations

import hashlib
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import PersonFinding, PersonMessageFact, new_id
from ._common import canonical_map, join_facts, profile_off_ids
from .gate import (
    KIND_LINK,
    KIND_QUESTION,
    KIND_REPLY,
    KIND_THANKS,
    benjamini_hochberg,
)
from .message_facts import own_words_of
from .scan import ArchiveScan, ScanRow, as_utc
from .topics import corpus_name_tokens, noun_tokens

KIND_IF_THEN = "if_then"
KIND_PAIR = "pair"
P12_DAYS_IN = 30
P12_DAYS_OUT = 60
P12_OTHER_IN = 10
P12_OTHER_OUT = 30
P12_OTHER_PEOPLE = 5
P14_DAY_FLOOR = 30
PERM_FIRST = 600
PERM_FULL = 20000
FDR = 0.10
EXPLAIN_WORDS = 30
NEWCOMER_LAG = timedelta(days=90)
LOGIT_CLAMP = 1e-4
MAX_TOPIC_SITS = 5
MAX_PAIR_SITS = 5


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    return canonical_map(session, corpus_id)


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    return profile_off_ids(session, corpus_id)


def _join_facts(
    session: Session, scan: ArchiveScan
) -> list[tuple[PersonMessageFact, ScanRow]]:
    return join_facts(session, scan.corpus_id, scan.snapshot_id, scan)


def _logit(p: float) -> float:
    clipped = min(max(p, LOGIT_CLAMP), 1.0 - LOGIT_CLAMP)
    return math.log(clipped / (1.0 - clipped))


def _expit(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _variance(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mu = sum(values) / len(values)
    return sum((item - mu) ** 2 for item in values) / (len(values) - 1)


def _stderr(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    return math.sqrt(_variance(values) / len(values))


def _seed(run_id: str, person_id: str, key: str) -> bytes:
    return hashlib.sha256(f"{run_id}\n{person_id}\n{key}".encode()).digest()


def _half_case(rate: float, days: int) -> float:
    n = max(days, 1)
    return (rate * n + 0.5) / (n + 1.0)


def _draw_rng(seed: bytes, draw: int) -> random.Random:
    material = hashlib.sha256(seed + draw.to_bytes(4, "big")).digest()
    return random.Random(int.from_bytes(material[:8], "big"))


def _day_stat(
    in_map: dict[int, float],
    out_map: dict[int, float],
    *,
    expected: float,
    expected_se: float,
    noise: float = 0.0,
) -> float:
    centered_in = {day: value - expected for day, value in in_map.items()}
    p1 = _mean(list(centered_in.values()))
    p0 = _mean(list(out_map.values()))
    if p1 is None or p0 is None:
        return 0.0
    v1 = _variance(list(centered_in.values()))
    v0 = _variance(list(out_map.values()))
    denom = math.sqrt(
        v1 / max(len(centered_in), 1)
        + v0 / max(len(out_map), 1)
        + expected_se * expected_se
    )
    if denom <= 0.0:
        return 0.0
    return (p1 - p0 - noise) / denom


def day_permutation_p(
    in_rates: dict[int, float],
    out_rates: dict[int, float],
    *,
    expected: float,
    expected_se: float,
    seed: bytes,
    n_perm: int,
) -> tuple[float, float]:
    """Permute day labels, recenter e on in-days, add N(0, s_e) null noise.

    Draw streams stay on ``_draw_rng(seed, draw)``. The 600→20,000 loop is
    evaluated in NumPy while keeping exact ``(1+S)/(1+n)`` continuity correction.

    ``native_accel.if_then_perm_exceed`` scores a weighted-mean |diff| test.
    This production null is a day-label t-statistic with mixed-day swaps and
    ``N(0, s_e)`` noise, so the native kernel is not used: substituting it
    would change null calibration.
    """
    days = sorted(set(in_rates) | set(out_rates))
    if not days:
        return 0.0, 1.0

    observed = _day_stat(
        in_rates, out_rates, expected=expected, expected_se=expected_se
    )
    if n_perm <= 0:
        return observed, 1.0

    pure_in = [day for day in days if day in in_rates and day not in out_rates]
    pure_out = [day for day in days if day in out_rates and day not in in_rates]
    mixed = [day for day in days if day in in_rates and day in out_rates]
    pure_days = sorted(pure_in + pure_out)
    pure_values = [
        in_rates[day] if day in in_rates else out_rates[day] for day in pure_days
    ]
    n_pure_in = len(pure_in)
    n_pure_out = len(pure_out)
    n_mixed = len(mixed)
    n_in = n_pure_in + n_mixed
    n_out = n_pure_out + n_mixed
    mixed_in = np.asarray([in_rates[day] for day in mixed], dtype=float)
    mixed_out = np.asarray([out_rates[day] for day in mixed], dtype=float)
    pure_arr = np.asarray(pure_values, dtype=float)
    n_pure = len(pure_days)
    assign_in = np.zeros((n_perm, n_pure), dtype=bool)
    swap = np.zeros((n_perm, n_mixed), dtype=bool)
    noise = np.empty(n_perm, dtype=float)
    for draw in range(n_perm):
        rng = _draw_rng(seed, draw)
        labels = [True] * n_pure_in + [False] * n_pure_out
        rng.shuffle(labels)
        if n_pure:
            assign_in[draw] = labels
        for index in range(n_mixed):
            swap[draw, index] = rng.random() < 0.5
        noise[draw] = rng.gauss(0.0, expected_se) if expected_se > 0.0 else 0.0

    if n_in == 0 or n_out == 0:
        stats = np.zeros(n_perm, dtype=float)
    else:
        if n_pure_in:
            in_pure = np.take_along_axis(
                np.broadcast_to(pure_arr, (n_perm, n_pure)),
                np.argsort(~assign_in, axis=1, kind="stable")[:, :n_pure_in],
                axis=1,
            )
        else:
            in_pure = np.empty((n_perm, 0), dtype=float)
        if n_pure_out:
            out_pure = np.take_along_axis(
                np.broadcast_to(pure_arr, (n_perm, n_pure)),
                np.argsort(assign_in, axis=1, kind="stable")[:, :n_pure_out],
                axis=1,
            )
        else:
            out_pure = np.empty((n_perm, 0), dtype=float)
        if n_mixed:
            in_mixed_draws = np.where(swap, mixed_out, mixed_in)
            out_mixed_draws = np.where(swap, mixed_in, mixed_out)
        else:
            in_mixed_draws = np.empty((n_perm, 0), dtype=float)
            out_mixed_draws = np.empty((n_perm, 0), dtype=float)
        in_view = np.concatenate([in_pure, in_mixed_draws], axis=1)
        out_view = np.concatenate([out_pure, out_mixed_draws], axis=1)
        centered = in_view - expected
        p1 = centered.mean(axis=1)
        p0 = out_view.mean(axis=1)
        if n_in < 2:
            v1 = np.zeros(n_perm, dtype=float)
        else:
            v1 = np.sum((centered - p1[:, None]) ** 2, axis=1) / (n_in - 1)
        if n_out < 2:
            v0 = np.zeros(n_perm, dtype=float)
        else:
            v0 = np.sum((out_view - p0[:, None]) ** 2, axis=1) / (n_out - 1)
        denom = np.sqrt(
            v1 / max(n_in, 1) + v0 / max(n_out, 1) + expected_se * expected_se
        )
        stats = np.zeros(n_perm, dtype=float)
        np.divide(p1 - p0 - noise, denom, out=stats, where=denom > 0.0)
    extreme = int(np.sum(np.abs(stats) >= abs(observed) - 1e-15))
    p_value = (1.0 + extreme) / (1.0 + n_perm)
    return observed, p_value


def _split_half_agree(
    in_rates: dict[int, float],
    out_rates: dict[int, float],
    expected: float,
) -> bool:
    days = sorted(set(in_rates) | set(out_rates))
    if len(days) < 4:
        return False
    cut = len(days) // 2
    first = set(days[:cut])
    second = set(days[cut:])

    def _delta(keep: set[int], with_e: bool) -> float | None:
        p1 = _mean([in_rates[day] for day in in_rates if day in keep])
        p0 = _mean([out_rates[day] for day in out_rates if day in keep])
        if p1 is None or p0 is None:
            return None
        return (p1 - p0 - expected) if with_e else (p1 - p0)

    signs = []
    for half in (first, second):
        for with_e in (False, True):
            delta = _delta(half, with_e)
            if delta is None or delta == 0.0:
                return False
            signs.append(1 if delta > 0 else -1)
    return len(set(signs)) == 1


def _acts(fact: PersonMessageFact, row: ScanRow) -> dict[str, bool]:
    own = own_words_of(row)
    words = len(own.split())
    return {
        "asks": bool(fact.kinds & KIND_QUESTION),
        "explains": bool(fact.kinds & KIND_REPLY) and words >= EXPLAIN_WORDS,
        "thanks": bool(fact.kinds & KIND_THANKS),
        "link": bool(fact.kinds & KIND_LINK),
    }


def _newcomer_ids(
    mapped_rows: list[tuple[PersonMessageFact, ScanRow, str]],
) -> set[str]:
    if not mapped_rows:
        return set()
    start = min(as_utc(row.sent_at) for _fact, row, _person in mapped_rows)
    first_seen: dict[str, Any] = {}
    counts: dict[str, int] = defaultdict(int)
    newcomers: set[str] = set()
    for _fact, row, person in mapped_rows:
        counts[person] += 1
        if person not in first_seen:
            first_seen[person] = as_utc(row.sent_at)
            if as_utc(row.sent_at) - start > NEWCOMER_LAG:
                newcomers.add(person)
        if person in newcomers and counts[person] > 5:
            newcomers.discard(person)
    return newcomers


@dataclass
class IfThenTables:
    person_day_act: dict[str, dict[int, dict[str, list[int]]]]
    person_day_sit: dict[str, dict[int, dict[str, list[int]]]]
    evidence: dict[tuple[str, str, str], list[dict[str, str]]]


def build_if_then_tables(session: Session, scan: ArchiveScan) -> IfThenTables:
    canonical = _canonical_map(session, scan.corpus_id)
    off_ids = _profile_off_ids(session, scan.corpus_id)
    excluded = excluded_participants(session, scan.corpus_id)
    joined = _join_facts(session, scan)
    skip_names = corpus_name_tokens(session, scan.corpus_id)
    noun_cache: dict[str, frozenset[str]] = {}
    lemma_cache: dict[str, str | None] = {}
    name_cache: dict[str, bool] = {}
    by_ext = {(row.conversation_id, row.external_id): row for _fact, row in joined}

    talk_people: dict[str, set[str]] = defaultdict(set)
    person_day_act: dict[str, dict[int, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )
    person_day_sit: dict[str, dict[int, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )
    evidence: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    topic_talks: dict[str, int] = defaultdict(int)

    mapped_rows: list[tuple[PersonMessageFact, ScanRow, str]] = []
    for fact, row in joined:
        if row.sender_id is None:
            continue
        person = canonical.get(row.sender_id, row.sender_id)
        talk_people[fact.talk_id].add(person)
        if person in off_ids or person in excluded:
            continue
        mapped_rows.append((fact, row, person))
        for noun in noun_tokens(
            own_words_of(row),
            skip=skip_names,
            cache=noun_cache,
            lemma_cache=lemma_cache,
            name_cache=name_cache,
        ):
            topic_talks[noun] += 1

    top_topics = [
        token
        for token, _count in sorted(topic_talks.items(), key=lambda item: (-item[1], item[0]))
    ][:MAX_TOPIC_SITS]
    newcomers = _newcomer_ids(
        [
            (fact, row, canonical.get(row.sender_id, row.sender_id))
            for fact, row in joined
            if row.sender_id is not None
        ]
    )
    talk_has_newcomer = {
        talk_id: bool(people & newcomers) for talk_id, people in talk_people.items()
    }
    pair_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    pending: list[tuple[PersonMessageFact, ScanRow, str, dict[str, bool]]] = []
    for fact, row, person in mapped_rows:
        reply_target = None
        partner = None
        if row.reply_to_external_id:
            target = by_ext.get((row.conversation_id, row.reply_to_external_id))
            if target is not None and target.sender_id is not None:
                reply_target = target
                partner = canonical.get(target.sender_id, target.sender_id)
        talk_size = len(talk_people[fact.talk_id])
        nouns = noun_tokens(
            own_words_of(row),
            skip=skip_names,
            cache=noun_cache,
            lemma_cache=lemma_cache,
            name_cache=name_cache,
        )
        situations = {
            "reply_to_question": bool(reply_target is not None and reply_target.is_question),
            "newcomer": bool(talk_has_newcomer.get(fact.talk_id)),
            "small_talk": talk_size <= 2,
            "large_talk": talk_size >= 5,
        }
        for topic in top_topics:
            situations[f"topic:{topic}"] = topic in nouns
        if partner and partner != person and partner not in off_ids and partner not in excluded:
            situations[f"pair:{partner}"] = True
            pair_counts[person][partner] += 1
        pending.append((fact, row, person, situations))

    top_partners = {
        person: [
            partner
            for partner, _count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )[:MAX_PAIR_SITS]
        ]
        for person, counts in pair_counts.items()
    }

    for fact, row, person, situations in pending:
        allowed_pairs = set(top_partners.get(person, []))
        filtered = {
            key: flag
            for key, flag in situations.items()
            if not key.startswith("pair:") or key.split(":", 1)[1] in allowed_pairs
        }
        acts = _acts(fact, row)
        day = fact.day
        for act, hit in acts.items():
            bucket = person_day_act[person][day][act]
            bucket[1] += 1
            if hit:
                bucket[0] += 1
            for sit, inside in filtered.items():
                sit_bucket = person_day_sit[person][day][f"{act}|{sit}"]
                if inside:
                    sit_bucket[1] += 1
                    if hit:
                        sit_bucket[0] += 1
                    if hit and len(evidence[(person, act, sit)]) < 6:
                        evidence[(person, act, sit)].append(
                            {"message_id": row.message_id, "revision_id": row.revision_id}
                        )
    return IfThenTables(
        person_day_act=person_day_act,
        person_day_sit=person_day_sit,
        evidence=evidence,
    )


def compute_if_then_findings(
    session: Session,
    scan: ArchiveScan,
    *,
    run_id: str,
    min_days_in: int = P12_DAYS_IN,
    min_days_out: int = P12_DAYS_OUT,
    n_perm: int = PERM_FIRST,
    tables: IfThenTables | None = None,
    pair_only: bool = False,
) -> list[dict[str, Any]]:
    built = tables if tables is not None else build_if_then_tables(session, scan)
    person_day_act = built.person_day_act
    person_day_sit = built.person_day_sit
    evidence = built.evidence
    people = sorted(person_day_act)
    person_days = {person: sorted(person_day_act[person]) for person in people}
    person_acts = {
        person: sorted({act for day in person_days[person] for act in person_day_act[person][day]})
        for person in people
    }
    person_sits = {
        person: sorted(
            {
                key.split("|", 1)[1]
                for day in person_days[person]
                for key in person_day_sit[person][day]
            }
        )
        for person in people
    }
    target_rates: dict[tuple[str, str, str], tuple[dict[int, float], dict[int, float]]] = {}
    other_delta: dict[tuple[str, str, str], float] = {}
    needed_pairs = {
        (person, act, sit)
        for person in people
        for act in person_acts[person]
        for sit in (
            [item for item in person_sits[person] if item.startswith("pair:")]
            if pair_only
            else person_sits[person]
        )
    }
    needed_act_sit = {(act, sit) for _person, act, sit in needed_pairs}
    for person, act, sit in needed_pairs:
        in_rates: dict[int, float] = {}
        out_rates: dict[int, float] = {}
        for day in person_days[person]:
            sit_k, sit_n = person_day_sit[person][day].get(f"{act}|{sit}", [0, 0])
            all_k, all_n = person_day_act[person][day].get(act, [0, 0])
            if sit_n > 0:
                in_rates[day] = sit_k / sit_n
            out_n = all_n - sit_n
            out_k = all_k - sit_k
            if out_n > 0:
                out_rates[day] = out_k / out_n
        target_rates[(person, act, sit)] = (in_rates, out_rates)
    for other in people:
        for act, sit in needed_act_sit:
            o_in: list[float] = []
            o_out: list[float] = []
            for day, buckets in person_day_sit[other].items():
                sit_k, sit_n = buckets.get(f"{act}|{sit}", [0, 0])
                all_k, all_n = person_day_act[other][day].get(act, [0, 0])
                if sit_n > 0:
                    o_in.append(sit_k / sit_n)
                out_n = all_n - sit_n
                if out_n > 0:
                    o_out.append((all_k - sit_k) / out_n)
            if len(o_in) >= P12_OTHER_IN and len(o_out) >= P12_OTHER_OUT:
                op1 = _half_case(_mean(o_in) or 0.0, len(o_in))
                op0 = _half_case(_mean(o_out) or 0.0, len(o_out))
                other_delta[(other, act, sit)] = _logit(op1) - _logit(op0)
    tests: list[dict[str, Any]] = []
    for person in people:
        act_names = person_acts[person]
        sit_names = person_sits[person]
        if pair_only:
            sit_names = [sit for sit in sit_names if sit.startswith("pair:")]
        for act in act_names:
            for sit in sit_names:
                in_rates, out_rates = target_rates[(person, act, sit)]
                days_in = len(in_rates)
                days_out = len(out_rates)
                p1 = _mean(list(in_rates.values()))
                p0 = _mean(list(out_rates.values()))
                payload_base = {
                    "act": act,
                    "situation": sit,
                    "p1": p1,
                    "p0": p0,
                    "days_in": days_in,
                    "days_out": days_out,
                }
                if days_in < min_days_in or days_out < min_days_out or p1 is None or p0 is None:
                    tests.append(
                        {
                            "person": person,
                            "act": act,
                            "sit": sit,
                            "p_value": 1.0,
                            "state": "little_data",
                            "payload": payload_base,
                            "keep": False,
                        }
                    )
                    continue
                other_deltas = [
                    other_delta[(other, act, sit)]
                    for other in people
                    if other != person and (other, act, sit) in other_delta
                ]
                if len(other_deltas) < P12_OTHER_PEOPLE:
                    tests.append(
                        {
                            "person": person,
                            "act": act,
                            "sit": sit,
                            "p_value": 1.0,
                            "state": "no_group",
                            "payload": payload_base,
                            "keep": False,
                        }
                    )
                    continue
                other_deltas.sort()
                theta = other_deltas[len(other_deltas) // 2]
                expected = _expit(_logit(p0) + theta) - p0
                spread = _stderr(other_deltas)
                midpoint = p0 + expected
                expected_se = spread * midpoint * (1.0 - midpoint)
                t_stat, p_value = day_permutation_p(
                    in_rates,
                    out_rates,
                    expected=expected,
                    expected_se=expected_se,
                    seed=_seed(run_id, person, f"{act}|{sit}"),
                    n_perm=n_perm,
                )
                if p_value < 0.02 and n_perm < PERM_FULL:
                    t_stat, p_value = day_permutation_p(
                        in_rates,
                        out_rates,
                        expected=expected,
                        expected_se=expected_se,
                        seed=_seed(run_id, person, f"{act}|{sit}|full"),
                        n_perm=min(PERM_FULL, max(n_perm, PERM_FIRST)),
                    )
                half_agree = _split_half_agree(in_rates, out_rates, expected)
                ratio_ok = False
                if p0 > 0 and (p0 + expected) > 0:
                    ratio_ok = (p1 >= 1.5 * p0 and p1 >= 1.5 * (p0 + expected)) or (
                        p1 * 1.5 <= p0 and p1 * 1.5 <= (p0 + expected)
                    )
                partner_less = sit.startswith("pair:") and p1 < p0
                tests.append(
                    {
                        "person": person,
                        "act": act,
                        "sit": sit,
                        "p_value": p_value,
                        "state": "shown",
                        "payload": {
                            **payload_base,
                            "e": expected,
                            "theta": theta,
                            "s_e": expected_se,
                            "effect": (p1 - p0 - expected),
                            "T": t_stat,
                            "p_value": p_value,
                            "half_agree": half_agree,
                        },
                        "keep": bool(half_agree and ratio_ok and not partner_less),
                    }
                )

    eligible = [item for item in tests if item["state"] == "shown"]
    mask = benjamini_hochberg([item["p_value"] for item in eligible], fdr=FDR)
    rejected = {id(item): flag for item, flag in zip(eligible, mask, strict=True)}
    findings: list[dict[str, Any]] = []
    for item in tests:
        shown = item["state"] == "shown" and item["keep"] and rejected.get(id(item), False)
        state = "shown" if shown else item["state"]
        if item["state"] == "shown" and not shown:
            state = "unstable"
        about = item["sit"].split(":", 1)[1] if item["sit"].startswith("pair:") else None
        findings.append(
            {
                "corpus_id": scan.corpus_id,
                "run_id": run_id,
                "snapshot_id": scan.snapshot_id,
                "participant_id": item["person"],
                "about_participant_id": about,
                "kind": KIND_IF_THEN,
                "subject_key": f"{item['act']}|{item['sit']}"[:120],
                "payload": {**item["payload"], "fdr": FDR, "bh_pass": shown},
                "state": state,
                "evidence": evidence[(item["person"], item["act"], item["sit"])][:3],
                "counter": [],
            }
        )
    findings.sort(key=lambda row: (row["participant_id"], row["kind"], row["subject_key"]))
    return findings


def compute_dyad_findings(
    session: Session,
    scan: ArchiveScan,
    *,
    run_id: str,
    day_floor: int = P14_DAY_FLOOR,
    n_perm: int = PERM_FIRST,
    source_findings: list[dict[str, Any]] | None = None,
    tables: IfThenTables | None = None,
) -> list[dict[str, Any]]:
    """P-14 pair rows using the P-12 writes-to-j test and a separate BH 10% FDR."""
    off_ids = _profile_off_ids(session, scan.corpus_id)
    excluded = excluded_participants(session, scan.corpus_id)
    computed = (
        source_findings
        if source_findings is not None
        else compute_if_then_findings(
            session,
            scan,
            run_id=run_id,
            min_days_in=day_floor,
            min_days_out=day_floor,
            n_perm=n_perm,
            tables=tables,
            pair_only=tables is not None,
        )
    )
    pair_rows = [
        row
        for row in computed
        if str(row["payload"].get("situation") or "").startswith("pair:")
    ]
    # Re-apply BH only on pair tests, independently of the if-then family.
    eligible = [row for row in pair_rows if row["payload"].get("p_value") is not None]
    scored = [
        row
        for row in eligible
        if row["state"] in {"shown", "unstable"} and "p_value" in row["payload"]
    ]
    mask = benjamini_hochberg(
        [float(row["payload"].get("p_value") or 1.0) for row in scored],
        fdr=FDR,
    )
    passed = {id(row): flag for row, flag in zip(scored, mask, strict=True)}
    scored_ids = {id(row) for row in scored}
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    preferred = sorted(
        pair_rows,
        key=lambda item: (
            item["participant_id"],
            0 if str(item["payload"].get("act")) == "asks" else 1,
            item["subject_key"],
        ),
    )
    for row in preferred:
        partner = row.get("about_participant_id")
        person = row["participant_id"]
        if partner is None:
            continue
        if person in off_ids or partner in off_ids:
            continue
        if person in excluded or partner in excluded:
            continue
        key = (person, partner)
        if key in seen:
            continue
        seen.add(key)
        days_in = int(row["payload"].get("days_in") or 0)
        state = row["state"]
        if days_in < day_floor:
            state = "little_data"
        elif id(row) in scored_ids:
            half_ok = bool(row["payload"].get("half_agree"))
            state = (
                "shown"
                if passed.get(id(row), False) and half_ok
                else ("unstable" if row["state"] != "little_data" else row["state"])
            )
            p1 = row["payload"].get("p1")
            p0 = row["payload"].get("p0")
            if p1 is not None and p0 is not None and float(p1) < float(p0):
                state = "unstable"
        findings.append(
            {
                "corpus_id": scan.corpus_id,
                "run_id": run_id,
                "snapshot_id": scan.snapshot_id,
                "participant_id": person,
                "about_participant_id": partner,
                "kind": KIND_PAIR,
                "subject_key": str(partner)[:120],
                "payload": {
                    **row["payload"],
                    "partner_id": partner,
                    "days": days_in,
                    "fdr": FDR,
                    "bh_pass": state == "shown",
                    "pair_test": "p12_writes_to_j",
                },
                "state": state,
                "evidence": row.get("evidence") or [],
                "counter": row.get("counter") or [],
            }
        )
    findings.sort(key=lambda item: (item["participant_id"], item["kind"], item["subject_key"]))
    return findings


def persist_if_then_findings(session: Session, findings: list[dict[str, Any]]) -> int:
    written = 0
    for row in findings:
        session.add(
            PersonFinding(
                id=new_id(),
                corpus_id=row["corpus_id"],
                run_id=row["run_id"],
                snapshot_id=row["snapshot_id"],
                participant_id=row["participant_id"],
                about_participant_id=row.get("about_participant_id"),
                kind=row["kind"],
                subject_key=row["subject_key"],
                payload=row.get("payload"),
                state=row["state"],
                evidence=row.get("evidence"),
                counter=row.get("counter"),
            )
        )
        written += 1
    session.flush()
    return written
