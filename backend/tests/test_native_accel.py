from __future__ import annotations

import ctypes
import math
import os
import unicodedata
from datetime import UTC, datetime, timedelta
from itertools import permutations

import numpy as np
import pytest

from prometheus_observatory.person_profiles.psych import ipc as ipc_mod
from prometheus_observatory.person_profiles.psych.observables import CodedTurn, SnapshotCoding
from prometheus_observatory.shared_rules import native_accel
from prometheus_observatory.tone.lsm import EPSILON, lsm_from_vectors
from prometheus_observatory.tone.signs import OUTCOME_KEYS, SignUseRecord
from prometheus_observatory.tone.tokens import utf16_offset

GOLDEN = "спасибо 😀 всё"
NATIVE_DISABLED = os.environ.get("HETAIRA_DISABLE_NATIVE", "").strip() == "1"


def _native_ready() -> bool:
    return native_accel.native_available()


def _hawkes_naive(
    times: np.ndarray,
    mu: float,
    alpha: float,
    beta: float,
    horizon: float,
) -> tuple[float, np.ndarray]:
    lambdas = np.empty(times.size, dtype=np.float64)
    loglik = 0.0
    for index, time in enumerate(times.tolist()):
        intensity = mu
        for prev in times[:index].tolist():
            intensity += alpha * math.exp(-beta * (time - prev))
        lambdas[index] = intensity
        loglik += math.log(intensity)
    compensator = mu * horizon
    for time in times.tolist():
        compensator += (alpha / beta) * (1.0 - math.exp(-beta * (horizon - time)))
    return loglik - compensator, lambdas


def _brute_triads(n_nodes: int, edges: set[tuple[int, int]]) -> tuple[int, int]:
    transitive = 0
    cyclic = 0
    for left, right, third in permutations(range(n_nodes), 3):
        if (left, right) in edges and (right, third) in edges and (left, third) in edges:
            transitive += 1
        if (left, right) in edges and (right, third) in edges and (third, left) in edges:
            cyclic += 1
    return transitive, cyclic


def _lsm_observed_and_perms(
    rates: np.ndarray,
    parent_ids: np.ndarray,
    reply_ids: np.ndarray,
    day_offsets: np.ndarray,
    n_shuffles: int,
    seed: int,
) -> tuple[float, np.ndarray]:
    scores = [
        lsm_from_vectors(tuple(rates[int(parent)]), tuple(rates[int(reply)]))
        for parent, reply in zip(parent_ids.tolist(), reply_ids.tolist(), strict=True)
    ]
    observed = float(sum(scores) / len(scores))
    rng = np.random.default_rng(seed)
    perms = np.empty((n_shuffles, parent_ids.size), dtype=np.uint32)
    n_days = int(day_offsets.size) - 1
    for shuffle in range(n_shuffles):
        row = np.empty(parent_ids.size, dtype=np.uint32)
        for day in range(n_days):
            start = int(day_offsets[day])
            end = int(day_offsets[day + 1])
            order = rng.permutation(end - start)
            row[start:end] = start + order.astype(np.uint32)
        perms[shuffle] = row
    return observed, perms


def test_unicode_contract_pins_nfc_in_python() -> None:
    info = native_accel.unicode_contract_info()
    assert info["normalization"] == "NFC_IN_PYTHON_ONLY"
    assert info["unicodedata_unidata_version"] == unicodedata.unidata_version


def test_native_available_matches_disable_flag() -> None:
    if NATIVE_DISABLED:
        assert native_accel.native_available() is False
        return
    built = any(path.is_file() for path in native_accel._candidate_library_paths())
    if built:
        assert native_accel.native_available() is True
    else:
        assert native_accel.native_available() is False


def test_fallback_works_when_native_forced_off() -> None:
    result = native_accel.utf8_offset_luts(GOLDEN, use_native=False)
    assert result["codepoint_count"] == 13
    assert result["utf16_len"] == 14
    loglik, lambdas = native_accel.hawkes_exp_loglik(
        [0.1, 0.4, 0.9], 0.8, 0.2, 1.0, 1.0, use_native=False
    )
    assert math.isfinite(loglik)
    assert lambdas.shape == (3,)


def test_golden_unicode_python_fallback_and_yo_distinction() -> None:
    python_luts = native_accel.utf8_offset_luts(GOLDEN, use_native=False)
    python_spans = native_accel.scan_word_spans(GOLDEN, use_native=False)
    assert python_luts["codepoint_count"] == 13
    assert python_luts["utf16_len"] == 14
    assert len(GOLDEN) == 13
    assert utf16_offset(GOLDEN, 13) == 14
    for index, offset in enumerate(python_luts["utf16_at_cp"]):
        assert offset == utf16_offset(GOLDEN, index)
    assert python_spans == [(0, 7, 0, 7), (10, 13, 11, 14)]
    assert native_accel.utf8_offset_luts("е", use_native=False)["text"] == "е"
    assert native_accel.utf8_offset_luts("ё", use_native=False)["text"] == "ё"
    assert "е" != "ё"

    combining = "е\u0308лка"
    python_combining = native_accel.utf8_offset_luts(combining, use_native=False)
    assert python_combining["text"] == unicodedata.normalize("NFC", combining)
    assert python_combining["text"] == "ёлка"
    assert python_combining["codepoint_count"] == 4

    empty = native_accel.utf8_offset_luts("", use_native=False)
    assert empty["codepoint_count"] == 0
    assert empty["utf16_len"] == 0
    assert empty["utf16_at_cp"] == [0]
    assert native_accel.scan_word_spans("", use_native=False) == []


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_golden_unicode_native_parity() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    python_luts = native_accel.utf8_offset_luts(GOLDEN, use_native=False)
    python_spans = native_accel.scan_word_spans(GOLDEN, use_native=False)
    combining = "е\u0308лка"
    python_combining = native_accel.utf8_offset_luts(combining, use_native=False)
    native_luts = native_accel.utf8_offset_luts(GOLDEN, use_native=True)
    native_spans = native_accel.scan_word_spans(GOLDEN, use_native=True)
    assert native_luts["codepoint_count"] == python_luts["codepoint_count"]
    assert native_luts["utf16_len"] == python_luts["utf16_len"]
    assert native_luts["utf16_at_cp"] == python_luts["utf16_at_cp"]
    assert native_spans == python_spans
    native_combining = native_accel.utf8_offset_luts(combining, use_native=True)
    assert native_combining["text"] == "ёлка"
    assert native_combining["utf16_at_cp"] == python_combining["utf16_at_cp"]


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_invalid_utf8_and_null_pointers_are_rejected() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    lib = native_accel._load_lib()
    assert lib is not None
    cp_count = ctypes.c_uint32(0)
    utf16_len = ctypes.c_uint32(0)
    invalid = (ctypes.c_uint8 * 2)(0xFF, 0xFE)
    code = lib.hetaira_utf8_offset_luts(
        invalid,
        2,
        ctypes.byref(cp_count),
        ctypes.byref(utf16_len),
        ctypes.POINTER(ctypes.c_uint32)(),
        0,
    )
    assert code == 2
    code = lib.hetaira_utf8_offset_luts(
        ctypes.POINTER(ctypes.c_uint8)(),
        4,
        ctypes.byref(cp_count),
        ctypes.byref(utf16_len),
        ctypes.POINTER(ctypes.c_uint32)(),
        0,
    )
    assert code == 1
    code = lib.hetaira_hawkes_exp_loglik(
        ctypes.POINTER(ctypes.c_double)(),
        3,
        1.0,
        0.1,
        1.0,
        1.0,
        ctypes.byref(ctypes.c_double(0.0)),
        ctypes.POINTER(ctypes.c_double)(),
    )
    assert code == 1


