//! Optional zero-dependency Hetaira native kernels.
//!
//! All public entry points are `extern "C"` and never panic across the FFI
//! boundary. Untrusted pointers, lengths, UTF-8, and indices are validated and
//! reported as explicit integer error codes.

#![allow(clippy::missing_safety_doc)]

use std::collections::HashSet;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;
use std::thread;

/// Success.
pub const HETAIRA_OK: i32 = 0;
/// A required pointer was null.
pub const HETAIRA_ERR_NULL: i32 = 1;
/// Input bytes were not valid UTF-8.
pub const HETAIRA_ERR_UTF8: i32 = 2;
/// A length, capacity, or CSR bound was invalid.
pub const HETAIRA_ERR_BOUNDS: i32 = 3;
/// A numeric parameter was outside its allowed domain.
pub const HETAIRA_ERR_PARAM: i32 = 4;
/// Timestamps were not finite and monotonically non-decreasing.
pub const HETAIRA_ERR_MONOTONIC: i32 = 5;
/// An output buffer was too small.
pub const HETAIRA_ERR_CAPACITY: i32 = 6;
/// An index was out of range or a permutation was invalid.
pub const HETAIRA_ERR_INDEX: i32 = 7;
/// An unexpected panic was caught at the FFI boundary.
pub const HETAIRA_ERR_INTERNAL: i32 = 8;

const LSM_CLASSES: usize = 7;
const TRIAD_PARALLEL_NODES: usize = 256;
const SHUFFLE_PARALLEL_DRAWS: usize = 8;
const PERM_PARALLEL_DRAWS: usize = 64;
const IPC_ADDITIVE_FLAGS: usize = 8;
const IPC_POP_MIN: usize = 8;
const SIGN_OUTCOMES: usize = 6;
const SIGN_CAP_OTHERS_SIGN: usize = 50;
const SIGN_CAP_OTHERS_ALL: usize = 500;
const SIGN_DENOM_GUARD: f64 = 1e-9;
const IPC_PARALLEL_DRAWS: usize = 8;
const SIGN_PARALLEL_PAIRS: usize = 4;
const SIGN_PARALLEL_DRAWS: usize = 2;

fn ffi_guard<F>(f: F) -> i32
where
    F: FnOnce() -> i32,
{
    match catch_unwind(AssertUnwindSafe(f)) {
        Ok(code) => code,
        Err(_) => HETAIRA_ERR_INTERNAL,
    }
}

fn require_ptr<T>(ptr: *const T, len: usize) -> Result<(), i32> {
    if len == 0 {
        Ok(())
    } else if ptr.is_null() {
        Err(HETAIRA_ERR_NULL)
    } else {
        Ok(())
    }
}

fn require_mut_ptr<T>(ptr: *mut T, len: usize) -> Result<(), i32> {
    if len == 0 {
        Ok(())
    } else if ptr.is_null() {
        Err(HETAIRA_ERR_NULL)
    } else {
        Ok(())
    }
}

fn checked_slice_bytes<T>(len: usize) -> Result<(), i32> {
    match len.checked_mul(std::mem::size_of::<T>()) {
        Some(bytes) if bytes <= isize::MAX as usize => Ok(()),
        _ => Err(HETAIRA_ERR_BOUNDS),
    }
}

fn checked_mul(left: usize, right: usize) -> Result<usize, i32> {
    left.checked_mul(right).ok_or(HETAIRA_ERR_BOUNDS)
}

fn checked_add(left: usize, right: usize) -> Result<usize, i32> {
    left.checked_add(right).ok_or(HETAIRA_ERR_BOUNDS)
}

unsafe fn slice_from<'a, T>(ptr: *const T, len: usize) -> Result<&'a [T], i32> {
    if len == 0 {
        return Ok(&[]);
    }
    checked_slice_bytes::<T>(len)?;
    require_ptr(ptr, len)?;
    Ok(slice::from_raw_parts(ptr, len))
}

unsafe fn slice_from_mut<'a, T>(ptr: *mut T, len: usize) -> Result<&'a mut [T], i32> {
    if len == 0 {
        return Ok(&mut []);
    }
    checked_slice_bytes::<T>(len)?;
    require_mut_ptr(ptr, len)?;
    Ok(slice::from_raw_parts_mut(ptr, len))
}

/// Unicode-version-independent Hetaira word character.
///
/// ASCII digits/letters, Latin-1/Extended letters, and Cyrillic letters.
/// Combining marks such as U+0345 and presentation forms such as U+FB2C are excluded.
pub fn is_hetaira_word_char(cp: u32) -> bool {
    matches!(
        cp,
        0x30..=0x39
            | 0x41..=0x5A
            | 0x61..=0x7A
            | 0x00C0..=0x00D6
            | 0x00D8..=0x00F6
            | 0x00F8..=0x024F
            | 0x0400..=0x0481
            | 0x048A..=0x052F
            | 0xA640..=0xA66D
            | 0xA680..=0xA69D
    )
}

fn utf16_units(ch: char) -> u32 {
    if (ch as u32) > 0xFFFF {
        2
    } else {
        1
    }
}

fn worker_count(work_items: usize) -> usize {
    let available = thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(1);
    available.min(work_items.max(1)).max(1)
}

fn decode_nfc_utf8<'a>(utf8: *const u8, utf8_len: usize) -> Result<&'a str, i32> {
    let bytes = unsafe { slice_from(utf8, utf8_len)? };
    std::str::from_utf8(bytes).map_err(|_| HETAIRA_ERR_UTF8)
}

fn fill_offset_luts(text: &str, utf16_at_cp: Option<&mut [u32]>) -> Result<(u32, u32), i32> {
    let cp_count = text.chars().count();
    let cp_count_u32 = u32::try_from(cp_count).map_err(|_| HETAIRA_ERR_BOUNDS)?;
    if let Some(lut) = utf16_at_cp.as_ref() {
        if lut.len() < cp_count + 1 {
            return Err(HETAIRA_ERR_CAPACITY);
        }
    }
    let mut utf16_len = 0u32;
    if let Some(lut) = utf16_at_cp {
        lut[0] = 0;
        for (index, ch) in text.chars().enumerate() {
            utf16_len = utf16_len
                .checked_add(utf16_units(ch))
                .ok_or(HETAIRA_ERR_BOUNDS)?;
            lut[index + 1] = utf16_len;
        }
        Ok((cp_count_u32, utf16_len))
    } else {
        for ch in text.chars() {
            utf16_len = utf16_len
                .checked_add(utf16_units(ch))
                .ok_or(HETAIRA_ERR_BOUNDS)?;
        }
        Ok((cp_count_u32, utf16_len))
    }
}

/// Compute codepoint/UTF-16 lengths and an optional `utf16_at_cp[0..=cp_count]` LUT.
///
/// `utf16_at_cp` may be null when `utf16_at_cp_cap == 0`. Input must already be NFC UTF-8.
#[no_mangle]
pub extern "C" fn hetaira_utf8_offset_luts(
    utf8: *const u8,
    utf8_len: usize,
    out_cp_count: *mut u32,
    out_utf16_len: *mut u32,
    utf16_at_cp: *mut u32,
    utf16_at_cp_cap: usize,
) -> i32 {
    ffi_guard(|| {
        if out_cp_count.is_null() || out_utf16_len.is_null() {
            return HETAIRA_ERR_NULL;
        }
        let text = match decode_nfc_utf8(utf8, utf8_len) {
            Ok(text) => text,
            Err(code) => return code,
        };
        let lut = if utf16_at_cp_cap == 0 {
            None
        } else {
            match unsafe { slice_from_mut(utf16_at_cp, utf16_at_cp_cap) } {
                Ok(slice) => Some(slice),
                Err(code) => return code,
            }
        };
        match fill_offset_luts(text, lut) {
            Ok((cp_count, utf16_len)) => {
                unsafe {
                    *out_cp_count = cp_count;
                    *out_utf16_len = utf16_len;
                }
                HETAIRA_OK
            }
            Err(code) => code,
        }
    })
}

fn collect_word_spans(text: &str) -> Result<Vec<(u32, u32, u32, u32)>, i32> {
    let mut spans = Vec::new();
    let mut cp_index = 0u32;
    let mut utf16_index = 0u32;
    let mut run_start_cp: Option<u32> = None;
    let mut run_start_utf16 = 0u32;

    for ch in text.chars() {
        if is_hetaira_word_char(ch as u32) {
            if run_start_cp.is_none() {
                run_start_cp = Some(cp_index);
                run_start_utf16 = utf16_index;
            }
        } else if let Some(start_cp) = run_start_cp.take() {
            spans.push((start_cp, cp_index, run_start_utf16, utf16_index));
        }
        cp_index = cp_index.checked_add(1).ok_or(HETAIRA_ERR_BOUNDS)?;
        utf16_index = utf16_index
            .checked_add(utf16_units(ch))
            .ok_or(HETAIRA_ERR_BOUNDS)?;
    }
    if let Some(start_cp) = run_start_cp {
        spans.push((start_cp, cp_index, run_start_utf16, utf16_index));
    }
    Ok(spans)
}

