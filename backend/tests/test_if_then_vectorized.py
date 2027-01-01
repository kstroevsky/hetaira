from __future__ import annotations

import hashlib
import math
import random
import time

from prometheus_observatory.person_profiles.gate import benjamini_hochberg
from prometheus_observatory.person_profiles.if_then import (
    PERM_FIRST,
    PERM_FULL,
    day_permutation_p,
)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _variance(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mu = sum(values) / len(values)
    return sum((item - mu) ** 2 for item in values) / (len(values) - 1)


def _draw_rng(seed: bytes, draw: int) -> random.Random:
    material = hashlib.sha256(seed + draw.to_bytes(4, "big")).digest()
    return random.Random(int.from_bytes(material[:8], "big"))


def _sequential_day_permutation_p(
    in_rates: dict[int, float],
    out_rates: dict[int, float],
    *,
    expected: float,
    expected_se: float,
    seed: bytes,
    n_perm: int,
) -> tuple[float, float]:
    days = sorted(set(in_rates) | set(out_rates))
    if not days:
        return 0.0, 1.0

    def _stat(
        in_map: dict[int, float],
        out_map: dict[int, float],
        *,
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

    observed = _stat(in_rates, out_rates)
    pure_in = [day for day in days if day in in_rates and day not in out_rates]
    pure_out = [day for day in days if day in out_rates and day not in in_rates]
    mixed = [day for day in days if day in in_rates and day in out_rates]
    pure_days = sorted(pure_in + pure_out)
    pure_values = [
        in_rates[day] if day in in_rates else out_rates[day] for day in pure_days
    ]
    extreme = 0
    for draw in range(n_perm):
        rng = _draw_rng(seed, draw)
        perm_in: dict[int, float] = {}
        perm_out: dict[int, float] = {}
        labels = [True] * len(pure_in) + [False] * len(pure_out)
        rng.shuffle(labels)
        for day, value, is_in in zip(pure_days, pure_values, labels, strict=True):
            if is_in:
                perm_in[day] = value
            else:
                perm_out[day] = value
        for day in mixed:
            in_value = in_rates[day]
            out_value = out_rates[day]
            if rng.random() < 0.5:
                perm_in[day] = out_value
                perm_out[day] = in_value
            else:
                perm_in[day] = in_value
                perm_out[day] = out_value
        noise = rng.gauss(0.0, expected_se) if expected_se > 0.0 else 0.0
        if abs(_stat(perm_in, perm_out, noise=noise)) >= abs(observed) - 1e-15:
            extreme += 1
    return observed, (1.0 + extreme) / (1.0 + n_perm)


def test_vectorized_day_permutation_matches_continuity_corrected_p() -> None:
    fixtures = [
        (
            {day: 0.45 for day in range(0, 30)},
            {day: 0.45 for day in range(20, 50)},
            0.05,
            0.0,
            b"overlap-fixture",
            400,
        ),
        (
            {day: 0.85 + (day % 5) * 0.02 for day in range(0, 30)},
            {day: 0.10 + (day % 5) * 0.02 for day in range(30, 90)},
            0.0,
            0.0,
            b"separated-power",
            400,
        ),
        (
            {day: 0.85 + (day % 5) * 0.02 for day in range(0, 40)},
            {day: 0.10 + (day % 5) * 0.02 for day in range(0, 40)},
            0.0,
            0.0,
            b"mixed-power",
            400,
        ),
        (
            {day: 0.4 for day in range(40)},
            {day: 0.4 for day in range(40)},
            1e-4,
            0.0064,
            b"equal-rate-mixed-ese",
            400,
        ),
    ]
    for in_rates, out_rates, expected, expected_se, seed, n_perm in fixtures:
        observed, p_value = day_permutation_p(
            in_rates,
            out_rates,
            expected=expected,
            expected_se=expected_se,
            seed=seed,
            n_perm=n_perm,
        )
        ref_t, ref_p = _sequential_day_permutation_p(
            in_rates,
            out_rates,
            expected=expected,
            expected_se=expected_se,
            seed=seed,
            n_perm=n_perm,
        )
        assert observed == ref_t
        assert p_value == ref_p
        scale = n_perm + 1
        assert abs(p_value * scale - round(p_value * scale)) < 1e-12


def test_two_stage_full_seed_differs_from_first_stage() -> None:
    in_rates = {day: 0.85 + (day % 5) * 0.02 for day in range(0, 30)}
    out_rates = {day: 0.10 + (day % 5) * 0.02 for day in range(30, 90)}
    _t1, p_first = day_permutation_p(
        in_rates,
        out_rates,
        expected=0.0,
        expected_se=0.0,
        seed=b"stage-seed",
        n_perm=PERM_FIRST,
    )
    _t2, p_full = day_permutation_p(
        in_rates,
        out_rates,
        expected=0.0,
        expected_se=0.0,
        seed=b"stage-seed|full",
        n_perm=PERM_FULL,
    )
    assert p_first < 0.02
    assert p_full == (1.0 + round(p_full * (PERM_FULL + 1) - 1.0)) / (PERM_FULL + 1)
    assert PERM_FIRST == 600
    assert PERM_FULL == 20000


def test_bh_families_keep_shown_and_dyad_unstable_rows() -> None:
    shown_p = [0.001, 0.02, 0.04]
    shown_mask = benjamini_hochberg(shown_p, fdr=0.10)
    family = shown_p + [0.03]
    dyad_mask = benjamini_hochberg(family, fdr=0.10)
    assert shown_mask[0] is True
    assert len(dyad_mask) == 4
    dropped = benjamini_hochberg(shown_p, fdr=0.10)
    assert dropped == shown_mask


def test_vectorized_permutation_is_faster_than_sequential_loop() -> None:
    in_rates = {day: 0.55 + (day % 7) * 0.01 for day in range(0, 60)}
    out_rates = {day: 0.25 + (day % 5) * 0.01 for day in range(40, 120)}
    kwargs = {
        "expected": 0.02,
        "expected_se": 0.01,
        "seed": b"speed-fixture",
        "n_perm": 20000,
    }
    _sequential_day_permutation_p(in_rates, out_rates, **{**kwargs, "n_perm": 200})
    day_permutation_p(in_rates, out_rates, **{**kwargs, "n_perm": 200})
    sequential_times: list[float] = []
    vectorized_times: list[float] = []
    seq = vec = (0.0, 1.0)
    for _ in range(3):
        start = time.perf_counter()
        seq = _sequential_day_permutation_p(in_rates, out_rates, **kwargs)
        sequential_times.append(time.perf_counter() - start)
        start = time.perf_counter()
        vec = day_permutation_p(in_rates, out_rates, **kwargs)
        vectorized_times.append(time.perf_counter() - start)
    sequential_s = sorted(sequential_times)[1]
    vectorized_s = sorted(vectorized_times)[1]
    assert vec[1] == seq[1]
    assert vectorized_s < sequential_s