def test_hawkes_python_matches_naive_quadratic() -> None:
    rng = np.random.default_rng(11)
    times = np.cumsum(rng.random(64) * 0.05)
    mu, alpha, beta = 0.9, 0.25, 1.3
    horizon = float(times[-1] + 0.2)
    naive_loglik, naive_lambda = _hawkes_naive(times, mu, alpha, beta, horizon)
    py_loglik, py_lambda = native_accel.hawkes_exp_loglik(
        times, mu, alpha, beta, horizon, use_native=False
    )
    assert py_loglik == pytest.approx(naive_loglik, abs=1e-12)
    assert py_lambda == pytest.approx(naive_lambda, abs=1e-12)


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_hawkes_native_matches_python() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    rng = np.random.default_rng(11)
    times = np.cumsum(rng.random(64) * 0.05)
    mu, alpha, beta = 0.9, 0.25, 1.3
    horizon = float(times[-1] + 0.2)
    py_loglik, py_lambda = native_accel.hawkes_exp_loglik(
        times, mu, alpha, beta, horizon, use_native=False
    )
    native_loglik, native_lambda = native_accel.hawkes_exp_loglik(
        times, mu, alpha, beta, horizon, use_native=True
    )
    assert native_loglik == pytest.approx(py_loglik, abs=1e-12)
    assert native_lambda == pytest.approx(py_lambda, abs=1e-12)


def test_directed_triads_python_matches_bruteforce() -> None:
    n_nodes = 7
    edges = {
        (0, 1),
        (1, 2),
        (0, 2),
        (2, 0),
        (2, 3),
        (3, 1),
        (3, 4),
        (4, 5),
        (5, 3),
        (1, 6),
        (6, 2),
    }
    indptr, indices = native_accel.edges_to_csr(n_nodes, sorted(edges))
    brute = _brute_triads(n_nodes, edges)
    python_counts = native_accel.directed_triads_csr(
        indptr, indices, n_nodes, use_native=False
    )
    assert python_counts == brute


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_directed_triads_native_matches_python() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    rng = np.random.default_rng(3)
    n_nodes = 300
    edges = set()
    while len(edges) < 2_000:
        left = int(rng.integers(0, n_nodes))
        right = int(rng.integers(0, n_nodes))
        if left != right:
            edges.add((left, right))
    indptr, indices = native_accel.edges_to_csr(n_nodes, sorted(edges))
    python_counts = native_accel.directed_triads_csr(
        indptr, indices, n_nodes, use_native=False
    )
    native_counts = native_accel.directed_triads_csr(
        indptr, indices, n_nodes, use_native=True
    )
    assert native_counts == python_counts


def test_lsm_shuffle_exceed_python_matches_tone_lsm() -> None:
    rng = np.random.default_rng(20)
    n_messages = 12
    rates = rng.random((n_messages, 7))
    parent_ids = np.array([0, 1, 2, 3, 4, 5], dtype=np.uint32)
    reply_ids = np.array([6, 7, 8, 9, 10, 11], dtype=np.uint32)
    day_offsets = np.array([0, 3, 6], dtype=np.uint32)
    observed, perms = _lsm_observed_and_perms(
        rates, parent_ids, reply_ids, day_offsets, 200, seed=20
    )
    python_exceed = native_accel.lsm_shuffle_exceed(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=False,
    )
    manual = 0
    for row in perms:
        scores = [
            lsm_from_vectors(
                tuple(rates[int(parent_ids[pair])]),
                tuple(rates[int(reply_ids[int(row[pair])])]),
            )
            for pair in range(parent_ids.size)
        ]
        if float(sum(scores) / len(scores)) >= observed:
            manual += 1
    assert python_exceed == manual


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_lsm_shuffle_exceed_native_matches_python() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    rng = np.random.default_rng(20)
    rates = rng.random((12, 7))
    parent_ids = np.array([0, 1, 2, 3, 4, 5], dtype=np.uint32)
    reply_ids = np.array([6, 7, 8, 9, 10, 11], dtype=np.uint32)
    day_offsets = np.array([0, 3, 6], dtype=np.uint32)
    observed, perms = _lsm_observed_and_perms(
        rates, parent_ids, reply_ids, day_offsets, 200, seed=20
    )
    python_exceed = native_accel.lsm_shuffle_exceed(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=False,
    )
    native_exceed = native_accel.lsm_shuffle_exceed(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=True,
    )
    assert native_exceed == python_exceed


def test_if_then_perm_exceed_python_matches_manual() -> None:
    rng = np.random.default_rng(9)
    values = rng.normal(size=24)
    weights = rng.random(24) + 0.1
    n_treat = 9
    perms = np.stack([rng.permutation(24) for _ in range(20_000)]).astype(np.uint32)
    python_exceed, python_diff = native_accel.if_then_perm_exceed(
        values, weights, n_treat, perms, use_native=False
    )
    identity = np.arange(24)
    obs = float(
        np.dot(weights[identity[:n_treat]], values[identity[:n_treat]])
        / weights[identity[:n_treat]].sum()
        - np.dot(weights[identity[n_treat:]], values[identity[n_treat:]])
        / weights[identity[n_treat:]].sum()
    )
    manual = 0
    for row in perms:
        treat = row[:n_treat]
        control = row[n_treat:]
        perm_diff = float(
            np.dot(weights[treat], values[treat]) / weights[treat].sum()
            - np.dot(weights[control], values[control]) / weights[control].sum()
        )
        if abs(perm_diff) >= abs(obs):
            manual += 1
    assert python_diff == pytest.approx(obs, abs=1e-12)
    assert python_exceed == manual


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_if_then_perm_exceed_native_matches_python() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    rng = np.random.default_rng(9)
    values = rng.normal(size=24)
    weights = rng.random(24) + 0.1
    n_treat = 9
    perms = np.stack([rng.permutation(24) for _ in range(20_000)]).astype(np.uint32)
    python_exceed, python_diff = native_accel.if_then_perm_exceed(
        values, weights, n_treat, perms, use_native=False
    )
    native_exceed, native_diff = native_accel.if_then_perm_exceed(
        values, weights, n_treat, perms, use_native=True
    )
    assert native_diff == pytest.approx(python_diff, abs=1e-12)
    assert native_exceed == python_exceed