/// Scan alphanumeric word spans on already-NFC UTF-8.
///
/// `out_spans` is packed as `[start_cp, end_cp, start_utf16, end_utf16] * span_cap`.
/// When `span_cap == 0`, `out_spans` may be null and only `out_span_count` is written.
#[no_mangle]
pub extern "C" fn hetaira_scan_word_spans_utf8(
    utf8: *const u8,
    utf8_len: usize,
    out_spans: *mut u32,
    span_cap: usize,
    out_span_count: *mut usize,
) -> i32 {
    ffi_guard(|| {
        if out_span_count.is_null() {
            return HETAIRA_ERR_NULL;
        }
        let text = match decode_nfc_utf8(utf8, utf8_len) {
            Ok(text) => text,
            Err(code) => return code,
        };
        let spans = match collect_word_spans(text) {
            Ok(spans) => spans,
            Err(code) => return code,
        };
        unsafe {
            *out_span_count = spans.len();
        }
        if span_cap == 0 {
            return HETAIRA_OK;
        }
        if spans.len() > span_cap {
            return HETAIRA_ERR_CAPACITY;
        }
        let packed_len = match span_cap.checked_mul(4) {
            Some(len) => len,
            None => return HETAIRA_ERR_BOUNDS,
        };
        let out = match unsafe { slice_from_mut(out_spans, packed_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        for (index, span) in spans.iter().enumerate() {
            let base = index * 4;
            out[base] = span.0;
            out[base + 1] = span.1;
            out[base + 2] = span.2;
            out[base + 3] = span.3;
        }
        HETAIRA_OK
    })
}

fn hawkes_exp_loglik_inner(
    times: &[f64],
    mu: f64,
    alpha: f64,
    beta: f64,
    horizon: f64,
    mut lambda_out: Option<&mut [f64]>,
) -> Result<f64, i32> {
    if !(mu.is_finite() && mu > 0.0) {
        return Err(HETAIRA_ERR_PARAM);
    }
    if !(alpha.is_finite() && alpha >= 0.0) {
        return Err(HETAIRA_ERR_PARAM);
    }
    if !(beta.is_finite() && beta > 0.0) {
        return Err(HETAIRA_ERR_PARAM);
    }
    if !(horizon.is_finite() && horizon >= 0.0) {
        return Err(HETAIRA_ERR_PARAM);
    }
    if let Some(out) = lambda_out.as_ref() {
        if out.len() < times.len() {
            return Err(HETAIRA_ERR_CAPACITY);
        }
    }
    if let Some(&last) = times.last() {
        if !(last.is_finite() && horizon >= last) {
            return Err(HETAIRA_ERR_PARAM);
        }
    }

    let mut prev = 0.0;
    let mut excitation = 0.0;
    let mut loglik = 0.0;
    let mut compensator_events = 0.0;

    for (index, &time) in times.iter().enumerate() {
        if !time.is_finite() {
            return Err(HETAIRA_ERR_MONOTONIC);
        }
        if index == 0 {
            if time < 0.0 {
                return Err(HETAIRA_ERR_MONOTONIC);
            }
            excitation = 0.0;
        } else {
            if time < prev {
                return Err(HETAIRA_ERR_MONOTONIC);
            }
            excitation = (-beta * (time - prev)).exp() * (1.0 + excitation);
        }
        let intensity = mu + alpha * excitation;
        if !(intensity.is_finite() && intensity > 0.0) {
            return Err(HETAIRA_ERR_PARAM);
        }
        loglik += intensity.ln();
        if let Some(out) = lambda_out.as_mut() {
            out[index] = intensity;
        }
        compensator_events += 1.0 - (-beta * (horizon - time)).exp();
        prev = time;
    }

    loglik -= mu * horizon + (alpha / beta) * compensator_events;
    if !loglik.is_finite() {
        return Err(HETAIRA_ERR_PARAM);
    }
    Ok(loglik)
}

/// Exact O(N) exponential-kernel Hawkes log-likelihood.
///
/// `out_lambda` may be null when per-event intensities are not requested.
#[no_mangle]
pub extern "C" fn hetaira_hawkes_exp_loglik(
    times: *const f64,
    n: usize,
    mu: f64,
    alpha: f64,
    beta: f64,
    horizon: f64,
    out_loglik: *mut f64,
    out_lambda: *mut f64,
) -> i32 {
    ffi_guard(|| {
        if out_loglik.is_null() {
            return HETAIRA_ERR_NULL;
        }
        let times = match unsafe { slice_from(times, n) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let lambda = if out_lambda.is_null() {
            None
        } else {
            match unsafe { slice_from_mut(out_lambda, n) } {
                Ok(slice) => Some(slice),
                Err(code) => return code,
            }
        };
        match hawkes_exp_loglik_inner(times, mu, alpha, beta, horizon, lambda) {
            Ok(loglik) => {
                unsafe {
                    *out_loglik = loglik;
                }
                HETAIRA_OK
            }
            Err(code) => code,
        }
    })
}

#[derive(Debug)]
struct DirectedGraph {
    adj: Vec<Vec<u32>>,
    edges: HashSet<(u32, u32)>,
}

fn build_directed_graph(
    indptr: &[u32],
    indices: &[u32],
    n_nodes: usize,
) -> Result<DirectedGraph, i32> {
    if indptr.len() != checked_add(n_nodes, 1)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if n_nodes > u32::MAX as usize {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if indptr[0] != 0 {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let n_edges = *indptr.last().unwrap_or(&0) as usize;
    if n_edges != indices.len() {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let mut adj = vec![Vec::new(); n_nodes];
    let mut edges = HashSet::with_capacity(n_edges);
    for node in 0..n_nodes {
        let start = indptr[node] as usize;
        let end = indptr[node + 1] as usize;
        if start > end || end > indices.len() {
            return Err(HETAIRA_ERR_BOUNDS);
        }
        for &target in &indices[start..end] {
            let target_ix = target as usize;
            if target_ix >= n_nodes {
                return Err(HETAIRA_ERR_INDEX);
            }
            if target_ix == node {
                continue;
            }
            let node_u32 = u32::try_from(node).map_err(|_| HETAIRA_ERR_BOUNDS)?;
            if edges.insert((node_u32, target)) {
                adj[node].push(target);
            }
        }
    }
    Ok(DirectedGraph { adj, edges })
}

fn count_triads_range(graph: &DirectedGraph, start: usize, end: usize) -> (u64, u64) {
    let mut transitive = 0u64;
    let mut cyclic = 0u64;
    for source in start..end {
        for &mid in &graph.adj[source] {
            for &target in &graph.adj[mid as usize] {
                if target as usize == source || target == mid {
                    continue;
                }
                if graph.edges.contains(&(source as u32, target)) {
                    transitive += 1;
                }
                if graph.edges.contains(&(target, source as u32)) {
                    cyclic += 1;
                }
            }
        }
    }
    (transitive, cyclic)
}

fn directed_triads_inner(graph: &DirectedGraph) -> Result<(u64, u64), i32> {
    let n_nodes = graph.adj.len();
    if n_nodes < TRIAD_PARALLEL_NODES {
        return Ok(count_triads_range(graph, 0, n_nodes));
    }
    let threads = worker_count(n_nodes);
    if threads <= 1 {
        return Ok(count_triads_range(graph, 0, n_nodes));
    }
    let chunk = n_nodes.div_ceil(threads);
    thread::scope(|scope| {
        let mut handles = Vec::with_capacity(threads);
        for thread_index in 0..threads {
            let start = thread_index * chunk;
            if start >= n_nodes {
                break;
            }
            let end = (start + chunk).min(n_nodes);
            handles.push(scope.spawn(move || count_triads_range(graph, start, end)));
        }
        let mut transitive = 0u64;
        let mut cyclic = 0u64;
        for handle in handles {
            match handle.join() {
                Ok((part_transitive, part_cyclic)) => {
                    transitive += part_transitive;
                    cyclic += part_cyclic;
                }
                Err(_) => return Err(HETAIRA_ERR_INTERNAL),
            }
        }
        Ok((transitive, cyclic))
    })
}

/// Exact directed transitive and cyclic triad counts over CSR adjacency.
#[no_mangle]
pub extern "C" fn hetaira_directed_triads_csr(
    indptr: *const u32,
    indptr_len: usize,
    indices: *const u32,
    indices_len: usize,
    n_nodes: usize,
    out_transitive: *mut u64,
    out_cyclic: *mut u64,
) -> i32 {
    ffi_guard(|| {
        if out_transitive.is_null() || out_cyclic.is_null() {
            return HETAIRA_ERR_NULL;
        }
        let expected_indptr_len = match checked_add(n_nodes, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if indptr_len != expected_indptr_len {
            return HETAIRA_ERR_BOUNDS;
        }
        let indptr = match unsafe { slice_from(indptr, indptr_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        if indptr.is_empty() {
            return HETAIRA_ERR_BOUNDS;
        }
        if indptr[n_nodes] as usize != indices_len {
            return HETAIRA_ERR_BOUNDS;
        }
        let indices = match unsafe { slice_from(indices, indices_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let graph = match build_directed_graph(indptr, indices, n_nodes) {
            Ok(graph) => graph,
            Err(code) => return code,
        };
        let (transitive, cyclic) = match directed_triads_inner(&graph) {
            Ok(counts) => counts,
            Err(code) => return code,
        };
        unsafe {
            *out_transitive = transitive;
            *out_cyclic = cyclic;
        }
        HETAIRA_OK
    })
}

fn lsm_pair(left: &[f64], right: &[f64], epsilon: f64) -> f64 {
    let mut acc = 0.0;
    for class in 0..LSM_CLASSES {
        let p_c = left[class];
        let r_c = right[class];
        acc += (p_c - r_c).abs() / (p_c + r_c + epsilon);
    }
    1.0 - (acc / LSM_CLASSES as f64)
}

fn validate_lsm_inputs(
    rates: &[f64],
    n_messages: usize,
    parent_ids: &[u32],
    reply_ids: &[u32],
    day_offsets: &[u32],
    n_days: usize,
    n_pairs: usize,
    perms: &[u32],
    n_shuffles: usize,
    observed_mean: f64,
    epsilon: f64,
) -> Result<(), i32> {
    if rates.len() != checked_mul(n_messages, LSM_CLASSES)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if parent_ids.len() != n_pairs || reply_ids.len() != n_pairs {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if day_offsets.len() != checked_add(n_days, 1)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if perms.len() != checked_mul(n_shuffles, n_pairs)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if !(observed_mean.is_finite() && epsilon.is_finite() && epsilon > 0.0) {
        return Err(HETAIRA_ERR_PARAM);
    }
    if day_offsets[0] != 0 || day_offsets[n_days] as usize != n_pairs {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    for window in day_offsets.windows(2) {
        if window[0] > window[1] {
            return Err(HETAIRA_ERR_BOUNDS);
        }
    }
    for &message_id in parent_ids.iter().chain(reply_ids.iter()) {
        if (message_id as usize) >= n_messages {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for rate in rates {
        if !rate.is_finite() {
            return Err(HETAIRA_ERR_PARAM);
        }
    }
    for shuffle in 0..n_shuffles {
        let row = &perms[shuffle * n_pairs..(shuffle + 1) * n_pairs];
        for day in 0..n_days {
            let start = day_offsets[day] as usize;
            let end = day_offsets[day + 1] as usize;
            let mut seen = vec![false; end - start];
            for &mapped in &row[start..end] {
                let mapped_ix = mapped as usize;
                if mapped_ix < start || mapped_ix >= end {
                    return Err(HETAIRA_ERR_INDEX);
                }
                let local = mapped_ix - start;
                if seen[local] {
                    return Err(HETAIRA_ERR_INDEX);
                }
                seen[local] = true;
            }
        }
    }
    Ok(())
}

fn lsm_shuffle_mean(
    rates: &[f64],
    parent_ids: &[u32],
    reply_ids: &[u32],
    perm_row: &[u32],
    epsilon: f64,
) -> f64 {
    if parent_ids.is_empty() {
        return 0.0;
    }
    let mut total = 0.0;
    for pair in 0..parent_ids.len() {
        let parent = parent_ids[pair] as usize;
        let reply = reply_ids[perm_row[pair] as usize] as usize;
        let left = &rates[parent * LSM_CLASSES..(parent + 1) * LSM_CLASSES];
        let right = &rates[reply * LSM_CLASSES..(reply + 1) * LSM_CLASSES];
        total += lsm_pair(left, right, epsilon);
    }
    total / parent_ids.len() as f64
}

fn lsm_exceed_range(
    rates: &[f64],
    parent_ids: &[u32],
    reply_ids: &[u32],
    perms: &[u32],
    n_pairs: usize,
    start: usize,
    end: usize,
    observed_mean: f64,
    epsilon: f64,
) -> u64 {
    let mut exceed = 0u64;
    for shuffle in start..end {
        let row = &perms[shuffle * n_pairs..(shuffle + 1) * n_pairs];
        let shuffle_mean = lsm_shuffle_mean(rates, parent_ids, reply_ids, row, epsilon);
        if shuffle_mean >= observed_mean {
            exceed += 1;
        }
    }
    exceed
}

/// Count LSM day-shuffle draws whose mean is `>= observed_mean` (`tone/lsm.py`).
#[no_mangle]
pub extern "C" fn hetaira_lsm_shuffle_exceed(
    rates: *const f64,
    n_messages: usize,
    parent_ids: *const u32,
    reply_ids: *const u32,
    day_offsets: *const u32,
    n_days: usize,
    n_pairs: usize,
    perms: *const u32,
    n_shuffles: usize,
    observed_mean: f64,
    epsilon: f64,
    out_exceed: *mut u64,
) -> i32 {
    ffi_guard(|| {
        if out_exceed.is_null() {
            return HETAIRA_ERR_NULL;
        }
        let rates_len = match checked_mul(n_messages, LSM_CLASSES) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let offsets_len = match checked_add(n_days, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let perms_len = match checked_mul(n_shuffles, n_pairs) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let rates = match unsafe { slice_from(rates, rates_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let parent_ids = match unsafe { slice_from(parent_ids, n_pairs) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let reply_ids = match unsafe { slice_from(reply_ids, n_pairs) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let day_offsets = match unsafe { slice_from(day_offsets, offsets_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let perms = match unsafe { slice_from(perms, perms_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        if let Err(code) = validate_lsm_inputs(
            rates,
            n_messages,
            parent_ids,
            reply_ids,
            day_offsets,
            n_days,
            n_pairs,
            perms,
            n_shuffles,
            observed_mean,
            epsilon,
        ) {
            return code;
        }
        let exceed = if n_shuffles < SHUFFLE_PARALLEL_DRAWS {
            Ok(lsm_exceed_range(
                rates,
                parent_ids,
                reply_ids,
                perms,
                n_pairs,
                0,
                n_shuffles,
                observed_mean,
                epsilon,
            ))
        } else {
            let threads = worker_count(n_shuffles);
            if threads <= 1 {
                Ok(lsm_exceed_range(
                    rates,
                    parent_ids,
                    reply_ids,
                    perms,
                    n_pairs,
                    0,
                    n_shuffles,
                    observed_mean,
                    epsilon,
                ))
            } else {
                let chunk = n_shuffles.div_ceil(threads);
                thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(threads);
                    for thread_index in 0..threads {
                        let start = thread_index * chunk;
                        if start >= n_shuffles {
                            break;
                        }
                        let end = (start + chunk).min(n_shuffles);
                        handles.push(scope.spawn(move || {
                            lsm_exceed_range(
                                rates,
                                parent_ids,
                                reply_ids,
                                perms,
                                n_pairs,
                                start,
                                end,
                                observed_mean,
                                epsilon,
                            )
                        }));
                    }
                    let mut total = 0u64;
                    for handle in handles {
                        match handle.join() {
                            Ok(count) => total += count,
                            Err(_) => return Err(HETAIRA_ERR_INTERNAL),
                        }
                    }
                    Ok(total)
                })
            }
        };
        let exceed = match exceed {
            Ok(count) => count,
            Err(code) => return code,
        };
        unsafe {
            *out_exceed = exceed;
        }
        HETAIRA_OK
    })
}

fn lsm_stats_range(
    rates: &[f64],
    parent_ids: &[u32],
    reply_ids: &[u32],
    perms: &[u32],
    n_pairs: usize,
    start: usize,
    end: usize,
    observed_mean: f64,
    epsilon: f64,
    out_means: &mut [f64],
) -> u64 {
    let mut exceed = 0u64;
    for shuffle in start..end {
        let row = &perms[shuffle * n_pairs..(shuffle + 1) * n_pairs];
        let shuffle_mean = lsm_shuffle_mean(rates, parent_ids, reply_ids, row, epsilon);
        out_means[shuffle - start] = shuffle_mean;
        if shuffle_mean >= observed_mean {
            exceed += 1;
        }
    }
    exceed
}

/// One multi-core pass: write every shuffle mean and the exceed count.
#[no_mangle]
pub extern "C" fn hetaira_lsm_shuffle_stats(
    rates: *const f64,
    n_messages: usize,
    parent_ids: *const u32,
    reply_ids: *const u32,
    day_offsets: *const u32,
    n_days: usize,
    n_pairs: usize,
    perms: *const u32,
    n_shuffles: usize,
    observed_mean: f64,
    epsilon: f64,
    out_means: *mut f64,
    out_means_len: usize,
    out_exceed: *mut u64,
) -> i32 {
    ffi_guard(|| {
        if out_exceed.is_null() {
            return HETAIRA_ERR_NULL;
        }
        if out_means_len != n_shuffles {
            return HETAIRA_ERR_BOUNDS;
        }
        let rates_len = match checked_mul(n_messages, LSM_CLASSES) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let offsets_len = match checked_add(n_days, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let perms_len = match checked_mul(n_shuffles, n_pairs) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let rates = match unsafe { slice_from(rates, rates_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let parent_ids = match unsafe { slice_from(parent_ids, n_pairs) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let reply_ids = match unsafe { slice_from(reply_ids, n_pairs) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let day_offsets = match unsafe { slice_from(day_offsets, offsets_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let perms = match unsafe { slice_from(perms, perms_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let out_means = match unsafe { slice_from_mut(out_means, out_means_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        if let Err(code) = validate_lsm_inputs(
            rates,
            n_messages,
            parent_ids,
            reply_ids,
            day_offsets,
            n_days,
            n_pairs,
            perms,
            n_shuffles,
            observed_mean,
            epsilon,
        ) {
            return code;
        }
        let exceed = if n_shuffles < SHUFFLE_PARALLEL_DRAWS {
            lsm_stats_range(
                rates,
                parent_ids,
                reply_ids,
                perms,
                n_pairs,
                0,
                n_shuffles,
                observed_mean,
                epsilon,
                out_means,
            )
        } else {
            let threads = worker_count(n_shuffles);
            if threads <= 1 {
                lsm_stats_range(
                    rates,
                    parent_ids,
                    reply_ids,
                    perms,
                    n_pairs,
                    0,
                    n_shuffles,
                    observed_mean,
                    epsilon,
                    out_means,
                )
            } else {
                let chunk = n_shuffles.div_ceil(threads);
                let joined = thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(threads);
                    let mut remaining = &mut out_means[..];
                    for thread_index in 0..threads {
                        let start = thread_index * chunk;
                        if start >= n_shuffles {
                            break;
                        }
                        let end = (start + chunk).min(n_shuffles);
                        let width = end - start;
                        let (head, tail) = remaining.split_at_mut(width);
                        remaining = tail;
                        handles.push(scope.spawn(move || {
                            lsm_stats_range(
                                rates,
                                parent_ids,
                                reply_ids,
                                perms,
                                n_pairs,
                                start,
                                end,
                                observed_mean,
                                epsilon,
                                head,
                            )
                        }));
                    }
                    let mut total = 0u64;
                    for handle in handles {
                        match handle.join() {
                            Ok(count) => total += count,
                            Err(_) => return Err(HETAIRA_ERR_INTERNAL),
                        }
                    }
                    Ok(total)
                });
                match joined {
                    Ok(count) => count,
                    Err(code) => return code,
                }
            }
        };
        unsafe {
            *out_exceed = exceed;
        }
        HETAIRA_OK
    })
}

fn weighted_mean(values: &[f64], weights: &[f64], indices: &[u32]) -> Result<f64, i32> {
    let mut weighted = 0.0;
    let mut weight_sum = 0.0;
    for &index in indices {
        let ix = index as usize;
        if ix >= values.len() {
            return Err(HETAIRA_ERR_INDEX);
        }
        let weight = weights[ix];
        let value = values[ix];
        if !(weight.is_finite() && value.is_finite() && weight >= 0.0) {
            return Err(HETAIRA_ERR_PARAM);
        }
        weighted += weight * value;
        weight_sum += weight;
    }
    if weight_sum <= 0.0 {
        return Err(HETAIRA_ERR_PARAM);
    }
    Ok(weighted / weight_sum)
}

fn identity_indices(n_days: usize) -> Result<Vec<u32>, i32> {
    let n_days_u32 = u32::try_from(n_days).map_err(|_| HETAIRA_ERR_BOUNDS)?;
    Ok((0..n_days_u32).collect())
}

fn perm_is_valid(row: &[u32], n_days: usize) -> bool {
    if row.len() != n_days {
        return false;
    }
    let mut seen = vec![false; n_days];
    for &index in row {
        let ix = index as usize;
        if ix >= n_days || seen[ix] {
            return false;
        }
        seen[ix] = true;
    }
    true
}

fn day_diff(
    values: &[f64],
    weights: &[f64],
    order: &[u32],
    n_treat: usize,
) -> Result<f64, i32> {
    let treat = weighted_mean(values, weights, &order[..n_treat])?;
    let control = weighted_mean(values, weights, &order[n_treat..])?;
    Ok(treat - control)
}

fn if_then_exceed_range(
    values: &[f64],
    weights: &[f64],
    perms: &[u32],
    n_days: usize,
    n_treat: usize,
    start: usize,
    end: usize,
    obs_abs: f64,
) -> Result<u64, i32> {
    let mut exceed = 0u64;
    for draw in start..end {
        let row = &perms[draw * n_days..(draw + 1) * n_days];
        if !perm_is_valid(row, n_days) {
            return Err(HETAIRA_ERR_INDEX);
        }
        let perm_diff = day_diff(values, weights, row, n_treat)?;
        if perm_diff.abs() >= obs_abs {
            exceed += 1;
        }
    }
    Ok(exceed)
}

/// Count day-block permutations with `|perm_diff| >= |obs_diff|`.
#[no_mangle]
pub extern "C" fn hetaira_if_then_perm_exceed(
    values: *const f64,
    weights: *const f64,
    n_days: usize,
    n_treat: usize,
    perms: *const u32,
    n_perms: usize,
    out_exceed: *mut u64,
    out_obs_diff: *mut f64,
) -> i32 {
    ffi_guard(|| {
        if out_exceed.is_null() {
            return HETAIRA_ERR_NULL;
        }
        if n_treat == 0 || n_treat >= n_days {
            return HETAIRA_ERR_PARAM;
        }
        let values = match unsafe { slice_from(values, n_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let weights = match unsafe { slice_from(weights, n_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let perms_len = match checked_mul(n_perms, n_days) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let perms = match unsafe { slice_from(perms, perms_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let identity = match identity_indices(n_days) {
            Ok(indices) => indices,
            Err(code) => return code,
        };
        let obs_diff = match day_diff(values, weights, &identity, n_treat) {
            Ok(diff) => diff,
            Err(code) => return code,
        };
        if !obs_diff.is_finite() {
            return HETAIRA_ERR_PARAM;
        }
        let obs_abs = obs_diff.abs();
        let exceed = if n_perms < PERM_PARALLEL_DRAWS {
            match if_then_exceed_range(
                values, weights, perms, n_days, n_treat, 0, n_perms, obs_abs,
            ) {
                Ok(count) => count,
                Err(code) => return code,
            }
        } else {
            let threads = worker_count(n_perms);
            if threads <= 1 {
                match if_then_exceed_range(
                    values, weights, perms, n_days, n_treat, 0, n_perms, obs_abs,
                ) {
                    Ok(count) => count,
                    Err(code) => return code,
                }
            } else {
                let chunk = n_perms.div_ceil(threads);
                let joined = thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(threads);
                    for thread_index in 0..threads {
                        let start = thread_index * chunk;
                        if start >= n_perms {
                            break;
                        }
                        let end = (start + chunk).min(n_perms);
                        handles.push(scope.spawn(move || {
                            if_then_exceed_range(
                                values, weights, perms, n_days, n_treat, start, end, obs_abs,
                            )
                        }));
                    }
                    let mut total = 0u64;
                    for handle in handles {
                        match handle.join() {
                            Ok(Ok(count)) => total += count,
                            Ok(Err(code)) => return Err(code),
                            Err(_) => return Err(HETAIRA_ERR_INTERNAL),
                        }
                    }
                    Ok(total)
                });
                match joined {
                    Ok(count) => count,
                    Err(code) => return code,
                }
            }
        };
        unsafe {
            *out_exceed = exceed;
            if !out_obs_diff.is_null() {
                *out_obs_diff = obs_diff;
            }
        }
        HETAIRA_OK
    })
}

fn pairwise_sum_f64(values: &[f64]) -> f64 {
    let n = values.len();
    if n < 8 {
        let mut acc = 0.0;
        for &v in values {
            acc += v;
        }
        return acc;
    }
    if n <= 128 {
        let mut r = [
            values[0], values[1], values[2], values[3], values[4], values[5], values[6], values[7],
        ];
        let limit = n - (n % 8);
        let mut i = 8;
        while i < limit {
            for k in 0..8 {
                r[k] += values[i + k];
            }
            i += 8;
        }
        let mut acc = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            acc += values[i];
            i += 1;
        }
        return acc;
    }
    let mut mid = n / 2;
    mid -= mid % 8;
    pairwise_sum_f64(&values[..mid]) + pairwise_sum_f64(&values[mid..])
}

fn pairwise_sum_sq_dev_f64(values: &[f64], mean: f64) -> f64 {
    let n = values.len();
    if n < 8 {
        let mut acc = 0.0;
        for &v in values {
            let d = v - mean;
            acc += d * d;
        }
        return acc;
    }
    if n <= 128 {
        let mut r = [0.0f64; 8];
        for k in 0..8 {
            let d = values[k] - mean;
            r[k] = d * d;
        }
        let limit = n - (n % 8);
        let mut i = 8;
        while i < limit {
            for k in 0..8 {
                let d = values[i + k] - mean;
                r[k] += d * d;
            }
            i += 8;
        }
        let mut acc = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            let d = values[i] - mean;
            acc += d * d;
            i += 1;
        }
        return acc;
    }
    let mut mid = n / 2;
    mid -= mid % 8;
    pairwise_sum_sq_dev_f64(&values[..mid], mean) + pairwise_sum_sq_dev_f64(&values[mid..], mean)
}

fn ipc_z_scalar(value: f64, sample: &[f64]) -> f64 {
    if sample.len() < IPC_POP_MIN {
        return 0.0;
    }
    let first = sample[0];
    if sample.iter().all(|&item| item == first) {
        return 0.0;
    }
    let n = sample.len() as f64;
    let mean = pairwise_sum_f64(sample) / n;
    let var = if sample.len() > 1 {
        pairwise_sum_sq_dev_f64(sample, mean) / (n - 1.0)
    } else {
        0.0
    };
    if var <= 0.0 {
        0.0
    } else {
        (value - mean) / var.sqrt()
    }
}

struct IpcTables<'a> {
    n_people: usize,
    n_target_days: usize,
    target: usize,
    day_ids: &'a [i32],
    person_day_offsets: &'a [u32],
    person_days: &'a [i32],
    person_n: &'a [u32],
    person_flags: &'a [u32],
    person_n_total: &'a [u32],
    person_flags_total: &'a [u32],
    person_answers_help: &'a [u32],
    help_speaker: &'a [u32],
    help_child_day: &'a [i32],
    help_parent_speaker: &'a [i32],
    help_parent_day: &'a [i32],
    help_parent_is_help: &'a [u8],
    ignore_addressee: &'a [u32],
    ignore_addresser: &'a [u32],
    ignore_parent_day: &'a [i32],
    ignore_addresser_day: &'a [i32],
    ignore_reply_offsets: &'a [u32],
    ignore_reply_days: &'a [i32],
    population: &'a [u32],
}

struct IpcPlan {
    n_people: usize,
    n_target_days: usize,
    target: usize,
    base_additive_rates: Vec<[f64; IPC_ADDITIVE_FLAGS]>,
    base_denom: Vec<f64>,
    other_base_help: Vec<i64>,
    const_addr: Vec<u64>,
    const_ign: Vec<u64>,
    target_day_slots: Vec<(usize, u64, [f64; IPC_ADDITIVE_FLAGS])>,
    target_help_rows: Vec<(usize, Option<usize>)>,
    other_help_by_target: Vec<(usize, usize)>,
    target_ignore_events: Vec<(usize, usize, usize)>,
    target_ignore_reply_ixs: Vec<usize>,
    other_ignore_by_target: Vec<(usize, usize, bool)>,
    population: Vec<usize>,
}

struct IpcScratch {
    presence: Vec<bool>,
    multiplicity: Vec<u32>,
    help_counts: Vec<i64>,
    addr: Vec<u64>,
    ign: Vec<u64>,
    sample: Vec<f64>,
}

impl IpcScratch {
    fn new(plan: &IpcPlan) -> Self {
        Self {
            presence: vec![false; plan.n_target_days],
            multiplicity: vec![0u32; plan.n_target_days],
            help_counts: vec![0i64; plan.n_people],
            addr: vec![0u64; plan.n_people],
            ign: vec![0u64; plan.n_people],
            sample: Vec::with_capacity(plan.population.len()),
        }
    }
}

impl IpcPlan {
    fn new(tables: &IpcTables<'_>) -> Self {
        let n_people = tables.n_people;
        let target = tables.target;
        let mut day_index = std::collections::HashMap::with_capacity(tables.n_target_days);
        for (index, &day) in tables.day_ids.iter().enumerate() {
            day_index.insert(day, index);
        }

        let mut base_denom = Vec::with_capacity(n_people);
        let mut base_additive_rates = Vec::with_capacity(n_people);
        for person in 0..n_people {
            let n = u64::from(tables.person_n_total[person]);
            let denom = if n == 0 { 1.0 } else { n as f64 };
            base_denom.push(denom);
            let mut rates = [0.0f64; IPC_ADDITIVE_FLAGS];
            for flag in 0..IPC_ADDITIVE_FLAGS {
                rates[flag] =
                    f64::from(tables.person_flags_total[person * IPC_ADDITIVE_FLAGS + flag])
                        / denom;
            }
            base_additive_rates.push(rates);
        }

        let mut target_day_slots = Vec::new();
        let start = tables.person_day_offsets[target] as usize;
        let end = tables.person_day_offsets[target + 1] as usize;
        for slot in start..end {
            if let Some(&day_ix) = day_index.get(&tables.person_days[slot]) {
                let mut flags = [0.0f64; IPC_ADDITIVE_FLAGS];
                for flag in 0..IPC_ADDITIVE_FLAGS {
                    flags[flag] =
                        f64::from(tables.person_flags[slot * IPC_ADDITIVE_FLAGS + flag]);
                }
                target_day_slots.push((day_ix, u64::from(tables.person_n[slot]), flags));
            }
        }

        let mut other_base_help: Vec<i64> = tables
            .person_answers_help
            .iter()
            .map(|&v| i64::from(v))
            .collect();
        let mut target_help_rows = Vec::new();
        let mut other_help_by_target = Vec::new();
        for row in 0..tables.help_speaker.len() {
            if tables.help_parent_is_help[row] == 0 {
                continue;
            }
            let speaker = tables.help_speaker[row] as usize;
            let parent_speaker = tables.help_parent_speaker[row];
            if speaker == target {
                let Some(&child_ix) = day_index.get(&tables.help_child_day[row]) else {
                    continue;
                };
                if parent_speaker < 0 {
                    continue;
                }
                if parent_speaker as usize == target {
                    if let Some(&parent_ix) = day_index.get(&tables.help_parent_day[row]) {
                        target_help_rows.push((child_ix, Some(parent_ix)));
                    }
                } else {
                    target_help_rows.push((child_ix, None));
                }
            } else if parent_speaker == target as i32 {
                if let Some(&parent_ix) = day_index.get(&tables.help_parent_day[row]) {
                    other_help_by_target.push((speaker, parent_ix));
                } else {
                    other_base_help[speaker] -= 1;
                }
            }
        }

        let mut const_addr = vec![0u64; n_people];
        let mut const_ign = vec![0u64; n_people];
        let mut target_ignore_events = Vec::new();
        let mut target_ignore_reply_ixs = Vec::new();
        let mut other_ignore_by_target = Vec::new();
        for event in 0..tables.ignore_addressee.len() {
            let addressee = tables.ignore_addressee[event] as usize;
            let reply_start = tables.ignore_reply_offsets[event] as usize;
            let reply_end = tables.ignore_reply_offsets[event + 1] as usize;
            if addressee == target {
                let Some(&parent_ix) = day_index.get(&tables.ignore_parent_day[event]) else {
                    continue;
                };
                let r_start = target_ignore_reply_ixs.len();
                for &rday in &tables.ignore_reply_days[reply_start..reply_end] {
                    if let Some(&rix) = day_index.get(&rday) {
                        target_ignore_reply_ixs.push(rix);
                    }
                }
                let r_end = target_ignore_reply_ixs.len();
                target_ignore_events.push((parent_ix, r_start, r_end));
            } else {
                let answered = reply_start < reply_end;
                if tables.ignore_addresser[event] as usize == target {
                    if let Some(&addr_ix) = day_index.get(&tables.ignore_addresser_day[event]) {
                        other_ignore_by_target.push((addressee, addr_ix, answered));
                    }
                } else {
                    const_addr[addressee] += 1;
                    if !answered {
                        const_ign[addressee] += 1;
                    }
                }
            }
        }

        let population = tables.population.iter().map(|&pid| pid as usize).collect();

        Self {
            n_people,
            n_target_days: tables.n_target_days,
            target,
            base_additive_rates,
            base_denom,
            other_base_help,
            const_addr,
            const_ign,
            target_day_slots,
            target_help_rows,
            other_help_by_target,
            target_ignore_events,
            target_ignore_reply_ixs,
            other_ignore_by_target,
            population,
        }
    }
}

fn ipc_one_draw(
    plan: &IpcPlan,
    draw_row: &[u32],
    scratch: &mut IpcScratch,
) -> Result<(f64, f64), i32> {
    scratch.presence.fill(false);
    scratch.multiplicity.fill(0);
    for &picked in draw_row {
        let ix = picked as usize;
        if ix >= plan.n_target_days {
            return Err(HETAIRA_ERR_INDEX);
        }
        scratch.presence[ix] = true;
        scratch.multiplicity[ix] = scratch.multiplicity[ix]
            .checked_add(1)
            .ok_or(HETAIRA_ERR_BOUNDS)?;
    }

    let mut count = 0u64;
    let mut target_totals = [0.0f64; 9];
    for &(day_ix, day_n, ref day_flags) in &plan.target_day_slots {
        let weight = scratch.multiplicity[day_ix];
        if weight == 0 {
            continue;
        }
        let w_u64 = u64::from(weight);
        let w_f64 = f64::from(weight);
        count += day_n * w_u64;
        for flag in 0..IPC_ADDITIVE_FLAGS {
            target_totals[flag] += day_flags[flag] * w_f64;
        }
    }
    let mut target_help = 0i64;
    for &(child_ix, parent_ix_opt) in &plan.target_help_rows {
        let weight = scratch.multiplicity[child_ix];
        if weight == 0 {
            continue;
        }
        if let Some(parent_ix) = parent_ix_opt {
            if !scratch.presence[parent_ix] {
                continue;
            }
        }
        target_help += i64::from(weight);
    }
    target_totals[8] = target_help as f64;
    let target_denom = if count == 0 { 1.0 } else { count as f64 };
    for item in target_totals.iter_mut() {
        *item /= target_denom;
    }

    let mut target_addr = 0u64;
    let mut target_ign = 0u64;
    for &(parent_ix, r_start, r_end) in &plan.target_ignore_events {
        if !scratch.presence[parent_ix] {
            continue;
        }
        let answered = plan.target_ignore_reply_ixs[r_start..r_end]
            .iter()
            .any(|&rix| scratch.presence[rix]);
        target_addr += 1;
        if !answered {
            target_ign += 1;
        }
    }
    let target_ignore = if target_addr == 0 {
        None
    } else {
        Some(target_ign as f64 / target_addr as f64)
    };

    scratch.help_counts.copy_from_slice(&plan.other_base_help);
    for &(speaker, parent_ix) in &plan.other_help_by_target {
        if !scratch.presence[parent_ix] {
            scratch.help_counts[speaker] -= 1;
        }
    }

    scratch.addr.copy_from_slice(&plan.const_addr);
    scratch.ign.copy_from_slice(&plan.const_ign);
    for &(addressee, addr_ix, answered) in &plan.other_ignore_by_target {
        let weight = u64::from(scratch.multiplicity[addr_ix]);
        if weight == 0 {
            continue;
        }
        scratch.addr[addressee] += weight;
        if !answered {
            scratch.ign[addressee] += weight;
        }
    }

    let target = plan.target;
    let mut agency = 0.0;
    let mut communion = 0.0;
    for (flag, sign) in [(0usize, 1.0), (1, 1.0), (2, 1.0), (3, -1.0), (4, -1.0)] {
        scratch.sample.clear();
        for &pid in &plan.population {
            scratch.sample.push(if pid == target {
                target_totals[flag]
            } else {
                plan.base_additive_rates[pid][flag]
            });
        }
        agency += sign * ipc_z_scalar(target_totals[flag], &scratch.sample);
    }
    for flag in [5usize, 6] {
        scratch.sample.clear();
        for &pid in &plan.population {
            scratch.sample.push(if pid == target {
                target_totals[flag]
            } else {
                plan.base_additive_rates[pid][flag]
            });
        }
        communion += ipc_z_scalar(target_totals[flag], &scratch.sample);
    }
    scratch.sample.clear();
    for &pid in &plan.population {
        scratch.sample.push(if pid == target {
            target_totals[8]
        } else {
            scratch.help_counts[pid] as f64 / plan.base_denom[pid]
        });
    }
    communion += ipc_z_scalar(target_totals[8], &scratch.sample);
    if let Some(value) = target_ignore {
        scratch.sample.clear();
        for &pid in &plan.population {
            let rate = if pid == target {
                target_ignore
            } else if scratch.addr[pid] == 0 {
                None
            } else {
                Some(scratch.ign[pid] as f64 / scratch.addr[pid] as f64)
            };
            if let Some(r) = rate {
                scratch.sample.push(r);
            }
        }
        if !scratch.sample.is_empty() {
            communion -= ipc_z_scalar(value, &scratch.sample);
        }
    }
    scratch.sample.clear();
    for &pid in &plan.population {
        scratch.sample.push(if pid == target {
            target_totals[7]
        } else {
            plan.base_additive_rates[pid][7]
        });
    }
    communion -= ipc_z_scalar(target_totals[7], &scratch.sample);
    if !(agency.is_finite() && communion.is_finite()) {
        return Err(HETAIRA_ERR_PARAM);
    }
    Ok((agency, communion))
}

fn validate_ipc_tables(tables: &IpcTables<'_>, draws: &[u32], n_draws: usize) -> Result<(), i32> {
    if tables.target >= tables.n_people {
        return Err(HETAIRA_ERR_INDEX);
    }
    if tables.person_day_offsets.len() != checked_add(tables.n_people, 1)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.person_day_offsets[0] != 0 {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let n_person_days = *tables.person_day_offsets.last().unwrap_or(&0) as usize;
    if tables.person_days.len() != n_person_days || tables.person_n.len() != n_person_days {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.person_flags.len() != checked_mul(n_person_days, IPC_ADDITIVE_FLAGS)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.person_n_total.len() != tables.n_people
        || tables.person_answers_help.len() != tables.n_people
    {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.person_flags_total.len() != checked_mul(tables.n_people, IPC_ADDITIVE_FLAGS)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.day_ids.len() != tables.n_target_days {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if draws.len() != checked_mul(n_draws, tables.n_target_days)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.ignore_reply_offsets.len() != checked_add(tables.ignore_addressee.len(), 1)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.ignore_reply_offsets[0] != 0 {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let n_reply_days = *tables.ignore_reply_offsets.last().unwrap_or(&0) as usize;
    if tables.ignore_reply_days.len() != n_reply_days {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.help_child_day.len() != tables.help_speaker.len()
        || tables.help_parent_speaker.len() != tables.help_speaker.len()
        || tables.help_parent_day.len() != tables.help_speaker.len()
        || tables.help_parent_is_help.len() != tables.help_speaker.len()
    {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.ignore_addresser.len() != tables.ignore_addressee.len()
        || tables.ignore_parent_day.len() != tables.ignore_addressee.len()
        || tables.ignore_addresser_day.len() != tables.ignore_addressee.len()
    {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    for window in tables.person_day_offsets.windows(2) {
        if window[0] > window[1] {
            return Err(HETAIRA_ERR_BOUNDS);
        }
    }
    for window in tables.ignore_reply_offsets.windows(2) {
        if window[0] > window[1] {
            return Err(HETAIRA_ERR_BOUNDS);
        }
    }
    for &pid in tables.population {
        if (pid as usize) >= tables.n_people {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for &speaker in tables.help_speaker {
        if (speaker as usize) >= tables.n_people {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for &parent in tables.help_parent_speaker {
        if parent >= 0 && (parent as usize) >= tables.n_people {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for &addressee in tables.ignore_addressee {
        if (addressee as usize) >= tables.n_people {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for &addresser in tables.ignore_addresser {
        if (addresser as usize) >= tables.n_people {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for &flag in tables.help_parent_is_help {
        if flag > 1 {
            return Err(HETAIRA_ERR_PARAM);
        }
    }
    Ok(())
}

/// Day-block IPC bootstrap axes for one target person, parallel across draws.
#[no_mangle]
pub extern "C" fn hetaira_ipc_bootstrap_axes(
    n_people: usize,
    n_target_days: usize,
    target_person: usize,
    day_ids: *const i32,
    person_day_offsets: *const u32,
    person_day_offsets_len: usize,
    person_days: *const i32,
    n_person_days: usize,
    person_n: *const u32,
    person_flags: *const u32,
    person_flags_len: usize,
    person_n_total: *const u32,
    person_flags_total: *const u32,
    person_flags_total_len: usize,
    person_answers_help: *const u32,
    help_speaker: *const u32,
    n_help: usize,
    help_child_day: *const i32,
    help_parent_speaker: *const i32,
    help_parent_day: *const i32,
    help_parent_is_help: *const u8,
    ignore_addressee: *const u32,
    n_ignore: usize,
    ignore_addresser: *const u32,
    ignore_parent_day: *const i32,
    ignore_addresser_day: *const i32,
    ignore_reply_offsets: *const u32,
    ignore_reply_offsets_len: usize,
    ignore_reply_days: *const i32,
    n_reply_days: usize,
    population: *const u32,
    n_population: usize,
    draws: *const u32,
    n_draws: usize,
    out_agency: *mut f64,
    out_communion: *mut f64,
    out_len: usize,
) -> i32 {
    ffi_guard(|| {
        if out_len != n_draws {
            return HETAIRA_ERR_BOUNDS;
        }
        let expected_offsets = match checked_add(n_people, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if person_day_offsets_len != expected_offsets {
            return HETAIRA_ERR_BOUNDS;
        }
        let expected_flags = match checked_mul(n_person_days, IPC_ADDITIVE_FLAGS) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if person_flags_len != expected_flags {
            return HETAIRA_ERR_BOUNDS;
        }
        let expected_total_flags = match checked_mul(n_people, IPC_ADDITIVE_FLAGS) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if person_flags_total_len != expected_total_flags {
            return HETAIRA_ERR_BOUNDS;
        }
        let expected_reply_offsets = match checked_add(n_ignore, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if ignore_reply_offsets_len != expected_reply_offsets {
            return HETAIRA_ERR_BOUNDS;
        }
        let draws_len = match checked_mul(n_draws, n_target_days) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let day_ids = match unsafe { slice_from(day_ids, n_target_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_day_offsets = match unsafe { slice_from(person_day_offsets, person_day_offsets_len) }
        {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_days = match unsafe { slice_from(person_days, n_person_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_n = match unsafe { slice_from(person_n, n_person_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_flags = match unsafe { slice_from(person_flags, person_flags_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_n_total = match unsafe { slice_from(person_n_total, n_people) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_flags_total = match unsafe { slice_from(person_flags_total, person_flags_total_len) }
        {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let person_answers_help = match unsafe { slice_from(person_answers_help, n_people) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let help_speaker = match unsafe { slice_from(help_speaker, n_help) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let help_child_day = match unsafe { slice_from(help_child_day, n_help) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let help_parent_speaker = match unsafe { slice_from(help_parent_speaker, n_help) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let help_parent_day = match unsafe { slice_from(help_parent_day, n_help) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let help_parent_is_help = match unsafe { slice_from(help_parent_is_help, n_help) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let ignore_addressee = match unsafe { slice_from(ignore_addressee, n_ignore) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let ignore_addresser = match unsafe { slice_from(ignore_addresser, n_ignore) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let ignore_parent_day = match unsafe { slice_from(ignore_parent_day, n_ignore) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let ignore_addresser_day = match unsafe { slice_from(ignore_addresser_day, n_ignore) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let ignore_reply_offsets =
            match unsafe { slice_from(ignore_reply_offsets, ignore_reply_offsets_len) } {
                Ok(slice) => slice,
                Err(code) => return code,
            };
        let ignore_reply_days = match unsafe { slice_from(ignore_reply_days, n_reply_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let population = match unsafe { slice_from(population, n_population) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let draws = match unsafe { slice_from(draws, draws_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let out_agency = match unsafe { slice_from_mut(out_agency, out_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let out_communion = match unsafe { slice_from_mut(out_communion, out_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let tables = IpcTables {
            n_people,
            n_target_days,
            target: target_person,
            day_ids,
            person_day_offsets,
            person_days,
            person_n,
            person_flags,
            person_n_total,
            person_flags_total,
            person_answers_help,
            help_speaker,
            help_child_day,
            help_parent_speaker,
            help_parent_day,
            help_parent_is_help,
            ignore_addressee,
            ignore_addresser,
            ignore_parent_day,
            ignore_addresser_day,
            ignore_reply_offsets,
            ignore_reply_days,
            population,
        };
        if let Err(code) = validate_ipc_tables(&tables, draws, n_draws) {
            return code;
        }
        let plan = IpcPlan::new(&tables);
        if n_draws < IPC_PARALLEL_DRAWS {
            let mut scratch = IpcScratch::new(&plan);
            for draw in 0..n_draws {
                let row = &draws[draw * n_target_days..(draw + 1) * n_target_days];
                match ipc_one_draw(&plan, row, &mut scratch) {
                    Ok((agency, communion)) => {
                        out_agency[draw] = agency;
                        out_communion[draw] = communion;
                    }
                    Err(code) => return code,
                }
            }
            return HETAIRA_OK;
        }
        let threads = worker_count(n_draws);
        if threads <= 1 {
            let mut scratch = IpcScratch::new(&plan);
            for draw in 0..n_draws {
                let row = &draws[draw * n_target_days..(draw + 1) * n_target_days];
                match ipc_one_draw(&plan, row, &mut scratch) {
                    Ok((agency, communion)) => {
                        out_agency[draw] = agency;
                        out_communion[draw] = communion;
                    }
                    Err(code) => return code,
                }
            }
            return HETAIRA_OK;
        }
        let chunk = n_draws.div_ceil(threads);
        let joined = thread::scope(|scope| {
            let mut handles = Vec::with_capacity(threads);
            let mut agency_rest = &mut out_agency[..];
            let mut communion_rest = &mut out_communion[..];
            for thread_index in 0..threads {
                let start = thread_index * chunk;
                if start >= n_draws {
                    break;
                }
                let end = (start + chunk).min(n_draws);
                let width = end - start;
                let (agency_head, agency_tail) = agency_rest.split_at_mut(width);
                let (communion_head, communion_tail) = communion_rest.split_at_mut(width);
                agency_rest = agency_tail;
                communion_rest = communion_tail;
                let plan_ref = &plan;
                handles.push(scope.spawn(move || {
                    let mut scratch = IpcScratch::new(plan_ref);
                    for draw in start..end {
                        let row = &draws[draw * n_target_days..(draw + 1) * n_target_days];
                        let (agency, communion) = ipc_one_draw(plan_ref, row, &mut scratch)?;
                        agency_head[draw - start] = agency;
                        communion_head[draw - start] = communion;
                    }
                    Ok::<(), i32>(())
                }));
            }
            for handle in handles {
                match handle.join() {
                    Ok(Ok(())) => {}
                    Ok(Err(code)) => return Err(code),
                    Err(_) => return Err(HETAIRA_ERR_INTERNAL),
                }
            }
            Ok(())
        });
        match joined {
            Ok(()) => HETAIRA_OK,
            Err(code) => code,
        }
    })
}

fn sign_normalize(counts: &[u64; SIGN_OUTCOMES]) -> [f64; SIGN_OUTCOMES] {
    let total: u64 = counts.iter().sum();
    let mut share = [0.0; SIGN_OUTCOMES];
    if total == 0 {
        return share;
    }
    for index in 0..SIGN_OUTCOMES {
        share[index] = counts[index] as f64 / total as f64;
    }
    share
}

fn sign_nonzero(share: &[f64; SIGN_OUTCOMES]) -> bool {
    share.iter().sum::<f64>() > 0.0
}

struct SignTables<'a> {
    n_people: usize,
    n_signs: usize,
    first_offsets: &'a [u32],
    first_days: &'a [i32],
    first_outcomes: &'a [u8],
    sign_offsets: &'a [u32],
    sign_days: &'a [i32],
    sign_outcomes: &'a [u8],
}

fn sign_expand_counts(
    days: &[i32],
    outcomes: &[u8],
    multiplicity: Option<&std::collections::HashMap<i32, u32>>,
    cap: usize,
) -> (u64, [u64; SIGN_OUTCOMES]) {
    let mut expanded = 0u64;
    let mut taken = 0usize;
    let mut counts = [0u64; SIGN_OUTCOMES];
    for (day, outcome) in days.iter().zip(outcomes.iter()) {
        let weight = match multiplicity {
            Some(map) => map.get(day).copied().unwrap_or(0),
            None => 1,
        };
        for _ in 0..weight {
            expanded += 1;
            if taken < cap {
                counts[*outcome as usize] += 1;
                taken += 1;
            }
        }
    }
    (expanded, counts)
}

fn sign_capped_share(
    tables: &SignTables<'_>,
    target: usize,
    sign: usize,
    others_sign: bool,
    cap: usize,
    multiplicity: Option<&std::collections::HashMap<i32, u32>>,
) -> [f64; SIGN_OUTCOMES] {
    let mut pooled = [0.0; SIGN_OUTCOMES];
    let mut weight_sum = 0.0;
    for person in 0..tables.n_people {
        if person == target {
            continue;
        }
        let (days, outcomes) = if others_sign {
            let slot = person * tables.n_signs + sign;
            let start = tables.sign_offsets[slot] as usize;
            let end = tables.sign_offsets[slot + 1] as usize;
            (&tables.sign_days[start..end], &tables.sign_outcomes[start..end])
        } else {
            let start = tables.first_offsets[person] as usize;
            let end = tables.first_offsets[person + 1] as usize;
            (
                &tables.first_days[start..end],
                &tables.first_outcomes[start..end],
            )
        };
        if days.is_empty() {
            continue;
        }
        let (expanded, counts) = sign_expand_counts(days, outcomes, multiplicity, cap);
        if expanded == 0 {
            continue;
        }
        let weight = (cap as f64 / expanded as f64).min(1.0);
        let share = sign_normalize(&counts);
        for index in 0..SIGN_OUTCOMES {
            pooled[index] += weight * share[index];
        }
        weight_sum += weight;
    }
    if weight_sum <= 0.0 {
        return [0.0; SIGN_OUTCOMES];
    }
    for item in pooled.iter_mut() {
        *item /= weight_sum;
    }
    pooled
}

fn sign_person_share(
    tables: &SignTables<'_>,
    person: usize,
    multiplicity: Option<&std::collections::HashMap<i32, u32>>,
) -> [f64; SIGN_OUTCOMES] {
    let start = tables.first_offsets[person] as usize;
    let end = tables.first_offsets[person + 1] as usize;
    let (_expanded, counts) = sign_expand_counts(
        &tables.first_days[start..end],
        &tables.first_outcomes[start..end],
        multiplicity,
        usize::MAX,
    );
    sign_normalize(&counts)
}

fn sign_chat_share(
    tables: &SignTables<'_>,
    sign: Option<usize>,
    multiplicity: Option<&std::collections::HashMap<i32, u32>>,
) -> [f64; SIGN_OUTCOMES] {
    let mut counts = [0u64; SIGN_OUTCOMES];
    if let Some(sign_ix) = sign {
        for person in 0..tables.n_people {
            let slot = person * tables.n_signs + sign_ix;
            let start = tables.sign_offsets[slot] as usize;
            let end = tables.sign_offsets[slot + 1] as usize;
            let (_expanded, part) = sign_expand_counts(
                &tables.sign_days[start..end],
                &tables.sign_outcomes[start..end],
                multiplicity,
                usize::MAX,
            );
            for index in 0..SIGN_OUTCOMES {
                counts[index] += part[index];
            }
        }
    } else {
        for person in 0..tables.n_people {
            let start = tables.first_offsets[person] as usize;
            let end = tables.first_offsets[person + 1] as usize;
            let (_expanded, part) = sign_expand_counts(
                &tables.first_days[start..end],
                &tables.first_outcomes[start..end],
                multiplicity,
                usize::MAX,
            );
            for index in 0..SIGN_OUTCOMES {
                counts[index] += part[index];
            }
        }
    }
    sign_normalize(&counts)
}

fn sign_expected_one(
    tables: &SignTables<'_>,
    person: usize,
    sign: usize,
    multiplicity: Option<&std::collections::HashMap<i32, u32>>,
) -> Result<[f64; SIGN_OUTCOMES], i32> {
    let m_k = sign_capped_share(
        tables,
        person,
        sign,
        true,
        SIGN_CAP_OTHERS_SIGN,
        multiplicity,
    );
    let o_k = sign_capped_share(
        tables,
        person,
        sign,
        false,
        SIGN_CAP_OTHERS_ALL,
        multiplicity,
    );
    let b_k = sign_person_share(tables, person, multiplicity);
    let mut raw = [0.0; SIGN_OUTCOMES];
    for index in 0..SIGN_OUTCOMES {
        let denom = if o_k[index] > 0.0 {
            o_k[index]
        } else {
            SIGN_DENOM_GUARD
        };
        raw[index] = (m_k[index] / denom) * b_k[index];
    }
    let total: f64 = raw.iter().sum();
    let mut out = [0.0; SIGN_OUTCOMES];
    if total > 0.0 {
        for index in 0..SIGN_OUTCOMES {
            out[index] = raw[index] / total;
        }
    } else {
        let chat_sign = sign_chat_share(tables, Some(sign), multiplicity);
        let chat_all = sign_chat_share(tables, None, multiplicity);
        let candidates = [m_k, chat_sign, b_k, chat_all];
        let mut chosen = None;
        for candidate in candidates {
            if sign_nonzero(&candidate) {
                chosen = Some(candidate);
                break;
            }
        }
        if let Some(candidate) = chosen {
            let mass: f64 = candidate.iter().sum();
            for index in 0..SIGN_OUTCOMES {
                out[index] = candidate[index] / mass;
            }
        } else {
            let uniform = 1.0 / SIGN_OUTCOMES as f64;
            out = [uniform; SIGN_OUTCOMES];
        }
    }
    if out.iter().any(|value| !value.is_finite()) {
        return Err(HETAIRA_ERR_PARAM);
    }
    Ok(out)
}

fn validate_sign_tables(
    tables: &SignTables<'_>,
    pair_person: &[u32],
    pair_sign: &[u32],
) -> Result<(), i32> {
    if tables.first_offsets.len() != checked_add(tables.n_people, 1)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.first_offsets[0] != 0 {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let n_first = *tables.first_offsets.last().unwrap_or(&0) as usize;
    if tables.first_days.len() != n_first || tables.first_outcomes.len() != n_first {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let n_slots = checked_mul(tables.n_people, tables.n_signs)?;
    if tables.sign_offsets.len() != checked_add(n_slots, 1)? {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if tables.sign_offsets[0] != 0 {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    let n_sign_rows = *tables.sign_offsets.last().unwrap_or(&0) as usize;
    if tables.sign_days.len() != n_sign_rows || tables.sign_outcomes.len() != n_sign_rows {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    if pair_person.len() != pair_sign.len() {
        return Err(HETAIRA_ERR_BOUNDS);
    }
    for window in tables.first_offsets.windows(2) {
        if window[0] > window[1] {
            return Err(HETAIRA_ERR_BOUNDS);
        }
    }
    for window in tables.sign_offsets.windows(2) {
        if window[0] > window[1] {
            return Err(HETAIRA_ERR_BOUNDS);
        }
    }
    for &outcome in tables.first_outcomes.iter().chain(tables.sign_outcomes.iter()) {
        if (outcome as usize) >= SIGN_OUTCOMES {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    for (&person, &sign) in pair_person.iter().zip(pair_sign.iter()) {
        if (person as usize) >= tables.n_people || (sign as usize) >= tables.n_signs {
            return Err(HETAIRA_ERR_INDEX);
        }
    }
    Ok(())
}

fn sign_fill_pairs(
    tables: &SignTables<'_>,
    pair_person: &[u32],
    pair_sign: &[u32],
    start: usize,
    end: usize,
    multiplicity: Option<&std::collections::HashMap<i32, u32>>,
    out: &mut [f64],
) -> Result<(), i32> {
    for pair in start..end {
        let share = sign_expected_one(
            tables,
            pair_person[pair] as usize,
            pair_sign[pair] as usize,
            multiplicity,
        )?;
        let base = (pair - start) * SIGN_OUTCOMES;
        out[base..base + SIGN_OUTCOMES].copy_from_slice(&share);
    }
    Ok(())
}

/// FORM-04 expected-share batch, optional day-block bootstrap from Python draws.
#[no_mangle]
pub extern "C" fn hetaira_sign_expected_share_batch(
    n_people: usize,
    n_signs: usize,
    first_offsets: *const u32,
    first_offsets_len: usize,
    first_days: *const i32,
    first_outcomes: *const u8,
    n_first: usize,
    sign_offsets: *const u32,
    sign_offsets_len: usize,
    sign_days: *const i32,
    sign_outcomes: *const u8,
    n_sign_rows: usize,
    pair_person: *const u32,
    pair_sign: *const u32,
    n_pairs: usize,
    day_ids: *const i32,
    n_days: usize,
    draws: *const u32,
    n_draws: usize,
    out_share: *mut f64,
    out_share_len: usize,
    out_boot: *mut f64,
    out_boot_len: usize,
) -> i32 {
    ffi_guard(|| {
        let expected_share_len = match checked_mul(n_pairs, SIGN_OUTCOMES) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if out_share_len != expected_share_len {
            return HETAIRA_ERR_BOUNDS;
        }
        let expected_first_offsets = match checked_add(n_people, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if first_offsets_len != expected_first_offsets {
            return HETAIRA_ERR_BOUNDS;
        }
        let n_slots = match checked_mul(n_people, n_signs) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let expected_sign_offsets = match checked_add(n_slots, 1) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if sign_offsets_len != expected_sign_offsets {
            return HETAIRA_ERR_BOUNDS;
        }
        let pair_draws = match checked_mul(n_pairs, n_draws) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let expected_boot = match checked_mul(pair_draws, SIGN_OUTCOMES) {
            Ok(len) => len,
            Err(code) => return code,
        };
        if n_draws == 0 {
            if out_boot_len != 0 {
                return HETAIRA_ERR_BOUNDS;
            }
        } else if out_boot_len != expected_boot {
            return HETAIRA_ERR_BOUNDS;
        }
        let first_offsets = match unsafe { slice_from(first_offsets, first_offsets_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let first_days = match unsafe { slice_from(first_days, n_first) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let first_outcomes = match unsafe { slice_from(first_outcomes, n_first) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let sign_offsets = match unsafe { slice_from(sign_offsets, sign_offsets_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let sign_days = match unsafe { slice_from(sign_days, n_sign_rows) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let sign_outcomes = match unsafe { slice_from(sign_outcomes, n_sign_rows) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let pair_person = match unsafe { slice_from(pair_person, n_pairs) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let pair_sign = match unsafe { slice_from(pair_sign, n_pairs) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let out_share = match unsafe { slice_from_mut(out_share, out_share_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let tables = SignTables {
            n_people,
            n_signs,
            first_offsets,
            first_days,
            first_outcomes,
            sign_offsets,
            sign_days,
            sign_outcomes,
        };
        if let Err(code) = validate_sign_tables(&tables, pair_person, pair_sign) {
            return code;
        }
        if n_pairs < SIGN_PARALLEL_PAIRS {
            if let Err(code) = sign_fill_pairs(&tables, pair_person, pair_sign, 0, n_pairs, None, out_share)
            {
                return code;
            }
        } else {
            let threads = worker_count(n_pairs);
            if threads <= 1 {
                if let Err(code) =
                    sign_fill_pairs(&tables, pair_person, pair_sign, 0, n_pairs, None, out_share)
                {
                    return code;
                }
            } else {
                let chunk = n_pairs.div_ceil(threads);
                let joined = thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(threads);
                    let mut remaining = &mut out_share[..];
                    for thread_index in 0..threads {
                        let start = thread_index * chunk;
                        if start >= n_pairs {
                            break;
                        }
                        let end = (start + chunk).min(n_pairs);
                        let width = (end - start) * SIGN_OUTCOMES;
                        let (head, tail) = remaining.split_at_mut(width);
                        remaining = tail;
                        let tables_ref = &tables;
                        handles.push(scope.spawn(move || {
                            sign_fill_pairs(
                                tables_ref, pair_person, pair_sign, start, end, None, head,
                            )
                        }));
                    }
                    for handle in handles {
                        match handle.join() {
                            Ok(Ok(())) => {}
                            Ok(Err(code)) => return Err(code),
                            Err(_) => return Err(HETAIRA_ERR_INTERNAL),
                        }
                    }
                    Ok(())
                });
                if let Err(code) = joined {
                    return code;
                }
            }
        }
        if n_draws == 0 {
            return HETAIRA_OK;
        }
        let day_ids = match unsafe { slice_from(day_ids, n_days) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let draws_len = match checked_mul(n_draws, n_days) {
            Ok(len) => len,
            Err(code) => return code,
        };
        let draws = match unsafe { slice_from(draws, draws_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        let out_boot = match unsafe { slice_from_mut(out_boot, out_boot_len) } {
            Ok(slice) => slice,
            Err(code) => return code,
        };
        for &index in draws {
            if (index as usize) >= n_days {
                return HETAIRA_ERR_INDEX;
            }
        }
        let fill_draw = |draw: usize, out: &mut [f64]| -> Result<(), i32> {
            let mut multiplicity = std::collections::HashMap::new();
            let row = &draws[draw * n_days..(draw + 1) * n_days];
            for &picked in row {
                let day = day_ids[picked as usize];
                *multiplicity.entry(day).or_insert(0) += 1;
            }
            sign_fill_pairs(
                &tables,
                pair_person,
                pair_sign,
                0,
                n_pairs,
                Some(&multiplicity),
                out,
            )
        };
        if n_draws < SIGN_PARALLEL_DRAWS {
            for draw in 0..n_draws {
                let base = draw * n_pairs * SIGN_OUTCOMES;
                if let Err(code) =
                    fill_draw(draw, &mut out_boot[base..base + n_pairs * SIGN_OUTCOMES])
                {
                    return code;
                }
            }
            return HETAIRA_OK;
        }
        let threads = worker_count(n_draws);
        if threads <= 1 {
            for draw in 0..n_draws {
                let base = draw * n_pairs * SIGN_OUTCOMES;
                if let Err(code) =
                    fill_draw(draw, &mut out_boot[base..base + n_pairs * SIGN_OUTCOMES])
                {
                    return code;
                }
            }
            return HETAIRA_OK;
        }
        let chunk = n_draws.div_ceil(threads);
        let joined = thread::scope(|scope| {
            let mut handles = Vec::with_capacity(threads);
            let mut remaining = &mut out_boot[..];
            let draw_width = n_pairs * SIGN_OUTCOMES;
            for thread_index in 0..threads {
                let start = thread_index * chunk;
                if start >= n_draws {
                    break;
                }
                let end = (start + chunk).min(n_draws);
                let width = (end - start) * draw_width;
                let (head, tail) = remaining.split_at_mut(width);
                remaining = tail;
                let tables_ref = &tables;
                handles.push(scope.spawn(move || {
                    for draw in start..end {
                        let local = (draw - start) * draw_width;
                        let mut multiplicity = std::collections::HashMap::new();
                        let row = &draws[draw * n_days..(draw + 1) * n_days];
                        for &picked in row {
                            let day = day_ids[picked as usize];
                            *multiplicity.entry(day).or_insert(0) += 1;
                        }
                        sign_fill_pairs(
                            tables_ref,
                            pair_person,
                            pair_sign,
                            0,
                            n_pairs,
                            Some(&multiplicity),
                            &mut head[local..local + draw_width],
                        )?;
                    }
                    Ok::<(), i32>(())
                }));
            }
            for handle in handles {
                match handle.join() {
                    Ok(Ok(())) => {}
                    Ok(Err(code)) => return Err(code),
                    Err(_) => return Err(HETAIRA_ERR_INTERNAL),
                }
            }
            Ok(())
        });
        match joined {
            Ok(()) => HETAIRA_OK,
            Err(code) => code,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn utf16_prefix_len(text: &str, cp_index: usize) -> u32 {
        text.chars()
            .take(cp_index)
            .map(utf16_units)
            .sum()
    }

    #[test]
    fn offset_luts_match_emoji_and_yo() {
        let text = "спасибо 😀 всё";
        assert_eq!(text.chars().count(), 13);
        let (cp_count, utf16_len) = fill_offset_luts(text, None).unwrap();
        assert_eq!(cp_count, 13);
        assert_eq!(utf16_len, 14);
        let mut lut = vec![0u32; 14];
        fill_offset_luts(text, Some(&mut lut)).unwrap();
        for index in 0..=13 {
            assert_eq!(lut[index], utf16_prefix_len(text, index));
        }
        assert_ne!('е', 'ё');
    }

    #[test]
    fn word_spans_cover_cyrillic_runs() {
        let spans = collect_word_spans("спасибо 😀 всё").unwrap();
        assert_eq!(spans.len(), 2);
        assert_eq!(spans[0], (0, 7, 0, 7));
        assert_eq!(spans[1], (10, 13, 11, 14));
    }

    #[test]
    fn hawkes_matches_quadratic_reference() {
        let times = [0.1, 0.4, 0.45, 1.2, 1.8];
        let mu = 0.7;
        let alpha = 0.3;
        let beta = 1.1;
        let horizon = 2.0;
        let mut lambda = vec![0.0; times.len()];
        let loglik =
            hawkes_exp_loglik_inner(&times, mu, alpha, beta, horizon, Some(&mut lambda)).unwrap();

        let mut naive_loglik = 0.0;
        for (i, &time) in times.iter().enumerate() {
            let mut intensity = mu;
            for &prev in &times[..i] {
                intensity += alpha * (-beta * (time - prev)).exp();
            }
            naive_loglik += intensity.ln();
            assert!((lambda[i] - intensity).abs() < 1e-12);
        }
        let mut compensator = mu * horizon;
        for &time in &times {
            compensator += (alpha / beta) * (1.0 - (-beta * (horizon - time)).exp());
        }
        naive_loglik -= compensator;
        assert!((loglik - naive_loglik).abs() < 1e-12);
    }

    #[test]
    fn hawkes_rejects_decreasing_times() {
        let times = [0.2, 0.1];
        let err = hawkes_exp_loglik_inner(&times, 1.0, 0.1, 1.0, 1.0, None).unwrap_err();
        assert_eq!(err, HETAIRA_ERR_MONOTONIC);
    }

    fn brute_triads(edges: &[(u32, u32)], n_nodes: usize) -> (u64, u64) {
        let mut set = HashSet::new();
        for &(left, right) in edges {
            if left != right {
                set.insert((left, right));
            }
        }
        let mut transitive = 0u64;
        let mut cyclic = 0u64;
        for a in 0..n_nodes as u32 {
            for b in 0..n_nodes as u32 {
                for c in 0..n_nodes as u32 {
                    if a == b || b == c || a == c {
                        continue;
                    }
                    if set.contains(&(a, b)) && set.contains(&(b, c)) && set.contains(&(a, c)) {
                        transitive += 1;
                    }
                    if set.contains(&(a, b)) && set.contains(&(b, c)) && set.contains(&(c, a)) {
                        cyclic += 1;
                    }
                }
            }
        }
        (transitive, cyclic)
    }

    #[test]
    fn triads_match_bruteforce_and_motif_examples() {
        let n_nodes = 4;
        let edges = [(0, 1), (1, 2), (0, 2), (2, 3), (3, 1)];
        let mut indptr = vec![0u32; n_nodes + 1];
        let mut indices = Vec::new();
        let mut grouped = vec![Vec::new(); n_nodes];
        for &(left, right) in &edges {
            grouped[left as usize].push(right);
        }
        for node in 0..n_nodes {
            indices.extend_from_slice(&grouped[node]);
            indptr[node + 1] = indices.len() as u32;
        }
        let graph = build_directed_graph(&indptr, &indices, n_nodes).unwrap();
        let got = directed_triads_inner(&graph).unwrap();
        assert_eq!(got, brute_triads(&edges, n_nodes));
        assert!(got.0 >= 1);
        assert!(got.1 >= 1);
    }

    #[test]
    fn csr_rejects_oob_index() {
        let indptr = [0u32, 1];
        let indices = [3u32];
        let err = build_directed_graph(&indptr, &indices, 1).unwrap_err();
        assert_eq!(err, HETAIRA_ERR_INDEX);
    }

    #[test]
    fn lsm_exceed_matches_manual_mean() {
        let rates = [
            0.2, 0.1, 0.0, 0.3, 0.0, 0.1, 0.0, //
            0.1, 0.2, 0.1, 0.2, 0.0, 0.0, 0.1, //
            0.0, 0.1, 0.2, 0.1, 0.1, 0.0, 0.2, //
            0.3, 0.0, 0.1, 0.0, 0.2, 0.1, 0.0,
        ];
        let parent_ids = [0u32, 2];
        let reply_ids = [1u32, 3];
        let day_offsets = [0u32, 2];
        let perms = [
            0u32, 1, // identity
            1, 0, // swap
        ];
        let observed = lsm_shuffle_mean(&rates, &parent_ids, &reply_ids, &perms[..2], 1e-6);
        let exceed = lsm_exceed_range(
            &rates,
            &parent_ids,
            &reply_ids,
            &perms,
            2,
            0,
            2,
            observed,
            1e-6,
        );
        assert!(exceed >= 1);
        validate_lsm_inputs(
            &rates,
            4,
            &parent_ids,
            &reply_ids,
            &day_offsets,
            1,
            2,
            &perms,
            2,
            observed,
            1e-6,
        )
        .unwrap();
    }

    #[test]
    fn if_then_counts_absolute_exceedance() {
        let values = [1.0, 0.0, 0.2, 0.1];
        let weights = [1.0, 1.0, 1.0, 1.0];
        let identity = identity_indices(4).unwrap();
        let obs = day_diff(&values, &weights, &identity, 2).unwrap();
        let perms = [
            0u32, 1, 2, 3, //
            2, 3, 0, 1,
        ];
        let exceed =
            if_then_exceed_range(&values, &weights, &perms, 4, 2, 0, 2, obs.abs()).unwrap();
        assert_eq!(exceed, 2);
    }

    #[test]
    fn invalid_utf8_is_rejected() {
        let bytes = [0xffu8, 0xfe];
        let err = decode_nfc_utf8(bytes.as_ptr(), bytes.len()).unwrap_err();
        assert_eq!(err, HETAIRA_ERR_UTF8);
    }

    #[test]
    fn null_utf8_with_nonzero_len_is_rejected() {
        let err = decode_nfc_utf8(std::ptr::null(), 4).unwrap_err();
        assert_eq!(err, HETAIRA_ERR_NULL);
    }

    #[test]
    fn word_char_predicate_excludes_combining_and_presentation_forms() {
        assert!(is_hetaira_word_char('е' as u32));
        assert!(is_hetaira_word_char('ё' as u32));
        assert!(is_hetaira_word_char('A' as u32));
        assert!(is_hetaira_word_char('7' as u32));
        assert!(!is_hetaira_word_char(0x0345));
        assert!(!is_hetaira_word_char(0xFB2C));
        assert!(!is_hetaira_word_char(0x0F43));
        assert!(!is_hetaira_word_char(0x0483));
        assert!(!is_hetaira_word_char('😀' as u32));
    }

    #[test]
    fn csr_rejects_mismatched_buffer_lengths() {
        let indptr = [0u32, 1];
        let indices = [0u32];
        let mut transitive = 0u64;
        let mut cyclic = 0u64;
        let code = hetaira_directed_triads_csr(
            indptr.as_ptr(),
            1,
            indices.as_ptr(),
            indices.len(),
            1,
            &mut transitive,
            &mut cyclic,
        );
        assert_eq!(code, HETAIRA_ERR_BOUNDS);
        let code = hetaira_directed_triads_csr(
            indptr.as_ptr(),
            indptr.len(),
            indices.as_ptr(),
            0,
            1,
            &mut transitive,
            &mut cyclic,
        );
        assert_eq!(code, HETAIRA_ERR_BOUNDS);
    }

    #[test]
    fn hawkes_accepts_empty_ties_and_zero_alpha() {
        let empty: [f64; 0] = [];
        let loglik = hawkes_exp_loglik_inner(&empty, 0.5, 0.0, 1.0, 2.0, None).unwrap();
        assert!((loglik + 1.0).abs() < 1e-12);
        let tied = [0.2, 0.2, 0.5];
        hawkes_exp_loglik_inner(&tied, 0.8, 0.0, 1.1, 1.0, None).unwrap();
    }

    #[test]
    fn lsm_stats_writes_means_and_exceed() {
        let rates = [
            0.2, 0.1, 0.0, 0.3, 0.0, 0.1, 0.0, //
            0.1, 0.2, 0.1, 0.2, 0.0, 0.0, 0.1, //
            0.0, 0.1, 0.2, 0.1, 0.1, 0.0, 0.2, //
            0.3, 0.0, 0.1, 0.0, 0.2, 0.1, 0.0,
        ];
        let parent_ids = [0u32, 2];
        let reply_ids = [1u32, 3];
        let day_offsets = [0u32, 2];
        let perms = [
            0u32, 1, // identity
            1, 0, // swap
        ];
        let observed = lsm_shuffle_mean(&rates, &parent_ids, &reply_ids, &perms[..2], 1e-6);
        let mut means = [0.0f64; 2];
        let mut exceed = 0u64;
        let code = hetaira_lsm_shuffle_stats(
            rates.as_ptr(),
            4,
            parent_ids.as_ptr(),
            reply_ids.as_ptr(),
            day_offsets.as_ptr(),
            1,
            2,
            perms.as_ptr(),
            2,
            observed,
            1e-6,
            means.as_mut_ptr(),
            means.len(),
            &mut exceed,
        );
        assert_eq!(code, HETAIRA_OK);
        assert!((means[0] - observed).abs() < 1e-12);
        assert!(exceed >= 1);
    }

    #[test]
    fn ipc_z_scalar_matches_sample_variance_gate() {
        let sample = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8];
        let z = ipc_z_scalar(0.8, &sample);
        assert!(z > 0.0);
        assert_eq!(ipc_z_scalar(0.8, &sample[..7]), 0.0);
        assert_eq!(ipc_z_scalar(0.2, &[0.2; 8]), 0.0);
        assert_eq!(ipc_z_scalar(0.3, &[0.3; 11]), 0.0);
    }
}
