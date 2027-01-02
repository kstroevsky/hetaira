# hetaira_native

Optional zero-dependency Rust accelerator for Hetaira hot kernels. The crate is a
pure-`std` `cdylib`: no `pyo3`, no `maturin`, and no crates.io downloads.

## Build

From the repository root, with a local `rustc` / `cargo` toolchain:

```bash
cargo build --release --manifest-path rust/hetaira_native/Cargo.toml
cargo test --manifest-path rust/hetaira_native/Cargo.toml
```

The shared library lands in `rust/hetaira_native/target/release/`:

- macOS: `libhetaira_native.dylib`
- Linux: `libhetaira_native.so`
- Windows: `hetaira_native.dll`

Override the search path with `HETAIRA_NATIVE_LIB_PATH`. Force the pure-Python
fallback with `HETAIRA_DISABLE_NATIVE=1`.

## Unicode boundary contract

Python and Rust ship different Unicode tables (`unicodedata` vs any Rust
normalization crate). Hetaira therefore **never normalizes inside Rust**.

1. Python runs `unicodedata.normalize("NFC", text)` first.
2. Python encodes the NFC string as UTF-8.
3. Rust validates UTF-8 and maps bytes → Unicode scalar values → UTF-16 code
   units in one linear pass.

`backend/src/prometheus_observatory/shared_rules/native_accel.py` exposes
`unicode_contract_info()` with `normalization="NFC_IN_PYTHON_ONLY"`. Literal
Russian `е` and `ё` stay distinct. Supplementary-plane scalars such as `😀`
(U+1F600) occupy two UTF-16 units.

Word spans use one explicit, Unicode-version-independent predicate
`is_hetaira_word_char(cp)` in both Rust and Python. A codepoint is a word
character only when it falls in:

- ASCII digits `0x30..=0x39`
- ASCII letters `0x41..=0x5A`, `0x61..=0x7A`
- Latin-1/Extended letters `0x00C0..=0x00D6`, `0x00D8..=0x00F6`, `0x00F8..=0x024F`
- Cyrillic letters `0x0400..=0x0481`, `0x048A..=0x052F`, `0xA640..=0xA66D`,
  `0xA680..=0xA69D`

Combining marks such as U+0345, Cyrillic titlo marks `0x0483..=0x0489`, and
presentation forms such as U+FB2C are excluded. This keeps native and fallback
scans identical even when Python and Rust ship different Unicode tables.

## Fallback guarantee

If the shared library is missing, fails to load, or `HETAIRA_DISABLE_NATIVE=1`,
`native_accel.py` uses exact pure-Python / NumPy implementations of the same
kernels. `pip install -e 'backend[dev]'` and CI stay green without a Rust
toolchain. `ctypes.CDLL` releases the GIL; NumPy `float64` / `uint32` buffers
are passed zero-copy.

Kernels:

1. `hetaira_utf8_offset_luts` + `hetaira_scan_word_spans_utf8`
2. `hetaira_hawkes_exp_loglik`
3. `hetaira_directed_triads_csr` (`indptr_len` and `indices_len` are explicit;
   mismatches return `HETAIRA_ERR_BOUNDS`)
4. `hetaira_lsm_shuffle_exceed` (`shuffle_mean >= observed_mean`, matching `tone/lsm.py`)
5. `hetaira_lsm_shuffle_stats` (same LSM pass, writes every shuffle mean **and**
   the exceed count so `tone/lsm.py` skips a second 200-shuffle Python score)
6. `hetaira_if_then_perm_exceed` (`|perm_diff| >= |obs_diff|`)
7. `hetaira_ipc_bootstrap_axes` (day-block IPC bootstrap for one person; draws
   are Python PCG64 indices of shape `(B, D)`)
8. `hetaira_sign_expected_share_batch` (FORM-04 `expected_share_e` for
   `(sender, sign)` pairs, optional day-block bootstrap from Python draws)

Untrusted pointers, lengths, UTF-8, CSR indices, and permutations return
explicit integer error codes. Panics are caught at the FFI boundary. Every
pointer argument has an explicit length; products use `checked_mul` and must
fit in `isize::MAX`. Worker panics become `HETAIRA_ERR_INTERNAL`.

## Measured microbenchmarks

Machine: Apple M1 Max, macOS, CPython 3.13.1, NumPy 2.5.3, `rustc 1.84.0`
release `cdylib`.
Times are median wall-clock seconds for the Python adapter (`use_native=False`
vs `use_native=True`), including adapter validation.

| Kernel | Pure Python / NumPy | Rust `cdylib` | Speedup |
| --- | ---: | ---: | ---: |
| 100k messages UTF-8→cp→UTF-16 LUT + word spans | 1.410405 s | 1.672029 s | 0.84× |
| 100k events Hawkes O(N) log-likelihood | 0.027933 s | 0.001232 s | 22.67× |
| Directed triads, 500 nodes / 10k edges | 0.024446 s | 0.001699 s | 14.39× |
| LSM 200 shuffles × 5,000 pairs (`lsm_shuffle_stats`) | 1.626208 s | 0.035249 s | 46.13× |
| LSM 200 shuffles × 64,000 pairs (`lsm_shuffle_stats`) | 20.336798 s | 0.410215 s | 49.58× |
| `tone/lsm.py` 200 shuffles × 50,000 pairs | 10.658639 s | 0.509661 s | 20.91× |
| If-then 20,000 day-permutations × 365 days | 0.434974 s | 0.217407 s | 2.00× |
| IPC bootstrap, 200 draws, 8 people × 20 days | 0.036921 s | 0.000299 s | 123.48× |
| FORM-04 expected share, 24 `(person, sign)` pairs | 0.012501 s | 0.000207 s | 60.39× |

The Unicode scan stays slower through `ctypes` on this corpus because each short
message still pays two Python→C calls plus NFC. The numeric kernels repay a
native boundary: Hawkes, triads, LSM shuffles, if-then permutations, IPC
bootstrap, and FORM-04 expected share. After `lsm_shuffle_stats`, `tone/lsm.py`
no longer recomputes the 200 shuffle means in Python, so the 50k-pair helper is
about 21× faster than `HETAIRA_DISABLE_NATIVE=1`. Keep the Unicode kernels
available for exact offset proofs and for callers that already batch work; do
not treat a per-message `ctypes` hop as an automatic win.