def test_disable_native_env_forces_python_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HETAIRA_DISABLE_NATIVE", "1")
    assert native_accel.native_available() is False
    result = native_accel.utf8_offset_luts(GOLDEN, use_native=None)
    assert result["codepoint_count"] == 13
    assert native_accel.scan_word_spans(GOLDEN, use_native=False)


def _modes() -> list[bool]:
    modes = [False]
    if not NATIVE_DISABLED and _native_ready():
        modes.append(True)
    return modes


def test_word_char_predicate_named_scalars_and_bmp_sweep() -> None:
    for cp in (0x0345, 0xFB2C, 0x0F43, 0x0483):
        assert native_accel.is_hetaira_word_char(cp) is False
        if not (0xD800 <= cp <= 0xDFFF):
            assert native_accel.scan_word_spans(chr(cp), use_native=False) == []
    assert native_accel.scan_word_spans(GOLDEN, use_native=False) == [
        (0, 7, 0, 7),
        (10, 13, 11, 14),
    ]
    assert native_accel.scan_word_spans("е", use_native=False) == [(0, 1, 0, 1)]
    assert native_accel.scan_word_spans("ё", use_native=False) == [(0, 1, 0, 1)]
    assert native_accel.scan_word_spans("е\u0308лка", use_native=False) == [(0, 4, 0, 4)]

    disagreements = 0
    native_enabled = (not NATIVE_DISABLED) and _native_ready()
    for cp in range(0x10000):
        expected = native_accel.is_hetaira_word_char(cp)
        if 0xD800 <= cp <= 0xDFFF:
            if expected:
                disagreements += 1
            continue
        text = chr(cp)
        python_spans = native_accel.scan_word_spans(text, use_native=False)
        nfc = unicodedata.normalize("NFC", text)
        predicate_word = len(nfc) > 0 and all(
            native_accel.is_hetaira_word_char(ord(char)) for char in nfc
        )
        python_word = bool(python_spans) and python_spans[0] == (
            0,
            len(nfc),
            0,
            sum(2 if ord(char) > 0xFFFF else 1 for char in nfc),
        )
        if python_word != predicate_word:
            disagreements += 1
        if native_enabled:
            native_spans = native_accel.scan_word_spans(text, use_native=True)
            if native_spans != python_spans:
                disagreements += 1
    assert disagreements == 0


def test_csr_mismatched_buffers_are_rejected_on_both_paths() -> None:
    short_indptr = np.array([0, 1], dtype=np.uint32)
    indices = np.array([1], dtype=np.uint32)
    for use_native in _modes():
        with pytest.raises(ValueError):
            native_accel.directed_triads_csr(short_indptr, indices, 2, use_native=use_native)
        with pytest.raises(ValueError):
            native_accel.directed_triads_csr(
                np.array([0, 2], dtype=np.uint32),
                indices,
                1,
                use_native=use_native,
            )


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_csr_ffi_rejects_explicit_length_mismatch() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    lib = native_accel._load_lib()
    assert lib is not None
    indptr = np.array([0, 1], dtype=np.uint32)
    indices = np.array([0], dtype=np.uint32)
    transitive = ctypes.c_uint64(0)
    cyclic = ctypes.c_uint64(0)
    code = lib.hetaira_directed_triads_csr(
        native_accel._ptr_u32(indptr),
        1,
        native_accel._ptr_u32(indices),
        int(indices.size),
        1,
        ctypes.byref(transitive),
        ctypes.byref(cyclic),
    )
    assert code == 3
    code = lib.hetaira_directed_triads_csr(
        native_accel._ptr_u32(indptr),
        int(indptr.size),
        native_accel._ptr_u32(indices),
        0,
        1,
        ctypes.byref(transitive),
        ctypes.byref(cyclic),
    )
    assert code == 3


def test_nan_and_negative_weight_rejection_parity() -> None:
    times = np.array([0.1, 0.2], dtype=np.float64)
    values = np.array([1.0, 0.0, 0.2], dtype=np.float64)
    weights = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    perms = np.array([[0, 1, 2]], dtype=np.uint32)
    rates = np.ones((2, 7), dtype=np.float64)
    parent_ids = np.array([0], dtype=np.uint32)
    reply_ids = np.array([1], dtype=np.uint32)
    day_offsets = np.array([0, 1], dtype=np.uint32)
    lsm_perms = np.array([[0]], dtype=np.uint32)
    for use_native in _modes():
        with pytest.raises(ValueError):
            native_accel.hawkes_exp_loglik(
                times, float("nan"), 0.1, 1.0, 1.0, use_native=use_native
            )
        with pytest.raises(ValueError):
            native_accel.hawkes_exp_loglik(
                np.array([0.1, float("inf")]), 0.8, 0.1, 1.0, 1.0, use_native=use_native
            )
        bad_rates = rates.copy()
        bad_rates[0, 0] = float("nan")
        with pytest.raises(ValueError):
            native_accel.lsm_shuffle_exceed(
                bad_rates,
                parent_ids,
                reply_ids,
                day_offsets,
                lsm_perms,
                0.5,
                1e-6,
                use_native=use_native,
            )
        bad_values = values.copy()
        bad_values[0] = float("nan")
        with pytest.raises(ValueError):
            native_accel.if_then_perm_exceed(
                bad_values, weights, 1, perms, use_native=use_native
            )
        bad_weights = weights.copy()
        bad_weights[1] = -0.5
        with pytest.raises(ValueError):
            native_accel.if_then_perm_exceed(
                values, bad_weights, 1, perms, use_native=use_native
            )


def test_cross_day_lsm_swap_is_rejected_on_both_paths() -> None:
    rates = np.random.default_rng(1).random((4, 7))
    parent_ids = np.array([0, 1], dtype=np.uint32)
    reply_ids = np.array([2, 3], dtype=np.uint32)
    day_offsets = np.array([0, 1, 2], dtype=np.uint32)
    crossed = np.array([[1, 0]], dtype=np.uint32)
    for use_native in _modes():
        with pytest.raises(ValueError):
            native_accel.lsm_shuffle_exceed(
                rates,
                parent_ids,
                reply_ids,
                day_offsets,
                crossed,
                0.5,
                1e-6,
                use_native=use_native,
            )
        bad_offsets = np.array([0, 2, 1], dtype=np.uint32)
        with pytest.raises(ValueError):
            native_accel.lsm_shuffle_exceed(
                rates,
                parent_ids,
                reply_ids,
                bad_offsets,
                np.array([[0, 1]], dtype=np.uint32),
                0.5,
                1e-6,
                use_native=use_native,
            )


