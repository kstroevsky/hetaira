from __future__ import annotations

import ctypes
import math
import os
import unicodedata
from itertools import permutations

import numpy as np
import pytest

from prometheus_observatory.shared_rules import native_accel
from prometheus_observatory.tone.lsm import EPSILON, lsm_from_vectors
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
