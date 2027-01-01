"""Optional zero-dependency native accelerator with exact pure-Python fallback.

NFC normalization always runs in Python before any UTF-8 crosses the FFI
boundary. The Rust ``cdylib`` never imports ``unicodedata`` tables, so Python
and Rust Unicode-version drift cannot change codepoint or UTF-16 offsets.
"""

from __future__ import annotations

import ctypes
import math
import os
import sys
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

HETAIRA_OK = 0
_LSM_CLASSES = 7
_LIB: ctypes.CDLL | None = None
_LIB_LOAD_ATTEMPTED = False
_LIB_ERROR: str | None = None


class NativeAccelError(ValueError):
    """Raised when a native kernel is requested but cannot run safely."""


def _disable_native() -> bool:
    return os.environ.get("HETAIRA_DISABLE_NATIVE", "").strip() == "1"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _library_filenames() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("libhetaira_native.dylib",)
    if sys.platform == "win32":
        return ("hetaira_native.dll", "libhetaira_native.dll")
    return ("libhetaira_native.so",)


def _candidate_library_paths() -> list[Path]:
    override = os.environ.get("HETAIRA_NATIVE_LIB_PATH", "").strip()
    if override:
        return [Path(override)]
    release_dir = _repo_root() / "rust" / "hetaira_native" / "target" / "release"
    return [release_dir / name for name in _library_filenames()]


def _configure_lib(lib: ctypes.CDLL) -> None:
    lib.hetaira_utf8_offset_luts.argtypes = [
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
    ]
    lib.hetaira_utf8_offset_luts.restype = ctypes.c_int32

    lib.hetaira_scan_word_spans_utf8.argtypes = [
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.hetaira_scan_word_spans_utf8.restype = ctypes.c_int32

    lib.hetaira_hawkes_exp_loglik.argtypes = [
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
    ]
    lib.hetaira_hawkes_exp_loglik.restype = ctypes.c_int32

    lib.hetaira_directed_triads_csr.argtypes = [
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint64),
    ]
    lib.hetaira_directed_triads_csr.restype = ctypes.c_int32

    lib.hetaira_lsm_shuffle_exceed.argtypes = [
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.POINTER(ctypes.c_uint64),
    ]
    lib.hetaira_lsm_shuffle_exceed.restype = ctypes.c_int32

    lib.hetaira_if_then_perm_exceed.argtypes = [
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_double),
    ]
    lib.hetaira_if_then_perm_exceed.restype = ctypes.c_int32


def _load_lib() -> ctypes.CDLL | None:
    global _LIB, _LIB_LOAD_ATTEMPTED, _LIB_ERROR
    if _disable_native():
        return None
    if _LIB_LOAD_ATTEMPTED:
        return _LIB
    _LIB_LOAD_ATTEMPTED = True
    for path in _candidate_library_paths():
        if not path.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(path))
            _configure_lib(lib)
        except OSError as exc:
            _LIB_ERROR = str(exc)
            continue
        _LIB = lib
        _LIB_ERROR = None
        return _LIB
    _LIB_ERROR = "native library not found"
    return None


def native_available() -> bool:
    """Return True when the compiled cdylib can be loaded and native use is enabled."""
    return _load_lib() is not None


def unicode_contract_info() -> dict[str, str]:
    """Describe the Unicode boundary: NFC happens only in Python."""
    return {
        "unicodedata_unidata_version": unicodedata.unidata_version,
        "normalization": "NFC_IN_PYTHON_ONLY",
        "native_available": str(native_available()).lower(),
    }


def _require_native(use_native: bool | None) -> bool:
    if use_native is False or _disable_native():
        return False
    available = native_available()
    if use_native is True and not available:
        raise NativeAccelError(_LIB_ERROR or "native accelerator is unavailable")
    return available


def _raise_native(code: int, kernel: str) -> None:
    raise NativeAccelError(f"{kernel} failed with native error code {code}")


def _nfc_utf8(text: str) -> tuple[str, bytes]:
    normalized = unicodedata.normalize("NFC", text or "")
    return normalized, normalized.encode("utf-8")


def _utf8_array(payload: bytes) -> np.ndarray:
    if not payload:
        return np.empty(0, dtype=np.uint8)
    return np.frombuffer(payload, dtype=np.uint8)


def _as_f64(values: Sequence[float] | np.ndarray) -> np.ndarray:
    array = np.ascontiguousarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError("expected a 1-D float64 array")
    return array