def test_hawkes_empty_ties_and_zero_alpha() -> None:
    for use_native in _modes():
        loglik, lambdas = native_accel.hawkes_exp_loglik(
            [], 0.5, 0.0, 1.0, 2.0, use_native=use_native
        )
        assert lambdas.shape == (0,)
        assert loglik == pytest.approx(-1.0, abs=1e-12)
        tied = np.array([0.2, 0.2, 0.5], dtype=np.float64)
        loglik, lambdas = native_accel.hawkes_exp_loglik(
            tied, 0.8, 0.0, 1.1, 1.0, use_native=use_native
        )
        assert math.isfinite(loglik)
        assert lambdas == pytest.approx(np.array([0.8, 0.8, 0.8]), abs=1e-12)


def test_raw_csr_self_loops_and_duplicates_are_ignored() -> None:
    indptr = np.array([0, 3, 4], dtype=np.uint32)
    indices = np.array([0, 1, 1, 0], dtype=np.uint32)
    for use_native in _modes():
        counts = native_accel.directed_triads_csr(
            indptr, indices, 2, use_native=use_native
        )
        assert counts == (0, 0)


def test_lsm_empty_pairs_and_zero_shuffles() -> None:
    rates = np.ones((2, 7), dtype=np.float64)
    empty_ids = np.empty(0, dtype=np.uint32)
    day_offsets = np.array([0], dtype=np.uint32)
    empty_perms = np.empty((0, 0), dtype=np.uint32)
    parent_ids = np.array([0], dtype=np.uint32)
    reply_ids = np.array([1], dtype=np.uint32)
    one_day = np.array([0, 1], dtype=np.uint32)
    zero_shuffles = np.empty((0, 1), dtype=np.uint32)
    for use_native in _modes():
        assert (
            native_accel.lsm_shuffle_exceed(
                rates,
                empty_ids,
                empty_ids,
                day_offsets,
                empty_perms,
                0.5,
                1e-6,
                use_native=use_native,
            )
            == 0
        )
        assert (
            native_accel.lsm_shuffle_exceed(
                rates,
                parent_ids,
                reply_ids,
                one_day,
                zero_shuffles,
                0.5,
                1e-6,
                use_native=use_native,
            )
            == 0
        )


def test_lsm_shuffle_stats_python_matches_exceed_and_means() -> None:
    rng = np.random.default_rng(20)
    rates = rng.random((12, 7))
    parent_ids = np.array([0, 1, 2, 3, 4, 5], dtype=np.uint32)
    reply_ids = np.array([6, 7, 8, 9, 10, 11], dtype=np.uint32)
    day_offsets = np.array([0, 3, 6], dtype=np.uint32)
    observed, perms = _lsm_observed_and_perms(
        rates, parent_ids, reply_ids, day_offsets, 40, seed=20
    )
    exceed, means = native_accel.lsm_shuffle_stats(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=False,
    )
    manual_means = []
    for row in perms:
        scores = [
            lsm_from_vectors(
                tuple(rates[int(parent_ids[pair])]),
                tuple(rates[int(reply_ids[int(row[pair])])]),
            )
            for pair in range(parent_ids.size)
        ]
        manual_means.append(float(sum(scores) / len(scores)))
    assert means == pytest.approx(manual_means, abs=1e-12)
    assert exceed == sum(1 for item in manual_means if item >= observed)
    exceed_only = native_accel.lsm_shuffle_exceed(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=False,
    )
    assert exceed == exceed_only


@pytest.mark.skipif(NATIVE_DISABLED, reason="native accelerator disabled")
def test_lsm_shuffle_stats_native_matches_python() -> None:
    if not _native_ready():
        pytest.skip("native library is not available")
    rng = np.random.default_rng(20)
    rates = rng.random((12, 7))
    parent_ids = np.array([0, 1, 2, 3, 4, 5], dtype=np.uint32)
    reply_ids = np.array([6, 7, 8, 9, 10, 11], dtype=np.uint32)
    day_offsets = np.array([0, 3, 6], dtype=np.uint32)
    observed, perms = _lsm_observed_and_perms(
        rates, parent_ids, reply_ids, day_offsets, 200, seed=20
    )
    py_exceed, py_means = native_accel.lsm_shuffle_stats(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=False,
    )
    native_exceed, native_means = native_accel.lsm_shuffle_stats(
        rates,
        parent_ids,
        reply_ids,
        day_offsets,
        perms,
        observed,
        EPSILON,
        use_native=True,
    )
    assert native_exceed == py_exceed
    assert native_means == pytest.approx(py_means, abs=1e-12)


def test_lsm_shuffle_stats_rejects_cross_day_and_nan() -> None:
    rates = np.random.default_rng(1).random((4, 7))
    parent_ids = np.array([0, 1], dtype=np.uint32)
    reply_ids = np.array([2, 3], dtype=np.uint32)
    day_offsets = np.array([0, 1, 2], dtype=np.uint32)
    crossed = np.array([[1, 0]], dtype=np.uint32)
    for use_native in _modes():
        with pytest.raises(ValueError):
            native_accel.lsm_shuffle_stats(
                rates,
                parent_ids,
                reply_ids,
                day_offsets,
                crossed,
                0.5,
                1e-6,
                use_native=use_native,
            )
        bad = rates.copy()
        bad[0, 0] = float("nan")
        with pytest.raises(ValueError):
            native_accel.lsm_shuffle_stats(
                bad,
                parent_ids,
                reply_ids,
                day_offsets,
                np.array([[0, 1]], dtype=np.uint32),
                0.5,
                1e-6,
                use_native=use_native,
            )


def _ipc_turn(
    index: int,
    participant_id: str,
    day: int,
    *,
    reply_to: str | None = None,
    acts: tuple[str, ...] = (),
) -> CodedTurn:
    when = datetime(2025, 1, 1, 10, 0, tzinfo=UTC) + timedelta(days=day, minutes=index)
    return CodedTurn(
        message_id=f"m{index}",
        revision_id=f"r{index}",
        participant_id=participant_id,
        conversation_id="c1",
        external_id=str(index),
        reply_to_external_id=reply_to,
        sent_at=when,
        day=day,
        text="текст",
        own="текст",
        talk_id="t1",
        kinds=0,
        acts=frozenset(acts),
        nouns=(),
        word_count=4,
        is_question="help_question" in acts,
    )


def _ipc_coding(turns: list[CodedTurn], people: tuple[str, ...]) -> SnapshotCoding:
    by_person: dict[str, list[CodedTurn]] = {pid: [] for pid in people}
    for turn in turns:
        by_person[turn.participant_id].append(turn)
    return SnapshotCoding(
        corpus_id="corp",
        snapshot_id="snap",
        h0=0,
        turns=tuple(turns),
        unresolved=(),
        by_person=by_person,
        first_day={pid: 0 for pid in people},
    )


