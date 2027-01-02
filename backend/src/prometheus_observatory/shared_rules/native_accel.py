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
_IPC_ADDITIVE_FLAGS = 8
_IPC_POP_MIN = 8
_SIGN_OUTCOMES = 6
_SIGN_CAP_OTHERS_SIGN = 50
_SIGN_CAP_OTHERS_ALL = 500
_SIGN_DENOM_GUARD = 1e-9
IPC_ADDITIVE_FLAG_KEYS = (
    "initiates",
    "directs",
    "disagrees_with_reason",
    "asks_permission",
    "yields",
    "thanks",
    "repairs",
    "targeted_ridicule",
)
SIGN_OUTCOME_KEYS = (
    "смех",
    "тепло",
    "спор",
    "переспрос",
    "обычный ответ",
    "никто не ответил",
)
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

    lib.hetaira_lsm_shuffle_stats.argtypes = [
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
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint64),
    ]
    lib.hetaira_lsm_shuffle_stats.restype = ctypes.c_int32

    lib.hetaira_ipc_bootstrap_axes.argtypes = [
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
    ]
    lib.hetaira_ipc_bootstrap_axes.restype = ctypes.c_int32

    lib.hetaira_sign_expected_share_batch.argtypes = [
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_size_t,
    ]
    lib.hetaira_sign_expected_share_batch.restype = ctypes.c_int32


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


_UINT32_MAX = 0xFFFF_FFFF


def _as_u32(values: Sequence[int] | np.ndarray) -> np.ndarray:
    if (
        isinstance(values, np.ndarray)
        and values.dtype == np.uint32
        and values.ndim == 1
        and values.flags.c_contiguous
    ):
        return values
    try:
        raw = np.asarray(values)
    except (OverflowError, ValueError, TypeError) as exc:
        raise ValueError("expected a 1-D uint32 array") from exc
    if raw.ndim != 1:
        raise ValueError("expected a 1-D uint32 array")
    if raw.dtype == np.uint32:
        return np.ascontiguousarray(raw, dtype=np.uint32)
    if raw.dtype == np.bool_ or raw.dtype == object or not (
        np.issubdtype(raw.dtype, np.integer) or np.issubdtype(raw.dtype, np.floating)
    ):
        raise ValueError("expected a 1-D uint32 array")
    if raw.size == 0:
        return np.ascontiguousarray(raw, dtype=np.uint32)
    if np.issubdtype(raw.dtype, np.integer):
        if int(raw.min()) < 0 or int(raw.max()) > _UINT32_MAX:
            raise ValueError("uint32 values must be integers in [0, 2**32-1]")
    else:
        if not np.isfinite(raw).all():
            raise ValueError("uint32 values must be finite exact integers")
        if not np.all(np.floor(raw) == raw):
            raise ValueError("uint32 values must be finite exact integers")
        if float(raw.min()) < 0.0 or float(raw.max()) > float(_UINT32_MAX):
            raise ValueError("uint32 values must be integers in [0, 2**32-1]")
    try:
        return np.ascontiguousarray(raw, dtype=np.uint32)
    except (OverflowError, ValueError, TypeError) as exc:
        raise ValueError("uint32 values must be integers in [0, 2**32-1]") from exc


def _as_i32(values: Sequence[int] | np.ndarray) -> np.ndarray:
    array = np.ascontiguousarray(values, dtype=np.int32)
    if array.ndim != 1:
        raise ValueError("expected a 1-D int32 array")
    return array


def _as_u8(values: Sequence[int] | np.ndarray) -> np.ndarray:
    array = np.ascontiguousarray(values, dtype=np.uint8)
    if array.ndim != 1:
        raise ValueError("expected a 1-D uint8 array")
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


def _ptr_i32(array: np.ndarray) -> Any:
    if array.size == 0:
        return ctypes.POINTER(ctypes.c_int32)()
    return array.ctypes.data_as(ctypes.POINTER(ctypes.c_int32))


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


def _validate_csr_offsets(offsets: np.ndarray, target_len: int, *, name: str) -> None:
    if int(offsets.size) < 1:
        raise ValueError(f"{name} must contain at least the leading zero")
    if int(offsets[0]) != 0 or int(offsets[-1]) != int(target_len):
        raise ValueError(f"{name} must start at 0 and end at the covered length")
    if offsets.size >= 2 and bool(np.any(offsets[1:] < offsets[:-1])):
        raise ValueError(f"{name} must be monotonically non-decreasing")


def _validate_csr_buffers(indptr: np.ndarray, indices: np.ndarray, n_nodes: int) -> None:
    if n_nodes < 0:
        raise ValueError("n_nodes must be >= 0")
    if int(indptr.size) != n_nodes + 1:
        raise ValueError("indptr length must be n_nodes + 1")
    _validate_csr_offsets(indptr, int(indices.size), name="CSR indptr")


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
    _validate_csr_offsets(day_offsets, n_pairs, name="day_offsets")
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


