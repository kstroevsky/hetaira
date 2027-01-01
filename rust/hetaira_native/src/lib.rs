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
}