def _pack_ipc_tables(
    coding: SnapshotCoding, person_id: str, draws: np.ndarray
) -> dict[str, object]:
    stats = ipc_mod._ipc_bootstrap_stats(coding)
    people = list(stats.people)
    index_of = {pid: idx for idx, pid in enumerate(people)}
    target = index_of[person_id]
    days = sorted({turn.day for turn in coding.by_person[person_id]})
    person_days: list[int] = []
    person_n: list[int] = []
    person_flags: list[list[int]] = []
    offsets = [0]
    n_total = []
    flags_total = []
    answers = []
    for pid in people:
        day_map = stats.n_by_person_day.get(pid, {})
        flag_map = stats.flags_by_person_day.get(pid, {})
        for day in sorted(day_map):
            person_days.append(int(day))
            person_n.append(int(day_map[day]))
            blob = flag_map.get(day, {})
            person_flags.append(
                [int(blob.get(key, 0)) for key in native_accel.IPC_ADDITIVE_FLAG_KEYS]
            )
        offsets.append(len(person_days))
        n_total.append(int(stats.n_by_person.get(pid, 0)))
        flags_total.append(
            [
                int(stats.flags_by_person.get(pid, {}).get(key, 0))
                for key in native_accel.IPC_ADDITIVE_FLAG_KEYS
            ]
        )
        answers.append(int(stats.answers_help_by_person.get(pid, 0)))
    help_speaker: list[int] = []
    help_child_day: list[int] = []
    help_parent_speaker: list[int] = []
    help_parent_day: list[int] = []
    help_parent_is_help: list[int] = []
    for pid in people:
        for row in stats.help_rows_by_speaker.get(pid, []):
            help_speaker.append(index_of[row.speaker])
            help_child_day.append(int(row.child_day))
            if row.parent_speaker is None:
                help_parent_speaker.append(-1)
                help_parent_day.append(-1)
            else:
                help_parent_speaker.append(index_of.get(row.parent_speaker, -1))
                help_parent_day.append(
                    -1 if row.parent_day is None else int(row.parent_day)
                )
            help_parent_is_help.append(1 if row.parent_is_help else 0)
    ignore_addressee: list[int] = []
    ignore_addresser: list[int] = []
    ignore_parent_day: list[int] = []
    ignore_addresser_day: list[int] = []
    reply_offsets = [0]
    reply_days: list[int] = []
    for pid in people:
        for event in stats.ignore_by_addressee.get(pid, []):
            if event.addresser not in index_of:
                continue
            ignore_addressee.append(index_of[event.addressee])
            ignore_addresser.append(index_of[event.addresser])
            ignore_parent_day.append(int(event.parent_day))
            ignore_addresser_day.append(int(event.addresser_day))
            reply_days.extend(sorted(event.reply_days))
            reply_offsets.append(len(reply_days))
    raw = ipc_mod._person_raw(coding)
    population_ids = ipc_mod.ipc_population(raw)
    population = [index_of[pid] for pid in population_ids if pid in index_of]
    return {
        "day_ids": np.asarray(days, dtype=np.int32),
        "draws": np.ascontiguousarray(draws, dtype=np.uint32),
        "target_person": target,
        "person_day_offsets": np.asarray(offsets, dtype=np.uint32),
        "person_days": np.asarray(person_days, dtype=np.int32),
        "person_n": np.asarray(person_n, dtype=np.uint32),
        "person_flags": np.asarray(person_flags, dtype=np.uint32).reshape(-1, 8)
        if person_flags
        else np.zeros((0, 8), dtype=np.uint32),
        "person_n_total": np.asarray(n_total, dtype=np.uint32),
        "person_flags_total": np.asarray(flags_total, dtype=np.uint32),
        "person_answers_help": np.asarray(answers, dtype=np.uint32),
        "help_speaker": np.asarray(help_speaker, dtype=np.uint32),
        "help_child_day": np.asarray(help_child_day, dtype=np.int32),
        "help_parent_speaker": np.asarray(help_parent_speaker, dtype=np.int32),
        "help_parent_day": np.asarray(help_parent_day, dtype=np.int32),
        "help_parent_is_help": np.asarray(help_parent_is_help, dtype=np.uint8),
        "ignore_addressee": np.asarray(ignore_addressee, dtype=np.uint32),
        "ignore_addresser": np.asarray(ignore_addresser, dtype=np.uint32),
        "ignore_parent_day": np.asarray(ignore_parent_day, dtype=np.int32),
        "ignore_addresser_day": np.asarray(ignore_addresser_day, dtype=np.int32),
        "ignore_reply_offsets": np.asarray(reply_offsets, dtype=np.uint32),
        "ignore_reply_days": np.asarray(reply_days, dtype=np.int32),
        "population": np.asarray(population, dtype=np.uint32),
        "people": people,
        "population_ids": population_ids,
        "days": days,
        "stats": stats,
    }


def _ipc_reference_draws(
    coding: SnapshotCoding, person_id: str, draws: np.ndarray, packed: dict[str, object]
) -> tuple[np.ndarray, np.ndarray]:
    stats = packed["stats"]
    days = packed["days"]
    population = packed["population_ids"]
    samples_a = np.empty(draws.shape[0], dtype=float)
    samples_c = np.empty(draws.shape[0], dtype=float)
    for draw in range(draws.shape[0]):
        picked = [days[int(i)] for i in draws[draw].tolist()]
        multiplicity: dict[int, int] = {}
        for day in picked:
            multiplicity[day] = multiplicity.get(day, 0) + 1
        fake_raw = ipc_mod._raw_on_draw(stats, person_id, set(multiplicity), multiplicity)
        agency, communion = ipc_mod._axes(fake_raw, person_id, population)
        samples_a[draw] = agency
        samples_c[draw] = communion
    return samples_a, samples_c


def _ipc_fixture_coding() -> tuple[SnapshotCoding, str]:
    people = tuple(f"p{i}" for i in range(8))
    turns: list[CodedTurn] = []
    index = 0
    for day in range(20):
        for pid in people:
            acts: list[str] = []
            if (day + int(pid[1])) % 3 == 0:
                acts.append("direct")
            if (day + int(pid[1])) % 4 == 0:
                acts.append("thanks")
            turns.append(_ipc_turn(index, pid, day, acts=tuple(acts)))
            index += 1
    # Cross-person help: p0 asks, p1 answers.
    turns.append(_ipc_turn(index, "p0", 3, acts=("help_question",)))
    help_id = str(index)
    index += 1
    turns.append(_ipc_turn(index, "p1", 3, reply_to=help_id))
    index += 1
    # Self-reply help.
    turns.append(_ipc_turn(index, "p2", 4, acts=("help_question",)))
    self_id = str(index)
    index += 1
    turns.append(_ipc_turn(index, "p2", 4, reply_to=self_id))
    index += 1
    # Missing parent.
    turns.append(_ipc_turn(index, "p3", 5, reply_to="missing-parent"))
    index += 1
    # Direct address of p1 by p4, answered by p1.
    turns.append(_ipc_turn(index, "p1", 6))
    parent_id = str(index)
    index += 1
    turns.append(_ipc_turn(index, "p4", 6, reply_to=parent_id))
    address_id = str(index)
    index += 1
    turns.append(_ipc_turn(index, "p1", 6, reply_to=address_id))
    # p7 is never addressed, so ignore rate stays None / addressed == 0.
    return _ipc_coding(turns, people), "p1"