def _python_lsm_shuffle_stats(
    rates: np.ndarray,
    parent_ids: np.ndarray,
    reply_ids: np.ndarray,
    day_offsets: np.ndarray,
    perms: np.ndarray,
    observed_mean: float,
    epsilon: float,
) -> tuple[int, np.ndarray]:
    n_pairs = int(parent_ids.size)
    n_shuffles = int(perms.shape[0])
    means = np.empty(n_shuffles, dtype=np.float64)
    exceed = 0
    for shuffle in range(n_shuffles):
        total = 0.0
        row = perms[shuffle]
        for pair in range(n_pairs):
            parent = int(parent_ids[pair])
            reply = int(reply_ids[int(row[pair])])
            total += _lsm_from_rows(rates[parent], rates[reply], epsilon)
        shuffle_mean = total / n_pairs if n_pairs else 0.0
        means[shuffle] = shuffle_mean
        if shuffle_mean >= observed_mean:
            exceed += 1
    _ = day_offsets
    return exceed, means


def lsm_shuffle_stats(
    rates: np.ndarray,
    parent_ids: Sequence[int] | np.ndarray,
    reply_ids: Sequence[int] | np.ndarray,
    day_offsets: Sequence[int] | np.ndarray,
    perms: np.ndarray,
    observed_mean: float,
    epsilon: float = 1e-6,
    *,
    use_native: bool | None = None,
) -> tuple[int, np.ndarray]:
    """Return ``(exceed, shuffle_means)`` from one LSM day-shuffle pass."""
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
        return _python_lsm_shuffle_stats(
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
    means = np.empty(int(perm_arr.shape[0]), dtype=np.float64)
    n_days = int(offsets_arr.size) - 1
    code = lib.hetaira_lsm_shuffle_stats(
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
        _ptr_f64(means),
        int(means.size),
        ctypes.byref(exceed),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_lsm_shuffle_stats")
    return int(exceed.value), means


def _ipc_z_scalar(value: float, sample: list[float]) -> float:
    if len(sample) < _IPC_POP_MIN:
        return 0.0
    arr = np.asarray(sample, dtype=float)
    if arr.size <= 1 or float(arr.min()) == float(arr.max()):
        return 0.0
    var = float(np.var(arr, ddof=1))
    if var <= 0.0:
        return 0.0
    mean = float(np.mean(arr))
    return (value - mean) / math.sqrt(var)


def _validate_ipc_tables(
    *,
    n_people: int,
    n_target_days: int,
    target_person: int,
    day_ids: np.ndarray,
    person_day_offsets: np.ndarray,
    person_days: np.ndarray,
    person_n: np.ndarray,
    person_flags: np.ndarray,
    person_n_total: np.ndarray,
    person_flags_total: np.ndarray,
    person_answers_help: np.ndarray,
    help_speaker: np.ndarray,
    help_child_day: np.ndarray,
    help_parent_speaker: np.ndarray,
    help_parent_day: np.ndarray,
    help_parent_is_help: np.ndarray,
    ignore_addressee: np.ndarray,
    ignore_addresser: np.ndarray,
    ignore_parent_day: np.ndarray,
    ignore_addresser_day: np.ndarray,
    ignore_reply_offsets: np.ndarray,
    ignore_reply_days: np.ndarray,
    population: np.ndarray,
    draws: np.ndarray,
) -> None:
    if target_person < 0 or target_person >= n_people:
        raise ValueError("target_person is out of range")
    if int(person_day_offsets.size) != n_people + 1:
        raise ValueError("person_day_offsets length must be n_people + 1")
    _validate_csr_offsets(
        person_day_offsets, int(person_days.size), name="person_day_offsets"
    )
    if int(person_n.size) != int(person_days.size):
        raise ValueError("person_n length must match person_days")
    if person_flags.size != int(person_days.size) * _IPC_ADDITIVE_FLAGS:
        raise ValueError("person_flags must have shape (n_person_days, 8)")
    if int(person_n_total.size) != n_people or int(person_answers_help.size) != n_people:
        raise ValueError("person totals must have length n_people")
    if person_flags_total.size != n_people * _IPC_ADDITIVE_FLAGS:
        raise ValueError("person_flags_total must have shape (n_people, 8)")
    if int(day_ids.size) != n_target_days:
        raise ValueError("day_ids length must equal n_target_days")
    if draws.ndim != 2 or int(draws.shape[1]) != n_target_days:
        raise ValueError("draws must have shape (B, D)")
    if draws.size and (int(draws.min()) < 0 or int(draws.max()) >= n_target_days):
        raise ValueError("draw index is out of range")
    n_help = int(help_speaker.size)
    if not (
        int(help_child_day.size) == n_help
        and int(help_parent_speaker.size) == n_help
        and int(help_parent_day.size) == n_help
        and int(help_parent_is_help.size) == n_help
    ):
        raise ValueError("help row buffers must have the same length")
    n_ignore = int(ignore_addressee.size)
    if not (
        int(ignore_addresser.size) == n_ignore
        and int(ignore_parent_day.size) == n_ignore
        and int(ignore_addresser_day.size) == n_ignore
    ):
        raise ValueError("ignore event buffers must have the same length")
    if int(ignore_reply_offsets.size) != n_ignore + 1:
        raise ValueError("ignore_reply_offsets length must be n_ignore + 1")
    _validate_csr_offsets(
        ignore_reply_offsets, int(ignore_reply_days.size), name="ignore_reply_offsets"
    )
    if population.size and (int(population.min()) < 0 or int(population.max()) >= n_people):
        raise ValueError("population index is out of range")
    if help_speaker.size and int(help_speaker.max()) >= n_people:
        raise ValueError("help speaker is out of range")
    if help_parent_speaker.size and int(help_parent_speaker.max()) >= n_people:
        raise ValueError("help parent speaker is out of range")
    if ignore_addressee.size and int(ignore_addressee.max()) >= n_people:
        raise ValueError("ignore addressee is out of range")
    if ignore_addresser.size and int(ignore_addresser.max()) >= n_people:
        raise ValueError("ignore addresser is out of range")
    if help_parent_is_help.size and int(help_parent_is_help.max()) > 1:
        raise ValueError("help_parent_is_help must be 0 or 1")


def _python_ipc_bootstrap_person_draws(
    *,
    n_people: int,
    n_target_days: int,
    target_person: int,
    day_ids: np.ndarray,
    person_day_offsets: np.ndarray,
    person_days: np.ndarray,
    person_n: np.ndarray,
    person_flags: np.ndarray,
    person_n_total: np.ndarray,
    person_flags_total: np.ndarray,
    person_answers_help: np.ndarray,
    help_speaker: np.ndarray,
    help_child_day: np.ndarray,
    help_parent_speaker: np.ndarray,
    help_parent_day: np.ndarray,
    help_parent_is_help: np.ndarray,
    ignore_addressee: np.ndarray,
    ignore_addresser: np.ndarray,
    ignore_parent_day: np.ndarray,
    ignore_addresser_day: np.ndarray,
    ignore_reply_offsets: np.ndarray,
    ignore_reply_days: np.ndarray,
    population: np.ndarray,
    draws: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    flags = person_flags.reshape(-1, _IPC_ADDITIVE_FLAGS)
    flags_total = person_flags_total.reshape(n_people, _IPC_ADDITIVE_FLAGS)
    n_draws = int(draws.shape[0])
    agency = np.empty(n_draws, dtype=np.float64)
    communion = np.empty(n_draws, dtype=np.float64)

    def parent_present(parent_speaker: int, parent_day: int, presence: set[int]) -> bool:
        if parent_speaker < 0:
            return False
        if parent_speaker == target_person:
            return parent_day in presence
        return True

    def answers_help(person: int, presence: set[int], multiplicity: dict[int, int]) -> int:
        if person == target_person:
            total = 0
            for row in range(int(help_speaker.size)):
                if int(help_speaker[row]) != person or int(help_parent_is_help[row]) == 0:
                    continue
                weight = multiplicity.get(int(help_child_day[row]), 0)
                if weight == 0:
                    continue
                if parent_present(
                    int(help_parent_speaker[row]), int(help_parent_day[row]), presence
                ):
                    total += weight
            return total
        total = int(person_answers_help[person])
        for row in range(int(help_speaker.size)):
            if int(help_speaker[row]) != person:
                continue
            if int(help_parent_speaker[row]) != target_person:
                continue
            if int(help_parent_is_help[row]) == 0:
                continue
            if not parent_present(
                int(help_parent_speaker[row]), int(help_parent_day[row]), presence
            ):
                total -= 1
        return total

    def ignore_rate(person: int, presence: set[int], multiplicity: dict[int, int]) -> float | None:
        addressed = 0
        ignored = 0
        for event in range(int(ignore_addressee.size)):
            if int(ignore_addressee[event]) != person:
                continue
            start = int(ignore_reply_offsets[event])
            end = int(ignore_reply_offsets[event + 1])
            reply_days = [int(day) for day in ignore_reply_days[start:end].tolist()]
            if person == target_person:
                if int(ignore_parent_day[event]) not in presence:
                    continue
                weight = 1
                answered = any(day in presence for day in reply_days)
            else:
                if int(ignore_addresser[event]) == target_person:
                    weight = multiplicity.get(int(ignore_addresser_day[event]), 0)
                    if weight == 0:
                        continue
                else:
                    weight = 1
                answered = bool(reply_days)
            addressed += weight
            if not answered:
                ignored += weight
        if addressed == 0:
            return None
        return ignored / addressed

    def rates_on_draw(
        person: int, presence: set[int], multiplicity: dict[int, int]
    ) -> tuple[list[float], float | None]:
        totals = [0.0] * 9
        if person == target_person:
            n = 0
            start = int(person_day_offsets[person])
            end = int(person_day_offsets[person + 1])
            for slot in range(start, end):
                day = int(person_days[slot])
                weight = multiplicity.get(day, 0)
                if weight == 0:
                    continue
                n += int(person_n[slot]) * weight
                for flag in range(_IPC_ADDITIVE_FLAGS):
                    totals[flag] += float(flags[slot, flag]) * weight
            totals[8] = float(answers_help(person, presence, multiplicity))
        else:
            n = int(person_n_total[person])
            for flag in range(_IPC_ADDITIVE_FLAGS):
                totals[flag] = float(flags_total[person, flag])
            totals[8] = float(answers_help(person, presence, multiplicity))
        denom = float(max(n, 1))
        return [value / denom for value in totals], ignore_rate(person, presence, multiplicity)

    for draw in range(n_draws):
        multiplicity: dict[int, int] = {}
        presence: set[int] = set()
        for picked in draws[draw].tolist():
            day = int(day_ids[int(picked)])
            multiplicity[day] = multiplicity.get(day, 0) + 1
            presence.add(day)
        packed = [rates_on_draw(person, presence, multiplicity) for person in range(n_people)]
        target_rates, target_ignore = packed[target_person]
        agency_value = 0.0
        communion_value = 0.0
        for flag, sign in ((0, 1.0), (1, 1.0), (2, 1.0), (3, -1.0), (4, -1.0)):
            sample = [packed[int(pid)][0][flag] for pid in population.tolist()]
            agency_value += sign * _ipc_z_scalar(target_rates[flag], sample)
        for flag in (5, 6, 8):
            sample = [packed[int(pid)][0][flag] for pid in population.tolist()]
            communion_value += _ipc_z_scalar(target_rates[flag], sample)
        if target_ignore is not None:
            sample = [
                float(packed[int(pid)][1])
                for pid in population.tolist()
                if packed[int(pid)][1] is not None
            ]
            if sample:
                communion_value -= _ipc_z_scalar(float(target_ignore), sample)
        sample = [packed[int(pid)][0][7] for pid in population.tolist()]
        communion_value -= _ipc_z_scalar(target_rates[7], sample)
        agency[draw] = agency_value
        communion[draw] = communion_value
    return agency, communion


def ipc_bootstrap_person_draws(
    *,
    day_ids: Sequence[int] | np.ndarray,
    draws: np.ndarray,
    target_person: int,
    person_day_offsets: Sequence[int] | np.ndarray,
    person_days: Sequence[int] | np.ndarray,
    person_n: Sequence[int] | np.ndarray,
    person_flags: np.ndarray,
    person_n_total: Sequence[int] | np.ndarray,
    person_flags_total: np.ndarray,
    person_answers_help: Sequence[int] | np.ndarray,
    help_speaker: Sequence[int] | np.ndarray,
    help_child_day: Sequence[int] | np.ndarray,
    help_parent_speaker: Sequence[int] | np.ndarray,
    help_parent_day: Sequence[int] | np.ndarray,
    help_parent_is_help: Sequence[int] | np.ndarray,
    ignore_addressee: Sequence[int] | np.ndarray,
    ignore_addresser: Sequence[int] | np.ndarray,
    ignore_parent_day: Sequence[int] | np.ndarray,
    ignore_addresser_day: Sequence[int] | np.ndarray,
    ignore_reply_offsets: Sequence[int] | np.ndarray,
    ignore_reply_days: Sequence[int] | np.ndarray,
    population: Sequence[int] | np.ndarray,
    use_native: bool | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(agency_draws, communion_draws)`` of shape ``(B,)`` for one person."""
    day_arr = _as_i32(day_ids)
    draw_arr = np.ascontiguousarray(draws, dtype=np.uint32)
    offsets_arr = _as_u32(person_day_offsets)
    person_days_arr = _as_i32(person_days)
    person_n_arr = _as_u32(person_n)
    flags_arr = np.ascontiguousarray(person_flags, dtype=np.uint32)
    if flags_arr.ndim == 2:
        if flags_arr.shape[1] != _IPC_ADDITIVE_FLAGS:
            raise ValueError("person_flags must have shape (n_person_days, 8)")
        flags_arr = np.ascontiguousarray(flags_arr.reshape(-1), dtype=np.uint32)
    elif flags_arr.ndim != 1:
        raise ValueError("person_flags must be 1-D or 2-D")
    n_total_arr = _as_u32(person_n_total)
    flags_total_arr = np.ascontiguousarray(person_flags_total, dtype=np.uint32)
    n_people = int(n_total_arr.size)
    if flags_total_arr.ndim == 2:
        if flags_total_arr.shape != (n_people, _IPC_ADDITIVE_FLAGS):
            raise ValueError("person_flags_total must have shape (n_people, 8)")
        flags_total_arr = np.ascontiguousarray(flags_total_arr.reshape(-1), dtype=np.uint32)
    elif flags_total_arr.ndim != 1:
        raise ValueError("person_flags_total must be 1-D or 2-D")
    answers_arr = _as_u32(person_answers_help)
    help_speaker_arr = _as_u32(help_speaker)
    help_child_arr = _as_i32(help_child_day)
    help_parent_speaker_arr = _as_i32(help_parent_speaker)
    help_parent_day_arr = _as_i32(help_parent_day)
    help_is_help_arr = _as_u8(help_parent_is_help)
    ignore_addressee_arr = _as_u32(ignore_addressee)
    ignore_addresser_arr = _as_u32(ignore_addresser)
    ignore_parent_arr = _as_i32(ignore_parent_day)
    ignore_addresser_day_arr = _as_i32(ignore_addresser_day)
    ignore_reply_offsets_arr = _as_u32(ignore_reply_offsets)
    ignore_reply_days_arr = _as_i32(ignore_reply_days)
    population_arr = _as_u32(population)
    n_target_days = int(day_arr.size)
    _validate_ipc_tables(
        n_people=n_people,
        n_target_days=n_target_days,
        target_person=int(target_person),
        day_ids=day_arr,
        person_day_offsets=offsets_arr,
        person_days=person_days_arr,
        person_n=person_n_arr,
        person_flags=flags_arr,
        person_n_total=n_total_arr,
        person_flags_total=flags_total_arr,
        person_answers_help=answers_arr,
        help_speaker=help_speaker_arr,
        help_child_day=help_child_arr,
        help_parent_speaker=help_parent_speaker_arr,
        help_parent_day=help_parent_day_arr,
        help_parent_is_help=help_is_help_arr,
        ignore_addressee=ignore_addressee_arr,
        ignore_addresser=ignore_addresser_arr,
        ignore_parent_day=ignore_parent_arr,
        ignore_addresser_day=ignore_addresser_day_arr,
        ignore_reply_offsets=ignore_reply_offsets_arr,
        ignore_reply_days=ignore_reply_days_arr,
        population=population_arr,
        draws=draw_arr,
    )
    kwargs = dict(
        n_people=n_people,
        n_target_days=n_target_days,
        target_person=int(target_person),
        day_ids=day_arr,
        person_day_offsets=offsets_arr,
        person_days=person_days_arr,
        person_n=person_n_arr,
        person_flags=flags_arr,
        person_n_total=n_total_arr,
        person_flags_total=flags_total_arr,
        person_answers_help=answers_arr,
        help_speaker=help_speaker_arr,
        help_child_day=help_child_arr,
        help_parent_speaker=help_parent_speaker_arr,
        help_parent_day=help_parent_day_arr,
        help_parent_is_help=help_is_help_arr,
        ignore_addressee=ignore_addressee_arr,
        ignore_addresser=ignore_addresser_arr,
        ignore_parent_day=ignore_parent_arr,
        ignore_addresser_day=ignore_addresser_day_arr,
        ignore_reply_offsets=ignore_reply_offsets_arr,
        ignore_reply_days=ignore_reply_days_arr,
        population=population_arr,
        draws=draw_arr,
    )
    if not _require_native(use_native):
        return _python_ipc_bootstrap_person_draws(**kwargs)

    lib = _load_lib()
    assert lib is not None
    n_draws = int(draw_arr.shape[0])
    out_agency = np.empty(n_draws, dtype=np.float64)
    out_communion = np.empty(n_draws, dtype=np.float64)
    code = lib.hetaira_ipc_bootstrap_axes(
        n_people,
        n_target_days,
        int(target_person),
        _ptr_i32(day_arr),
        _ptr_u32(offsets_arr),
        int(offsets_arr.size),
        _ptr_i32(person_days_arr),
        int(person_days_arr.size),
        _ptr_u32(person_n_arr),
        _ptr_u32(flags_arr),
        int(flags_arr.size),
        _ptr_u32(n_total_arr),
        _ptr_u32(flags_total_arr),
        int(flags_total_arr.size),
        _ptr_u32(answers_arr),
        _ptr_u32(help_speaker_arr),
        int(help_speaker_arr.size),
        _ptr_i32(help_child_arr),
        _ptr_i32(help_parent_speaker_arr),
        _ptr_i32(help_parent_day_arr),
        _ptr_u8(help_is_help_arr),
        _ptr_u32(ignore_addressee_arr),
        int(ignore_addressee_arr.size),
        _ptr_u32(ignore_addresser_arr),
        _ptr_i32(ignore_parent_arr),
        _ptr_i32(ignore_addresser_day_arr),
        _ptr_u32(ignore_reply_offsets_arr),
        int(ignore_reply_offsets_arr.size),
        _ptr_i32(ignore_reply_days_arr),
        int(ignore_reply_days_arr.size),
        _ptr_u32(population_arr),
        int(population_arr.size),
        _ptr_u32(draw_arr.reshape(-1)),
        n_draws,
        _ptr_f64(out_agency),
        _ptr_f64(out_communion),
        n_draws,
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_ipc_bootstrap_axes")
    return out_agency, out_communion


def _sign_normalize(counts: list[int] | np.ndarray) -> np.ndarray:
    total = int(np.sum(counts))
    share = np.zeros(_SIGN_OUTCOMES, dtype=np.float64)
    if total <= 0:
        return share
    for index in range(_SIGN_OUTCOMES):
        share[index] = float(counts[index]) / float(total)
    return share


def _sign_expand_counts(
    days: np.ndarray,
    outcomes: np.ndarray,
    multiplicity: dict[int, int] | None,
    cap: int,
) -> tuple[int, list[int]]:
    expanded = 0
    taken = 0
    counts = [0] * _SIGN_OUTCOMES
    for day, outcome in zip(days.tolist(), outcomes.tolist(), strict=True):
        weight = 1 if multiplicity is None else int(multiplicity.get(int(day), 0))
        for _ in range(weight):
            expanded += 1
            if taken < cap:
                counts[int(outcome)] += 1
                taken += 1
    return expanded, counts


def _python_sign_expected_share_batch(
    *,
    n_people: int,
    n_signs: int,
    first_offsets: np.ndarray,
    first_days: np.ndarray,
    first_outcomes: np.ndarray,
    sign_offsets: np.ndarray,
    sign_days: np.ndarray,
    sign_outcomes: np.ndarray,
    pair_person: np.ndarray,
    pair_sign: np.ndarray,
    day_ids: np.ndarray | None,
    draws: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray | None]:
    def capped_share(
        target: int,
        sign: int,
        others_sign: bool,
        cap: int,
        multiplicity: dict[int, int] | None,
    ) -> np.ndarray:
        pooled = np.zeros(_SIGN_OUTCOMES, dtype=np.float64)
        weight_sum = 0.0
        for person in range(n_people):
            if person == target:
                continue
            if others_sign:
                slot = person * n_signs + sign
                start = int(sign_offsets[slot])
                end = int(sign_offsets[slot + 1])
                days = sign_days[start:end]
                outcomes = sign_outcomes[start:end]
            else:
                start = int(first_offsets[person])
                end = int(first_offsets[person + 1])
                days = first_days[start:end]
                outcomes = first_outcomes[start:end]
            if days.size == 0:
                continue
            expanded, counts = _sign_expand_counts(days, outcomes, multiplicity, cap)
            if expanded <= 0:
                continue
            weight = min(1.0, cap / expanded)
            share = _sign_normalize(counts)
            pooled += weight * share
            weight_sum += weight
        if weight_sum <= 0.0:
            return np.zeros(_SIGN_OUTCOMES, dtype=np.float64)
        return pooled / weight_sum

    def person_share(person: int, multiplicity: dict[int, int] | None) -> np.ndarray:
        start = int(first_offsets[person])
        end = int(first_offsets[person + 1])
        _expanded, counts = _sign_expand_counts(
            first_days[start:end], first_outcomes[start:end], multiplicity, 10**18
        )
        return _sign_normalize(counts)

    def chat_share(sign: int | None, multiplicity: dict[int, int] | None) -> np.ndarray:
        counts = [0] * _SIGN_OUTCOMES
        if sign is None:
            for person in range(n_people):
                start = int(first_offsets[person])
                end = int(first_offsets[person + 1])
                _expanded, part = _sign_expand_counts(
                    first_days[start:end], first_outcomes[start:end], multiplicity, 10**18
                )
                for index in range(_SIGN_OUTCOMES):
                    counts[index] += part[index]
        else:
            for person in range(n_people):
                slot = person * n_signs + sign
                start = int(sign_offsets[slot])
                end = int(sign_offsets[slot + 1])
                _expanded, part = _sign_expand_counts(
                    sign_days[start:end], sign_outcomes[start:end], multiplicity, 10**18
                )
                for index in range(_SIGN_OUTCOMES):
                    counts[index] += part[index]
        return _sign_normalize(counts)

    def expected_one(
        person: int, sign: int, multiplicity: dict[int, int] | None
    ) -> np.ndarray:
        m_k = capped_share(person, sign, True, _SIGN_CAP_OTHERS_SIGN, multiplicity)
        o_k = capped_share(person, sign, False, _SIGN_CAP_OTHERS_ALL, multiplicity)
        b_k = person_share(person, multiplicity)
        raw = np.zeros(_SIGN_OUTCOMES, dtype=np.float64)
        for index in range(_SIGN_OUTCOMES):
            denom = float(o_k[index]) if float(o_k[index]) > 0.0 else _SIGN_DENOM_GUARD
            raw[index] = (float(m_k[index]) / denom) * float(b_k[index])
        total = float(raw.sum())
        if total > 0.0:
            return raw / total
        for candidate in (
            m_k,
            chat_share(sign, multiplicity),
            b_k,
            chat_share(None, multiplicity),
        ):
            mass = float(candidate.sum())
            if mass > 0.0:
                return candidate / mass
        return np.full(_SIGN_OUTCOMES, 1.0 / _SIGN_OUTCOMES, dtype=np.float64)

    n_pairs = int(pair_person.size)
    shares = np.empty((n_pairs, _SIGN_OUTCOMES), dtype=np.float64)
    for pair in range(n_pairs):
        shares[pair] = expected_one(int(pair_person[pair]), int(pair_sign[pair]), None)
    boot: np.ndarray | None = None
    if draws is not None and day_ids is not None and int(draws.shape[0]) > 0:
        n_draws = int(draws.shape[0])
        n_days = int(day_ids.size)
        boot = np.empty((n_draws, n_pairs, _SIGN_OUTCOMES), dtype=np.float64)
        for draw in range(n_draws):
            multiplicity: dict[int, int] = {}
            for picked in draws[draw].tolist():
                day = int(day_ids[int(picked)])
                multiplicity[day] = multiplicity.get(day, 0) + 1
            for pair in range(n_pairs):
                boot[draw, pair] = expected_one(
                    int(pair_person[pair]), int(pair_sign[pair]), multiplicity
                )
        _ = n_days
    return shares, boot


def _validate_sign_tables(
    *,
    n_people: int,
    n_signs: int,
    first_offsets: np.ndarray,
    first_days: np.ndarray,
    first_outcomes: np.ndarray,
    sign_offsets: np.ndarray,
    sign_days: np.ndarray,
    sign_outcomes: np.ndarray,
    pair_person: np.ndarray,
    pair_sign: np.ndarray,
    day_ids: np.ndarray | None,
    draws: np.ndarray | None,
) -> None:
    if int(first_offsets.size) != n_people + 1:
        raise ValueError("first_offsets length must be n_people + 1")
    _validate_csr_offsets(first_offsets, int(first_days.size), name="first_offsets")
    if int(first_outcomes.size) != int(first_days.size):
        raise ValueError("first_outcomes length must match first_days")
    n_slots = n_people * n_signs
    if int(sign_offsets.size) != n_slots + 1:
        raise ValueError("sign_offsets length must be n_people * n_signs + 1")
    _validate_csr_offsets(sign_offsets, int(sign_days.size), name="sign_offsets")
    if int(sign_outcomes.size) != int(sign_days.size):
        raise ValueError("sign_outcomes length must match sign_days")
    if int(pair_person.size) != int(pair_sign.size):
        raise ValueError("pair_person and pair_sign must have the same length")
    if first_outcomes.size and int(first_outcomes.max()) >= _SIGN_OUTCOMES:
        raise ValueError("first-message outcome is out of range")
    if sign_outcomes.size and int(sign_outcomes.max()) >= _SIGN_OUTCOMES:
        raise ValueError("sign-use outcome is out of range")
    if pair_person.size and int(pair_person.max()) >= n_people:
        raise ValueError("pair person is out of range")
    if pair_sign.size and int(pair_sign.max()) >= n_signs:
        raise ValueError("pair sign is out of range")
    if draws is not None:
        if day_ids is None:
            raise ValueError("day_ids are required when bootstrap draws are supplied")
        if draws.ndim != 2 or int(draws.shape[1]) != int(day_ids.size):
            raise ValueError("draws must have shape (B, D)")
        if draws.size and (int(draws.min()) < 0 or int(draws.max()) >= int(day_ids.size)):
            raise ValueError("bootstrap draw index is out of range")


def sign_expected_share_batch(
    *,
    n_people: int,
    n_signs: int,
    first_offsets: Sequence[int] | np.ndarray,
    first_days: Sequence[int] | np.ndarray,
    first_outcomes: Sequence[int] | np.ndarray,
    sign_offsets: Sequence[int] | np.ndarray,
    sign_days: Sequence[int] | np.ndarray,
    sign_outcomes: Sequence[int] | np.ndarray,
    pair_person: Sequence[int] | np.ndarray,
    pair_sign: Sequence[int] | np.ndarray,
    day_ids: Sequence[int] | np.ndarray | None = None,
    draws: np.ndarray | None = None,
    use_native: bool | None = None,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Return FORM-04 ``expected_share_e`` for each ``(person, sign)`` pair.

    Optional ``draws`` of shape ``(B, D)`` are Python PCG64 day indices. When
    present, the second return value is bootstrap shares of shape ``(B, n_pairs, 6)``.
    """
    first_offsets_arr = _as_u32(first_offsets)
    first_days_arr = _as_i32(first_days)
    first_outcomes_arr = _as_u8(first_outcomes)
    sign_offsets_arr = _as_u32(sign_offsets)
    sign_days_arr = _as_i32(sign_days)
    sign_outcomes_arr = _as_u8(sign_outcomes)
    pair_person_arr = _as_u32(pair_person)
    pair_sign_arr = _as_u32(pair_sign)
    day_arr = None if day_ids is None else _as_i32(day_ids)
    draw_arr = None if draws is None else np.ascontiguousarray(draws, dtype=np.uint32)
    _validate_sign_tables(
        n_people=int(n_people),
        n_signs=int(n_signs),
        first_offsets=first_offsets_arr,
        first_days=first_days_arr,
        first_outcomes=first_outcomes_arr,
        sign_offsets=sign_offsets_arr,
        sign_days=sign_days_arr,
        sign_outcomes=sign_outcomes_arr,
        pair_person=pair_person_arr,
        pair_sign=pair_sign_arr,
        day_ids=day_arr,
        draws=draw_arr,
    )
    kwargs = dict(
        n_people=int(n_people),
        n_signs=int(n_signs),
        first_offsets=first_offsets_arr,
        first_days=first_days_arr,
        first_outcomes=first_outcomes_arr,
        sign_offsets=sign_offsets_arr,
        sign_days=sign_days_arr,
        sign_outcomes=sign_outcomes_arr,
        pair_person=pair_person_arr,
        pair_sign=pair_sign_arr,
        day_ids=day_arr,
        draws=draw_arr,
    )
    if not _require_native(use_native):
        return _python_sign_expected_share_batch(**kwargs)

    lib = _load_lib()
    assert lib is not None
    n_pairs = int(pair_person_arr.size)
    out_share = np.empty(n_pairs * _SIGN_OUTCOMES, dtype=np.float64)
    n_draws = 0 if draw_arr is None else int(draw_arr.shape[0])
    n_days = 0 if day_arr is None else int(day_arr.size)
    out_boot = (
        np.empty(0, dtype=np.float64)
        if n_draws == 0
        else np.empty(n_draws * n_pairs * _SIGN_OUTCOMES, dtype=np.float64)
    )
    code = lib.hetaira_sign_expected_share_batch(
        int(n_people),
        int(n_signs),
        _ptr_u32(first_offsets_arr),
        int(first_offsets_arr.size),
        _ptr_i32(first_days_arr),
        _ptr_u8(first_outcomes_arr),
        int(first_days_arr.size),
        _ptr_u32(sign_offsets_arr),
        int(sign_offsets_arr.size),
        _ptr_i32(sign_days_arr),
        _ptr_u8(sign_outcomes_arr),
        int(sign_days_arr.size),
        _ptr_u32(pair_person_arr),
        _ptr_u32(pair_sign_arr),
        n_pairs,
        _ptr_i32(day_arr) if day_arr is not None else ctypes.POINTER(ctypes.c_int32)(),
        n_days,
        _ptr_u32(draw_arr.reshape(-1))
        if draw_arr is not None
        else ctypes.POINTER(ctypes.c_uint32)(),
        n_draws,
        _ptr_f64(out_share),
        int(out_share.size),
        _ptr_f64(out_boot),
        int(out_boot.size),
    )
    if code != HETAIRA_OK:
        _raise_native(code, "hetaira_sign_expected_share_batch")
    shares = out_share.reshape(n_pairs, _SIGN_OUTCOMES)
    boot = None if n_draws == 0 else out_boot.reshape(n_draws, n_pairs, _SIGN_OUTCOMES)
    return shares, boot