def _as_u32(values: Sequence[int] | np.ndarray) -> np.ndarray:
    array = np.ascontiguousarray(values, dtype=np.uint32)
    if array.ndim != 1:
        raise ValueError("expected a 1-D uint32 array")
    return array


def _ptr_u8(array: np.ndarray) -> Any:
    if array.size == 0:
        return ctypes.POINTER(ctypes.c_uint8)()
    return array.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))


def _ptr_u32(array: np.ndarray) -> Any:
    if array.size == 0:
        return ctypes.POINTER(ctypes.c_uint32)()
    return array.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32))


def _ptr_f64(array: np.ndarray) -> Any:
    if array.size == 0:
        return ctypes.POINTER(ctypes.c_double)()
    return array.ctypes.data_as(ctypes.POINTER(ctypes.c_double))


def _utf16_units(char: str) -> int:
    return 2 if ord(char) > 0xFFFF else 1


def is_hetaira_word_char(cp: int) -> bool:
    """Return True for the Unicode-version-independent Hetaira word alphabet."""
    return (
        0x30 <= cp <= 0x39
        or 0x41 <= cp <= 0x5A
        or 0x61 <= cp <= 0x7A
        or 0x00C0 <= cp <= 0x00D6
        or 0x00D8 <= cp <= 0x00F6
        or 0x00F8 <= cp <= 0x024F
        or 0x0400 <= cp <= 0x0481
        or 0x048A <= cp <= 0x052F
        or 0xA640 <= cp <= 0xA66D
        or 0xA680 <= cp <= 0xA69D
    )


def _python_offset_luts(text: str) -> dict[str, Any]:
    utf16_at_cp = [0]
    utf16_len = 0
    for char in text:
        utf16_len += _utf16_units(char)
        utf16_at_cp.append(utf16_len)
    return {
        "text": text,
        "codepoint_count": len(text),
        "utf16_len": utf16_len,
        "utf16_at_cp": utf16_at_cp,
    }