def test_ipc_bootstrap_person_draws_matches_ipc_logic() -> None:
    coding, person_id = _ipc_fixture_coding()
    raw = ipc_mod._person_raw(coding)
    assert raw["p7"]["ignores_direct_address"] is None
    packed_probe = _pack_ipc_tables(
        coding, person_id, np.zeros((1, 20), dtype=np.uint32)
    )
    days = packed_probe["days"]
    rng = np.random.Generator(np.random.PCG64(20))
    draws = np.stack(
        [rng.integers(0, len(days), size=len(days)) for _ in range(24)]
    ).astype(np.uint32)
    packed = _pack_ipc_tables(coding, person_id, draws)
    ref_a, ref_c = _ipc_reference_draws(coding, person_id, draws, packed)
    call_kwargs = {
        key: packed[key]
        for key in packed
        if key not in {"people", "population_ids", "days", "stats"}
    }
    for use_native in _modes():
        agency, communion = native_accel.ipc_bootstrap_person_draws(
            **call_kwargs, use_native=use_native
        )
        assert agency == pytest.approx(ref_a, abs=1e-12)
        assert communion == pytest.approx(ref_c, abs=1e-12)

    packed_p7 = _pack_ipc_tables(coding, "p7", draws)
    ref7_a, ref7_c = _ipc_reference_draws(coding, "p7", draws, packed_p7)
    p7_kwargs = {
        key: packed_p7[key]
        for key in packed_p7
        if key not in {"people", "population_ids", "days", "stats"}
    }
    py_a, py_c = native_accel.ipc_bootstrap_person_draws(**p7_kwargs, use_native=False)
    assert py_a == pytest.approx(ref7_a, abs=1e-12)
    assert py_c == pytest.approx(ref7_c, abs=1e-12)


def _outcome_index(name: str) -> int:
    return list(OUTCOME_KEYS).index(name)


def _pack_sign_rows(
    rows: tuple[SignUseRecord, ...],
) -> dict[str, object]:
    person_order: list[str] = []
    seen_people: set[str] = set()
    first_by_person: dict[str, list[SignUseRecord]] = {}
    seen_messages: dict[str, set[str]] = {}
    sign_keys: list[str] = []
    seen_signs: set[str] = set()
    uses_by_person_sign: dict[tuple[str, str], list[SignUseRecord]] = {}
    days: set[int] = set()
    for row in rows:
        if row.sender_id is None:
            continue
        if row.sender_id not in seen_people:
            seen_people.add(row.sender_id)
            person_order.append(row.sender_id)
            first_by_person[row.sender_id] = []
            seen_messages[row.sender_id] = set()
        if row.sign_key not in seen_signs:
            seen_signs.add(row.sign_key)
            sign_keys.append(row.sign_key)
        if row.message_id not in seen_messages[row.sender_id]:
            first_by_person[row.sender_id].append(row)
            seen_messages[row.sender_id].add(row.message_id)
        uses_by_person_sign.setdefault((row.sender_id, row.sign_key), []).append(row)
        days.add(int(row.activity_day))
    first_offsets = [0]
    first_days: list[int] = []
    first_outcomes: list[int] = []
    for person in person_order:
        for row in first_by_person[person]:
            first_days.append(int(row.activity_day))
            first_outcomes.append(_outcome_index(row.after_class))
        first_offsets.append(len(first_days))
    sign_offsets = [0]
    sign_days: list[int] = []
    sign_outcomes: list[int] = []
    n_signs = len(sign_keys)
    for person in person_order:
        for sign in sign_keys:
            for row in uses_by_person_sign.get((person, sign), []):
                sign_days.append(int(row.activity_day))
                sign_outcomes.append(_outcome_index(row.after_class))
            sign_offsets.append(len(sign_days))
    return {
        "n_people": len(person_order),
        "n_signs": n_signs,
        "first_offsets": np.asarray(first_offsets, dtype=np.uint32),
        "first_days": np.asarray(first_days, dtype=np.int32),
        "first_outcomes": np.asarray(first_outcomes, dtype=np.uint8),
        "sign_offsets": np.asarray(sign_offsets, dtype=np.uint32),
        "sign_days": np.asarray(sign_days, dtype=np.int32),
        "sign_outcomes": np.asarray(sign_outcomes, dtype=np.uint8),
        "person_order": person_order,
        "sign_keys": sign_keys,
        "day_ids": np.asarray(sorted(days), dtype=np.int32),
    }


def _naive_expected_share_from_rows(
    rows: tuple[SignUseRecord, ...], participant_id: str, sign_key: str
) -> dict[str, float]:
    keys = list(OUTCOME_KEYS)
    others_sign: dict[str, list[SignUseRecord]] = {}
    others_all: dict[str, list[SignUseRecord]] = {}
    person_all: list[SignUseRecord] = []
    seen_person: set[str] = set()
    seen_other: dict[str, set[str]] = {}
    person_order: list[str] = []
    seen_people: set[str] = set()
    for row in rows:
        sender_id = row.sender_id
        if sender_id is None:
            continue
        if sender_id not in seen_people:
            seen_people.add(sender_id)
            person_order.append(sender_id)
        if sender_id == participant_id:
            if row.message_id not in seen_person:
                person_all.append(row)
                seen_person.add(row.message_id)
            continue
        seen_other.setdefault(sender_id, set())
        others_all.setdefault(sender_id, [])
        if row.message_id not in seen_other[sender_id]:
            others_all[sender_id].append(row)
            seen_other[sender_id].add(row.message_id)
        if row.sign_key == sign_key:
            others_sign.setdefault(sender_id, []).append(row)

    def outcome_table(facts: list[SignUseRecord]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for fact in facts:
            counts[fact.after_class] = counts.get(fact.after_class, 0) + 1
        return counts

    def normalize(counts: dict[str, int]) -> dict[str, float]:
        total = sum(counts.get(key, 0) for key in keys)
        if total <= 0:
            return {key: 0.0 for key in keys}
        return {key: counts.get(key, 0) / total for key in keys}

    def capped_share(groups: dict[str, list[SignUseRecord]], cap: int) -> dict[str, float]:
        pooled = {key: 0.0 for key in keys}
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
    chat_sign: dict[str, int] = {}
    chat_all: dict[str, int] = {}
    seen_chat: set[str] = set()
    for row in rows:
        if row.sender_id is None:
            continue
        if row.message_id not in seen_chat:
            chat_all[row.after_class] = chat_all.get(row.after_class, 0) + 1
            seen_chat.add(row.message_id)
        if row.sign_key == sign_key:
            chat_sign[row.after_class] = chat_sign.get(row.after_class, 0) + 1
    for candidate in (m_k, normalize(chat_sign), b_k, normalize(chat_all)):
        mass = sum(candidate.get(key, 0.0) for key in keys)
        if mass > 0:
            return {key: candidate.get(key, 0.0) / mass for key in keys}
    return {key: 1.0 / len(keys) for key in keys}


def _synthetic_sign_rows(message_count: int) -> tuple[SignUseRecord, ...]:
    people = [f"p{index}" for index in range(8)]
    signs = [("стенд", "word"), ("ага", "echo"), ("ну", "word")]
    outcomes = list(OUTCOME_KEYS)
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rows: list[SignUseRecord] = []
    for index in range(message_count):
        person = people[index % len(people)]
        sign_key, sign_kind = signs[index % len(signs)]
        rows.append(
            SignUseRecord(
                corpus_id="c",
                snapshot_id="s",
                sender_id=person,
                message_id=f"m{index}",
                sign_key=sign_key,
                sign_kind=sign_kind,
                after_class=outcomes[index % len(outcomes)],
                talk_id=f"t{index // 7}",
                activity_day=index // 20,
                sent_at=start + timedelta(minutes=index),
                ordinal=0,
                start_codepoint=0,
                end_codepoint=4,
            )
        )
        if index % 11 == 0:
            rows.append(
                SignUseRecord(
                    corpus_id="c",
                    snapshot_id="s",
                    sender_id=None,
                    message_id=f"m{index}",
                    sign_key="скрытый",
                    sign_kind="word",
                    after_class=outcomes[0],
                    talk_id=f"t{index // 7}",
                    activity_day=index // 20,
                    sent_at=start + timedelta(minutes=index),
                    ordinal=1,
                    start_codepoint=5,
                    end_codepoint=8,
                )
            )
    return tuple(rows)


def test_sign_expected_share_batch_matches_form04() -> None:
    rows = _synthetic_sign_rows(400)
    packed = _pack_sign_rows(rows)
    pairs = [
        (packed["person_order"].index(person), packed["sign_keys"].index(sign))
        for person in packed["person_order"]
        for sign in packed["sign_keys"]
    ]
    pair_person = np.asarray([item[0] for item in pairs], dtype=np.uint32)
    pair_sign = np.asarray([item[1] for item in pairs], dtype=np.uint32)
    rng = np.random.Generator(np.random.PCG64(7))
    day_ids = packed["day_ids"]
    draws = np.stack(
        [rng.integers(0, day_ids.size, size=day_ids.size) for _ in range(6)]
    ).astype(np.uint32)
    call = dict(
        n_people=packed["n_people"],
        n_signs=packed["n_signs"],
        first_offsets=packed["first_offsets"],
        first_days=packed["first_days"],
        first_outcomes=packed["first_outcomes"],
        sign_offsets=packed["sign_offsets"],
        sign_days=packed["sign_days"],
        sign_outcomes=packed["sign_outcomes"],
        pair_person=pair_person,
        pair_sign=pair_sign,
        day_ids=day_ids,
        draws=draws,
    )
    for use_native in _modes():
        shares, boot = native_accel.sign_expected_share_batch(
            **call, use_native=use_native
        )
        py_shares, py_boot = native_accel.sign_expected_share_batch(
            **call, use_native=False
        )
        assert shares == pytest.approx(py_shares, abs=1e-12)
        assert boot is not None and py_boot is not None
        assert boot == pytest.approx(py_boot, abs=1e-12)
        assert shares.shape == (len(pairs), 6)
        assert boot is not None and boot.shape == (6, len(pairs), 6)
        for pair_index, (person_ix, sign_ix) in enumerate(pairs):
            naive = _naive_expected_share_from_rows(
                rows,
                packed["person_order"][person_ix],
                packed["sign_keys"][sign_ix],
            )
            expected = np.asarray([naive[key] for key in OUTCOME_KEYS], dtype=np.float64)
            assert shares[pair_index] == pytest.approx(expected, abs=1e-12)
        assert np.isfinite(boot).all()


def test_sign_expected_share_fallback_and_empty_draws() -> None:
    rows = (
        SignUseRecord(
            corpus_id="c",
            snapshot_id="s",
            sender_id="p0",
            message_id="m0",
            sign_key="редкий",
            sign_kind="word",
            after_class=OUTCOME_KEYS[0],
            talk_id="t0",
            activity_day=0,
            sent_at=datetime(2024, 3, 1, tzinfo=UTC),
            ordinal=0,
            start_codepoint=0,
            end_codepoint=1,
        ),
    )
    packed = _pack_sign_rows(rows)
    shares, boot = native_accel.sign_expected_share_batch(
        n_people=packed["n_people"],
        n_signs=packed["n_signs"],
        first_offsets=packed["first_offsets"],
        first_days=packed["first_days"],
        first_outcomes=packed["first_outcomes"],
        sign_offsets=packed["sign_offsets"],
        sign_days=packed["sign_days"],
        sign_outcomes=packed["sign_outcomes"],
        pair_person=np.asarray([0], dtype=np.uint32),
        pair_sign=np.asarray([0], dtype=np.uint32),
        use_native=False,
    )
    naive = _naive_expected_share_from_rows(rows, "p0", "редкий")
    expected = np.asarray([naive[key] for key in OUTCOME_KEYS], dtype=np.float64)
    assert shares[0] == pytest.approx(expected, abs=1e-12)
    assert boot is None


def test_ipc_and_sign_reject_bad_indices() -> None:
    coding, person_id = _ipc_fixture_coding()
    draws = np.zeros((2, 20), dtype=np.uint32)
    packed = _pack_ipc_tables(coding, person_id, draws)
    call_kwargs = {
        key: packed[key]
        for key in packed
        if key not in {"people", "population_ids", "days", "stats"}
    }
    bad = dict(call_kwargs)
    bad["draws"] = np.full((2, 20), 99, dtype=np.uint32)
    for use_native in _modes():
        with pytest.raises(ValueError):
            native_accel.ipc_bootstrap_person_draws(**bad, use_native=use_native)
        with pytest.raises(ValueError):
            native_accel.sign_expected_share_batch(
                n_people=1,
                n_signs=1,
                first_offsets=np.asarray([0, 1], dtype=np.uint32),
                first_days=np.asarray([0], dtype=np.int32),
                first_outcomes=np.asarray([9], dtype=np.uint8),
                sign_offsets=np.asarray([0, 1], dtype=np.uint32),
                sign_days=np.asarray([0], dtype=np.int32),
                sign_outcomes=np.asarray([0], dtype=np.uint8),
                pair_person=np.asarray([0], dtype=np.uint32),
                pair_sign=np.asarray([0], dtype=np.uint32),
                use_native=use_native,
            )


def test_csr_offsets_reject_non_monotonic_and_out_of_range_on_both_paths() -> None:
    coding, person_id = _ipc_fixture_coding()
    draws = np.zeros((2, 20), dtype=np.uint32)
    packed = _pack_ipc_tables(coding, person_id, draws)
    ipc_kwargs = {
        key: packed[key]
        for key in packed
        if key not in {"people", "population_ids", "days", "stats"}
    }
    n_person_days = int(packed["person_days"].size)
    rows = _synthetic_sign_rows(80)
    sign_packed = _pack_sign_rows(rows)
    sign_kwargs = dict(
        n_people=sign_packed["n_people"],
        n_signs=sign_packed["n_signs"],
        first_offsets=sign_packed["first_offsets"],
        first_days=sign_packed["first_days"],
        first_outcomes=sign_packed["first_outcomes"],
        sign_offsets=sign_packed["sign_offsets"],
        sign_days=sign_packed["sign_days"],
        sign_outcomes=sign_packed["sign_outcomes"],
        pair_person=np.asarray([0], dtype=np.uint32),
        pair_sign=np.asarray([0], dtype=np.uint32),
    )

    def _break_offsets(offsets: np.ndarray) -> np.ndarray:
        broken = np.array(offsets, copy=True)
        assert broken.size >= 3
        broken[1] = int(broken[-1])
        broken[2] = 0
        return broken

    for use_native in _modes():
        bad_person_days = dict(ipc_kwargs)
        bad_person_days["person_day_offsets"] = _break_offsets(
            packed["person_day_offsets"]
        )
        with pytest.raises(ValueError):
            native_accel.ipc_bootstrap_person_draws(
                **bad_person_days, use_native=use_native
            )

        jumped = dict(ipc_kwargs)
        jumped_offsets = np.array(packed["person_day_offsets"], copy=True)
        jumped_offsets[1] = n_person_days + 3
        jumped["person_day_offsets"] = jumped_offsets
        with pytest.raises(ValueError):
            native_accel.ipc_bootstrap_person_draws(**jumped, use_native=use_native)

        bad_ignore = dict(ipc_kwargs)
        bad_ignore["ignore_reply_offsets"] = _break_offsets(
            packed["ignore_reply_offsets"]
        )
        with pytest.raises(ValueError):
            native_accel.ipc_bootstrap_person_draws(
                **bad_ignore, use_native=use_native
            )

        bad_first = dict(sign_kwargs)
        bad_first["first_offsets"] = _break_offsets(sign_packed["first_offsets"])
        with pytest.raises(ValueError):
            native_accel.sign_expected_share_batch(**bad_first, use_native=use_native)

        bad_sign = dict(sign_kwargs)
        bad_sign["sign_offsets"] = _break_offsets(sign_packed["sign_offsets"])
        with pytest.raises(ValueError):
            native_accel.sign_expected_share_batch(**bad_sign, use_native=use_native)

        with pytest.raises(ValueError):
            native_accel.directed_triads_csr(
                np.asarray([0, 2, 1], dtype=np.uint32),
                np.asarray([1], dtype=np.uint32),
                2,
                use_native=use_native,
            )
        with pytest.raises(ValueError):
            native_accel.lsm_shuffle_stats(
                np.ones((2, 7), dtype=np.float64),
                np.asarray([0], dtype=np.uint32),
                np.asarray([1], dtype=np.uint32),
                np.asarray([0, 2, 1], dtype=np.uint32),
                np.asarray([[0]], dtype=np.uint32),
                0.5,
                1e-6,
                use_native=use_native,
            )


def test_as_u32_rejects_negative_fractional_and_nan_csr_offsets() -> None:
    coding, person_id = _ipc_fixture_coding()
    draws = np.zeros((2, 20), dtype=np.uint32)
    packed = _pack_ipc_tables(coding, person_id, draws)
    ipc_kwargs = {
        key: packed[key]
        for key in packed
        if key not in {"people", "population_ids", "days", "stats"}
    }
    rows = _synthetic_sign_rows(40)
    sign_packed = _pack_sign_rows(rows)
    sign_kwargs = dict(
        n_people=sign_packed["n_people"],
        n_signs=sign_packed["n_signs"],
        first_offsets=sign_packed["first_offsets"],
        first_days=sign_packed["first_days"],
        first_outcomes=sign_packed["first_outcomes"],
        sign_offsets=sign_packed["sign_offsets"],
        sign_days=sign_packed["sign_days"],
        sign_outcomes=sign_packed["sign_outcomes"],
        pair_person=np.asarray([0], dtype=np.uint32),
        pair_sign=np.asarray([0], dtype=np.uint32),
    )
    bad_offsets = (
        [0, -1, 1],
        np.asarray([0, -1, 1], dtype=np.int32),
        np.asarray([0.0, -1.0, 1.0], dtype=np.float64),
        np.asarray([0.0, 1.5, 1.0], dtype=np.float64),
        np.asarray([0.0, float("nan"), 1.0], dtype=np.float64),
    )
    for use_native in _modes():
        for offsets in bad_offsets:
            with pytest.raises(ValueError):
                native_accel.directed_triads_csr(
                    offsets,
                    np.asarray([1], dtype=np.uint32),
                    2,
                    use_native=use_native,
                )
            bad_ipc = dict(ipc_kwargs)
            bad_ipc["person_day_offsets"] = offsets
            with pytest.raises(ValueError):
                native_accel.ipc_bootstrap_person_draws(
                    **bad_ipc, use_native=use_native
                )
            bad_sign = dict(sign_kwargs)
            bad_sign["first_offsets"] = offsets
            with pytest.raises(ValueError):
                native_accel.sign_expected_share_batch(
                    **bad_sign, use_native=use_native
                )
        with pytest.raises(ValueError):
            native_accel._as_u32([0, -1, 1])
        with pytest.raises(ValueError):
            native_accel._as_u32(np.asarray([-1], dtype=np.int32))
        with pytest.raises(ValueError):
            native_accel._as_u32(np.asarray([0.0, -1.0, 1.0], dtype=np.float64))
        for rejected in (
            [True, False],
            np.asarray([True, False]),
            np.asarray([0, 1, 1], dtype=object),
            np.asarray([True, False], dtype=object),
        ):
            with pytest.raises(ValueError):
                native_accel._as_u32(rejected)
            with pytest.raises(ValueError):
                native_accel.directed_triads_csr(
                    rejected,
                    np.asarray([1], dtype=np.uint32),
                    2,
                    use_native=use_native,
                )
        contiguous = np.asarray([0, 1, 2], dtype=np.uint32)
        assert native_accel._as_u32(contiguous) is contiguous