def utf8_offset_luts(text: str, *, use_native: bool | None = None) -> dict[str, Any]:
    """Return codepoint/UTF-16 lengths and the codepoint→UTF-16 lookup table."""
    normalized, payload = _nfc_utf8(text)
    if not _require_native(use_native):
        return _python_offset_luts(normalized)

    lib = _load_lib()
    assert lib is not None
    utf8 = _utf8_array(payload)
    cp_count = ctypes.c_uint32(0)
    utf16_len = ctypes.c_uint32(0)
    # Valid UTF-8 has at most one codepoint per byte, so one call is enough.
    lut = np.empty(int(utf8.size) + 1, dtype=np.uint32)
    code = lib.hetaira_utf8_offset_luts(
        _ptr_u8(utf8),
        utf8.size,
        ctypes.byref(cp_count),
        ctypes.byref(utf16_len),
        _ptr_u32(lut),
        lut.size,
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_utf8_offset_luts")
    used = int(cp_count.value) + 1
    return {
        "text": normalized,
        "codepoint_count": int(cp_count.value),
        "utf16_len": int(utf16_len.value),
        "utf16_at_cp": lut[:used].astype(np.int64).tolist(),
    }


def _python_word_spans(text: str) -> list[tuple[int, int, int, int]]:
    spans: list[tuple[int, int, int, int]] = []
    cp_index = 0
    utf16_index = 0
    run_start_cp: int | None = None
    run_start_utf16 = 0
    for char in text:
        if is_hetaira_word_char(ord(char)):
            if run_start_cp is None:
                run_start_cp = cp_index
                run_start_utf16 = utf16_index
        elif run_start_cp is not None:
            spans.append((run_start_cp, cp_index, run_start_utf16, utf16_index))
            run_start_cp = None
        cp_index += 1
        utf16_index += _utf16_units(char)
    if run_start_cp is not None:
        spans.append((run_start_cp, cp_index, run_start_utf16, utf16_index))
    return spans


def scan_word_spans(
    text: str, *, use_native: bool | None = None
) -> list[tuple[int, int, int, int]]:
    """Return alphanumeric word spans as ``(start_cp, end_cp, start_utf16, end_utf16)``."""
    normalized, payload = _nfc_utf8(text)
    if not _require_native(use_native):
        return _python_word_spans(normalized)

    lib = _load_lib()
    assert lib is not None
    utf8 = _utf8_array(payload)
    if utf8.size == 0:
        return []
    span_count = ctypes.c_size_t(0)
    packed = np.empty(int(utf8.size) * 4, dtype=np.uint32)
    code = lib.hetaira_scan_word_spans_utf8(
        _ptr_u8(utf8),
        utf8.size,
        _ptr_u32(packed),
        int(utf8.size),
        ctypes.byref(span_count),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_scan_word_spans_utf8")
    count = int(span_count.value)
    spans: list[tuple[int, int, int, int]] = []
    for index in range(count):
        base = index * 4
        spans.append(
            (
                int(packed[base]),
                int(packed[base + 1]),
                int(packed[base + 2]),
                int(packed[base + 3]),
            )
        )
    return spans


def _python_hawkes(
    times: np.ndarray,
    mu: float,
    alpha: float,
    beta: float,
    horizon: float,
) -> tuple[float, np.ndarray]:
    if not (math.isfinite(mu) and mu > 0.0):
        raise ValueError("mu must be finite and > 0")
    if not (math.isfinite(alpha) and alpha >= 0.0):
        raise ValueError("alpha must be finite and >= 0")
    if not (math.isfinite(beta) and beta > 0.0):
        raise ValueError("beta must be finite and > 0")
    if not (math.isfinite(horizon) and horizon >= 0.0):
        raise ValueError("T must be finite and >= 0")
    if times.size and not (math.isfinite(float(times[-1])) and horizon >= float(times[-1])):
        raise ValueError("T must be >= the last timestamp")

    lambdas = np.empty(times.size, dtype=np.float64)
    excitation = 0.0
    loglik = 0.0
    compensator_events = 0.0
    prev = 0.0
    for index, time in enumerate(times.tolist()):
        if not math.isfinite(time):
            raise ValueError("timestamps must be finite")
        if index == 0:
            if time < 0.0:
                raise ValueError("timestamps must be monotonically non-decreasing")
            excitation = 0.0
        else:
            if time < prev:
                raise ValueError("timestamps must be monotonically non-decreasing")
            excitation = math.exp(-beta * (time - prev)) * (1.0 + excitation)
        intensity = mu + alpha * excitation
        if not (math.isfinite(intensity) and intensity > 0.0):
            raise ValueError("conditional intensity must be finite and positive")
        lambdas[index] = intensity
        loglik += math.log(intensity)
        compensator_events += 1.0 - math.exp(-beta * (horizon - time))
        prev = time
    loglik -= mu * horizon + (alpha / beta) * compensator_events
    return float(loglik), lambdas


def _validate_hawkes_inputs(
    times: np.ndarray,
    mu: float,
    alpha: float,
    beta: float,
    horizon: float,
) -> None:
    if not (math.isfinite(mu) and mu > 0.0):
        raise ValueError("mu must be finite and > 0")
    if not (math.isfinite(alpha) and alpha >= 0.0):
        raise ValueError("alpha must be finite and >= 0")
    if not (math.isfinite(beta) and beta > 0.0):
        raise ValueError("beta must be finite and > 0")
    if not (math.isfinite(horizon) and horizon >= 0.0):
        raise ValueError("T must be finite and >= 0")
    if times.size and not np.isfinite(times).all():
        raise ValueError("timestamps must be finite")
    if times.size and not (horizon >= float(times[-1])):
        raise ValueError("T must be >= the last timestamp")
    if times.size and float(times[0]) < 0.0:
        raise ValueError("timestamps must be monotonically non-decreasing")
    if times.size >= 2 and np.any(np.diff(times) < 0.0):
        raise ValueError("timestamps must be monotonically non-decreasing")


def hawkes_exp_loglik(
    times: Sequence[float] | np.ndarray,
    mu: float,
    alpha: float,
    beta: float,
    horizon: float,
    *,
    use_native: bool | None = None,
) -> tuple[float, np.ndarray]:
    """Return ``(loglik, lambda_at_events)`` for an exponential Hawkes kernel."""
    stamps = _as_f64(times)
    _validate_hawkes_inputs(stamps, float(mu), float(alpha), float(beta), float(horizon))
    if not _require_native(use_native):
        return _python_hawkes(stamps, mu, alpha, beta, horizon)

    lib = _load_lib()
    assert lib is not None
    loglik = ctypes.c_double(0.0)
    lambdas = np.empty(stamps.size, dtype=np.float64)
    code = lib.hetaira_hawkes_exp_loglik(
        _ptr_f64(stamps),
        stamps.size,
        float(mu),
        float(alpha),
        float(beta),
        float(horizon),
        ctypes.byref(loglik),
        _ptr_f64(lambdas) if stamps.size else ctypes.POINTER(ctypes.c_double)(),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_hawkes_exp_loglik")
    return float(loglik.value), lambdas


def edges_to_csr(
    n_nodes: int,
    edges: Sequence[tuple[int, int]],
) -> tuple[np.ndarray, np.ndarray]:
    """Build CSR ``indptr``/``indices`` from directed edges, dropping self-loops."""
    if n_nodes < 0:
        raise ValueError("n_nodes must be >= 0")
    grouped: list[list[int]] = [[] for _ in range(n_nodes)]
    seen: set[tuple[int, int]] = set()
    for left, right in edges:
        if left < 0 or right < 0 or left >= n_nodes or right >= n_nodes:
            raise ValueError("edge endpoint is outside n_nodes")
        if left == right or (left, right) in seen:
            continue
        seen.add((left, right))
        grouped[left].append(right)
    indices: list[int] = []
    indptr = [0]
    for neighbors in grouped:
        indices.extend(neighbors)
        indptr.append(len(indices))
    return np.asarray(indptr, dtype=np.uint32), np.asarray(indices, dtype=np.uint32)


def _python_directed_triads(
    indptr: np.ndarray, indices: np.ndarray, n_nodes: int
) -> tuple[int, int]:
    if indptr.size != n_nodes + 1:
        raise ValueError("indptr length must be n_nodes + 1")
    if int(indptr[0]) != 0 or int(indptr[-1]) != int(indices.size):
        raise ValueError("CSR indptr is inconsistent with indices")
    adjacency: list[list[int]] = []
    edges: set[tuple[int, int]] = set()
    for node in range(n_nodes):
        start = int(indptr[node])
        end = int(indptr[node + 1])
        if start > end or end > int(indices.size):
            raise ValueError("CSR indptr is not monotonically non-decreasing")
        neighbors: list[int] = []
        for target in indices[start:end].tolist():
            target_ix = int(target)
            if target_ix < 0 or target_ix >= n_nodes:
                raise ValueError("CSR index is out of bounds")
            if target_ix == node:
                continue
            edge = (node, target_ix)
            if edge not in edges:
                edges.add(edge)
                neighbors.append(target_ix)
        adjacency.append(neighbors)

    transitive = 0
    cyclic = 0
    for source, mids in enumerate(adjacency):
        for mid in mids:
            for target in adjacency[mid]:
                if target in (source, mid):
                    continue
                if (source, target) in edges:
                    transitive += 1
                if (target, source) in edges:
                    cyclic += 1
    return transitive, cyclic


def _validate_csr_buffers(indptr: np.ndarray, indices: np.ndarray, n_nodes: int) -> None:
    if n_nodes < 0:
        raise ValueError("n_nodes must be >= 0")
    if int(indptr.size) != n_nodes + 1:
        raise ValueError("indptr length must be n_nodes + 1")
    if int(indptr[0]) != 0 or int(indptr[-1]) != int(indices.size):
        raise ValueError("CSR indptr is inconsistent with indices")


def directed_triads_csr(
    indptr: Sequence[int] | np.ndarray,
    indices: Sequence[int] | np.ndarray,
    n_nodes: int,
    *,
    use_native: bool | None = None,
) -> tuple[int, int]:
    """Return ``(transitive_triads, cyclic_triads)`` over a directed CSR graph."""
    indptr_arr = _as_u32(indptr)
    indices_arr = _as_u32(indices)
    _validate_csr_buffers(indptr_arr, indices_arr, int(n_nodes))
    if not _require_native(use_native):
        return _python_directed_triads(indptr_arr, indices_arr, n_nodes)

    lib = _load_lib()
    assert lib is not None
    transitive = ctypes.c_uint64(0)
    cyclic = ctypes.c_uint64(0)
    code = lib.hetaira_directed_triads_csr(
        _ptr_u32(indptr_arr),
        int(indptr_arr.size),
        _ptr_u32(indices_arr),
        int(indices_arr.size),
        int(n_nodes),
        ctypes.byref(transitive),
        ctypes.byref(cyclic),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_directed_triads_csr")
    return int(transitive.value), int(cyclic.value)


def _lsm_from_rows(left: np.ndarray, right: np.ndarray, epsilon: float) -> float:
    parts = [
        abs(float(p_c) - float(r_c)) / (float(p_c) + float(r_c) + epsilon)
        for p_c, r_c in zip(left.tolist(), right.tolist(), strict=True)
    ]
    return 1.0 - (sum(parts) / len(parts))


def _validate_lsm_inputs(
    rates: np.ndarray,
    parent_ids: np.ndarray,
    reply_ids: np.ndarray,
    day_offsets: np.ndarray,
    perms: np.ndarray,
    observed_mean: float,
    epsilon: float,
) -> None:
    if not np.isfinite(rates).all():
        raise ValueError("rates must be finite")
    if not (math.isfinite(observed_mean) and math.isfinite(epsilon) and epsilon > 0.0):
        raise ValueError("observed_mean and epsilon must be finite and epsilon > 0")
    n_pairs = int(parent_ids.size)
    n_days = int(day_offsets.size) - 1
    n_messages = int(rates.shape[0])
    if int(day_offsets[0]) != 0 or int(day_offsets[-1]) != n_pairs:
        raise ValueError("day_offsets must start at 0 and end at n_pairs")
    if np.any(np.diff(day_offsets.astype(np.int64)) < 0):
        raise ValueError("day_offsets must be monotonically non-decreasing")
    if parent_ids.size and (
        int(parent_ids.max()) >= n_messages or int(reply_ids.max()) >= n_messages
    ):
        raise ValueError("parent_ids or reply_ids are out of range")
    for shuffle in range(int(perms.shape[0])):
        row = perms[shuffle]
        for day in range(n_days):
            start = int(day_offsets[day])
            end = int(day_offsets[day + 1])
            mapped = row[start:end]
            if mapped.size != end - start:
                raise ValueError("permutation row is truncated")
            if mapped.size and (
                int(mapped.min()) < start or int(mapped.max()) >= end
            ):
                raise ValueError("LSM permutation crossed a day boundary")
            if len(set(mapped.tolist())) != int(mapped.size):
                raise ValueError("LSM day permutation must be bijective")


def _python_lsm_shuffle_exceed(
    rates: np.ndarray,
    parent_ids: np.ndarray,
    reply_ids: np.ndarray,
    day_offsets: np.ndarray,
    perms: np.ndarray,
    observed_mean: float,
    epsilon: float,
) -> int:
    n_pairs = int(parent_ids.size)
    n_shuffles = int(perms.shape[0])
    exceed = 0
    for shuffle in range(n_shuffles):
        total = 0.0
        row = perms[shuffle]
        for pair in range(n_pairs):
            parent = int(parent_ids[pair])
            reply = int(reply_ids[int(row[pair])])
            total += _lsm_from_rows(rates[parent], rates[reply], epsilon)
        shuffle_mean = total / n_pairs if n_pairs else 0.0
        if shuffle_mean >= observed_mean:
            exceed += 1
    _ = day_offsets
    return exceed


def lsm_shuffle_exceed(
    rates: np.ndarray,
    parent_ids: Sequence[int] | np.ndarray,
    reply_ids: Sequence[int] | np.ndarray,
    day_offsets: Sequence[int] | np.ndarray,
    perms: np.ndarray,
    observed_mean: float,
    epsilon: float = 1e-6,
    *,
    use_native: bool | None = None,
) -> int:
    """Count LSM shuffles whose mean is ``>= observed_mean`` (``tone/lsm.py``)."""
    rates_arr = np.ascontiguousarray(rates, dtype=np.float64)
    if rates_arr.ndim != 2 or rates_arr.shape[1] != _LSM_CLASSES:
        raise ValueError("rates must have shape (M, 7)")
    parent_arr = _as_u32(parent_ids)
    reply_arr = _as_u32(reply_ids)
    offsets_arr = _as_u32(day_offsets)
    perm_arr = np.ascontiguousarray(perms, dtype=np.uint32)
    if perm_arr.ndim != 2 or perm_arr.shape[1] != parent_arr.size:
        raise ValueError("perms must have shape (B, n_pairs)")
    if parent_arr.size != reply_arr.size:
        raise ValueError("parent_ids and reply_ids must have the same length")
    if offsets_arr.size < 1:
        raise ValueError("day_offsets must contain at least the leading zero")
    _validate_lsm_inputs(
        rates_arr,
        parent_arr,
        reply_arr,
        offsets_arr,
        perm_arr,
        float(observed_mean),
        float(epsilon),
    )

    if not _require_native(use_native):
        return _python_lsm_shuffle_exceed(
            rates_arr,
            parent_arr,
            reply_arr,
            offsets_arr,
            perm_arr,
            float(observed_mean),
            float(epsilon),
        )

    lib = _load_lib()
    assert lib is not None
    exceed = ctypes.c_uint64(0)
    n_days = int(offsets_arr.size) - 1
    code = lib.hetaira_lsm_shuffle_exceed(
        _ptr_f64(rates_arr.reshape(-1)),
        int(rates_arr.shape[0]),
        _ptr_u32(parent_arr),
        _ptr_u32(reply_arr),
        _ptr_u32(offsets_arr),
        n_days,
        int(parent_arr.size),
        _ptr_u32(perm_arr.reshape(-1)),
        int(perm_arr.shape[0]),
        float(observed_mean),
        float(epsilon),
        ctypes.byref(exceed),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_lsm_shuffle_exceed")
    return int(exceed.value)


def _validate_if_then_inputs(
    values: np.ndarray,
    weights: np.ndarray,
    perms: np.ndarray,
) -> None:
    if not np.isfinite(values).all() or not np.isfinite(weights).all():
        raise ValueError("values and weights must be finite")
    if np.any(weights < 0.0):
        raise ValueError("weights must be non-negative")
    n_days = int(values.size)
    for row in perms:
        if row.size != n_days or len(set(row.tolist())) != n_days:
            raise ValueError("each permutation must be a bijection of day indices")
        if row.size and (int(row.min()) < 0 or int(row.max()) >= n_days):
            raise ValueError("permutation index is out of range")


def _weighted_mean(values: np.ndarray, weights: np.ndarray, indices: np.ndarray) -> float:
    chosen_w = weights[indices]
    chosen_v = values[indices]
    if not np.isfinite(chosen_w).all() or not np.isfinite(chosen_v).all():
        raise ValueError("values and weights must be finite")
    if np.any(chosen_w < 0.0):
        raise ValueError("weights must be non-negative")
    weight_sum = float(chosen_w.sum())
    if weight_sum <= 0.0:
        raise ValueError("treatment or control weights must sum to a positive value")
    return float(np.dot(chosen_w, chosen_v) / weight_sum)


def _python_if_then_perm_exceed(
    values: np.ndarray,
    weights: np.ndarray,
    n_treat: int,
    perms: np.ndarray,
) -> tuple[int, float]:
    identity = np.arange(values.size, dtype=np.uint32)
    obs_diff = _weighted_mean(values, weights, identity[:n_treat]) - _weighted_mean(
        values, weights, identity[n_treat:]
    )
    obs_abs = abs(obs_diff)
    exceed = 0
    for row in perms:
        perm_diff = _weighted_mean(values, weights, row[:n_treat]) - _weighted_mean(
            values, weights, row[n_treat:]
        )
        if abs(perm_diff) >= obs_abs:
            exceed += 1
    return exceed, float(obs_diff)


def if_then_perm_exceed(
    values: Sequence[float] | np.ndarray,
    weights: Sequence[float] | np.ndarray,
    n_treat: int,
    perms: np.ndarray,
    *,
    use_native: bool | None = None,
) -> tuple[int, float]:
    """Count day permutations with ``|perm_diff| >= |obs_diff|`` and return ``obs_diff``."""
    values_arr = _as_f64(values)
    weights_arr = _as_f64(weights)
    if values_arr.size != weights_arr.size:
        raise ValueError("values and weights must have the same length")
    if n_treat <= 0 or n_treat >= int(values_arr.size):
        raise ValueError("n_treat must be in 1 .. D-1")
    perm_arr = np.ascontiguousarray(perms, dtype=np.uint32)
    if perm_arr.ndim != 2 or perm_arr.shape[1] != values_arr.size:
        raise ValueError("perms must have shape (B, D)")
    _validate_if_then_inputs(values_arr, weights_arr, perm_arr)

    if not _require_native(use_native):
        return _python_if_then_perm_exceed(values_arr, weights_arr, int(n_treat), perm_arr)

    lib = _load_lib()
    assert lib is not None
    exceed = ctypes.c_uint64(0)
    obs_diff = ctypes.c_double(0.0)
    code = lib.hetaira_if_then_perm_exceed(
        _ptr_f64(values_arr),
        _ptr_f64(weights_arr),
        int(values_arr.size),
        int(n_treat),
        _ptr_u32(perm_arr.reshape(-1)),
        int(perm_arr.shape[0]),
        ctypes.byref(exceed),
        ctypes.byref(obs_diff),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_if_then_perm_exceed")
    return int(exceed.value), float(obs_diff.value)
