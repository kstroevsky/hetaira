"""Phase 3 compact binary columnar snapshot pack (`HFP1`) for Web Worker + OPFS local slicing.

Serializes an immutable snapshot's scalar message facts, resolved explicit reply graph,
continuing-thread memberships, and active linked-account clusters into an 8-byte-aligned
little-endian binary buffer (`HFP1`) suitable for zero-copy `TypedArray` views in a browser
Web Worker and persistent caching in OPFS.

Wire layout (little-endian):
  - Header (32 bytes): `<4sIIIIIII`
      magic="HFP1", version=2, n_messages, n_edges, n_thread_memberships,
      meta_json_len, reserved0=0, reserved1=0
  - Metadata JSON block: `meta_json_len` UTF-8 bytes, space-padded (`0x20`) to 8-byte alignment
  - `sent_at_us`:    `int64[n_messages]`  (exact UTC microseconds since Unix epoch)
  - `sender_idx`:    `int32[n_messages]`  (-1 for unresolved sender)
  - `char_count`:    `int32[n_messages]`  (trimmed length as shown; determines length stratum)
  - `own_char_count`: `int32[n_messages]` (length of the sender's own words; -1 = forwarded)
  - `flags`:         `uint8[n_messages]`  padded to 4-byte alignment
      bit 0 (1): is_question
      bit 1 (2): has_other_resolved_reply
      bit 2 (4): has_unresolved_reply
      bit 3 (8): has_missing_reply_target
  - `edge_src_idx`:  `uint32[n_edges]`    (source row index in 0..n_messages-1)
  - `edge_tgt_idx`:  `uint32[n_edges]`    (target row index in 0..n_messages-1)
  - `thread_idx`:    `uint16[n_thread_memberships]` padded to 4-byte alignment
  - `thread_msg_idx`: `uint32[n_thread_memberships]`

Rows `0..n_messages-1` are pre-sorted identically to `portraits.py` by `(_as_utc(sent_at), id)`.
"""

from __future__ import annotations

import json
import struct
from datetime import UTC, datetime
from typing import Any

import numpy as np
from fastapi import Request, Response
from sqlalchemy.orm import Session

from .identity import CONFIRMED_LINKS, active_linked_clusters
from .models import CorpusSnapshot
from .portraits import PortraitService
from .read_cache import (
    READ_MODEL_RESPONSE_CACHE,
    CachedJsonSpec,
    _accepts_gzip,
    _build_cached_entry_from_raw,
    _CachedBytesEntry,
    _etag_matches,
    _hash_tokens,
    _read_l2_cached_entry,
    _release_clean_read_session,
    _write_l2_entry,
    build_weak_etag,
    db_cache_identity,
    has_uncommitted_writes,
    read_snapshot_epochs,
)

FACTS_PACK_MAGIC = b"HFP1"
FACTS_PACK_VERSION = 2
_HEADER_STRUCT = struct.Struct("<4sIIIIIII")
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

FLAG_IS_QUESTION = 1
FLAG_HAS_OTHER_RESOLVED_REPLY = 2
FLAG_HAS_UNRESOLVED_REPLY = 4
FLAG_HAS_MISSING_REPLY_TARGET = 8


def _dt_to_utc_microseconds(dt: datetime) -> int:
    normalized = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    delta = normalized - _UNIX_EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _pad_bytes(data: bytes, align: int, fill: bytes = b"\x00") -> bytes:
    rem = len(data) % align
    if rem == 0:
        return data
    return data + fill * (align - rem)


def encode_facts_pack(
    corpus_id: str,
    snapshot: CorpusSnapshot,
    ctx: dict[str, Any],
    linked_clusters_by_pid: dict[str, set[str]],
) -> bytes:
    """Encode an immutable snapshot context into a compact `HFP1` binary columnar pack."""
    ordered_ids: list[str] = ctx["ordered_ids"]
    msg_map = ctx["msg_map"]
    participants = ctx["participants"]
    edges = ctx["edges"]
    confirmed_ids: set[str] = ctx["confirmed_reply_msg_ids"]
    unresolved_ids: set[str] = ctx["unresolved_reply_msg_ids"]
    missing_target_ids: set[str] = ctx["missing_reply_target_msg_ids"]
    latest_threads = ctx["latest_threads_by_key"]
    thread_members = ctx["thread_members_by_key"]

    n_messages = len(ordered_ids)
    msg_idx_by_id = {mid: idx for idx, mid in enumerate(ordered_ids)}

    part_ids = [p.id for p in participants]
    part_idx_by_id = {pid: idx for idx, pid in enumerate(part_ids)}

    sent_at_us = np.empty(n_messages, dtype="<i8")
    sender_idx = np.full(n_messages, -1, dtype="<i4")
    char_count = np.empty(n_messages, dtype="<i4")
    own_char_count = np.empty(n_messages, dtype="<i4")
    flags = np.zeros(n_messages, dtype=np.uint8)

    for idx, mid in enumerate(ordered_ids):
        msg, rev, part = msg_map[mid]
        sent_at_us[idx] = _dt_to_utc_microseconds(msg.sent_at)
        if part is not None:
            sender_idx[idx] = part_idx_by_id.get(part.id, -1)
        char_count[idx] = rev.char_count
        own_char_count[idx] = -1 if rev.is_forwarded else rev.own_char_count
        f = 0
        if rev.is_question:
            f |= FLAG_IS_QUESTION
        if mid in confirmed_ids:
            f |= FLAG_HAS_OTHER_RESOLVED_REPLY
        if mid in unresolved_ids:
            f |= FLAG_HAS_UNRESOLVED_REPLY
        if mid in missing_target_ids:
            f |= FLAG_HAS_MISSING_REPLY_TARGET
        flags[idx] = f

    # Deduplicated explicit reply edges (pre-sorted deterministically by (src_idx, tgt_idx)).
    indexed_edges = sorted(
        (msg_idx_by_id[s], msg_idx_by_id[t])
        for s, t in edges
        if s in msg_idx_by_id and t in msg_idx_by_id
    )
    n_edges = len(indexed_edges)
    if n_edges:
        edge_arr = np.array(indexed_edges, dtype="<u4")
        edge_src_idx = np.ascontiguousarray(edge_arr[:, 0])
        edge_tgt_idx = np.ascontiguousarray(edge_arr[:, 1])
    else:
        edge_src_idx = np.empty(0, dtype="<u4")
        edge_tgt_idx = np.empty(0, dtype="<u4")

    # Continuing thread memberships.
    ordered_thread_keys = sorted(latest_threads.keys())
    threads_meta = [
        {"thread_key": key, "title": latest_threads[key].title} for key in ordered_thread_keys
    ]
    thread_pairs: list[tuple[int, int]] = []
    for t_idx, key in enumerate(ordered_thread_keys):
        if t_idx > 65535:
            break
        m_indices = sorted(
            msg_idx_by_id[mid] for mid in thread_members.get(key, set()) if mid in msg_idx_by_id
        )
        for m_idx in m_indices:
            thread_pairs.append((t_idx, m_idx))
    n_thread_memberships = len(thread_pairs)
    if n_thread_memberships:
        thread_idx_arr = np.fromiter(
            (pair[0] for pair in thread_pairs), dtype="<u2", count=n_thread_memberships
        )
        thread_msg_arr = np.fromiter(
            (pair[1] for pair in thread_pairs), dtype="<u4", count=n_thread_memberships
        )
    else:
        thread_idx_arr = np.empty(0, dtype="<u2")
        thread_msg_arr = np.empty(0, dtype="<u4")

    # Active linked-account clusters (deduplicated sorted participant-index groups of size >= 2).
    seen_clusters: set[tuple[int, ...]] = set()
    clusters_indexed: list[list[int]] = []
    for members in linked_clusters_by_pid.values():
        if len(members) < 2:
            continue
        idxs = tuple(sorted(part_idx_by_id[pid] for pid in members if pid in part_idx_by_id))
        if len(idxs) >= 2 and idxs not in seen_clusters:
            seen_clusters.add(idxs)
            clusters_indexed.append(list(idxs))
    clusters_indexed.sort()

    archive_min = ctx["archive_min_dt"]
    archive_max = ctx["archive_max_dt"]
    meta_obj = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot.id,
        "manifest_hash": snapshot.manifest_hash,
        "archive_min_sent_at": archive_min.isoformat() if archive_min is not None else None,
        "archive_max_sent_at": archive_max.isoformat() if archive_max is not None else None,
        "participants": part_ids,
        "threads": threads_meta,
        "linked_clusters": clusters_indexed,
    }
    raw_meta = json.dumps(meta_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    padded_meta = _pad_bytes(raw_meta, 8, fill=b" ")

    header = _HEADER_STRUCT.pack(
        FACTS_PACK_MAGIC,
        FACTS_PACK_VERSION,
        n_messages,
        n_edges,
        n_thread_memberships,
        len(padded_meta),
        0,
        0,
    )
    return b"".join(
        (
            header,
            padded_meta,
            sent_at_us.tobytes(),
            sender_idx.tobytes(),
            char_count.tobytes(),
            own_char_count.tobytes(),
            _pad_bytes(flags.tobytes(), 4),
            edge_src_idx.tobytes(),
            edge_tgt_idx.tobytes(),
            _pad_bytes(thread_idx_arr.tobytes(), 4),
            thread_msg_arr.tobytes(),
        )
    )


class FactsPackService:
    """Builds and serves epoch-cached `HFP1` binary columnar snapshot packs."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def build_raw_pack(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
    ) -> tuple[bytes, str, CorpusSnapshot]:
        portraits = PortraitService(self.session)
        resolved_snap_id = None if snapshot_id in (None, "", "latest") else snapshot_id
        snapshot = portraits._resolve_snapshot(corpus_id, resolved_snap_id)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (corpus_id, snapshot.id, epochs.base)
        etag = build_weak_etag("facts-pack-v3", *etag_parts)
        ctx = portraits._load_snapshot_context(
            corpus_id,
            snapshot,
            censor_window_hours=24.0,
            include_discourse=False,
            base_epoch=epochs.base,
        )
        linked = active_linked_clusters(self.session, corpus_id, kinds=CONFIRMED_LINKS)
        return encode_facts_pack(corpus_id, snapshot, ctx, linked), etag, snapshot

    def serve_pack(
        self,
        request: Request,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
    ) -> Response:
        portraits = PortraitService(self.session)
        resolved_snap_id = None if snapshot_id in (None, "", "latest") else snapshot_id
        snapshot = portraits._resolve_snapshot(corpus_id, resolved_snap_id)
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (corpus_id, snapshot.id, epochs.base)
        etag = build_weak_etag("facts-pack-v3", *etag_parts)
        cache_control = "private, max-age=0, must-revalidate"

        if not bypass and _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(
                status_code=304,
                headers={
                    "ETag": etag,
                    "Cache-Control": cache_control,
                    "Vary": "Accept-Encoding",
                    "X-Hetaira-Facts-Pack-Version": str(FACTS_PACK_VERSION),
                },
            )

        cache_key = ("facts-pack-v3", db_cache_identity(self.session), etag_parts)
        l2_key = None if bypass else _hash_tokens("l2-v1", "facts-pack-v3", *etag_parts)
        l2_spec = CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=dict,
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="facts-pack-v3",
            l2_key_parts=etag_parts,
            read_session=self.session,
        )
        produced_fresh: list[_CachedBytesEntry] = []

        def _produce() -> _CachedBytesEntry:
            if l2_key is not None:
                cached = _read_l2_cached_entry(l2_spec, l2_key)
                if cached is not None:
                    return cached
            ctx = portraits._load_snapshot_context(
                corpus_id,
                snapshot,
                censor_window_hours=24.0,
                include_discourse=False,
                base_epoch=epochs.base,
            )
            linked = active_linked_clusters(self.session, corpus_id, kinds=CONFIRMED_LINKS)
            raw_bytes = encode_facts_pack(corpus_id, snapshot, ctx, linked)
            entry = _build_cached_entry_from_raw(raw_bytes)
            produced_fresh.append(entry)
            return entry

        def _verify_and_persist() -> bool:
            ok = read_snapshot_epochs(self.session, corpus_id, snapshot).base == epochs.base
            if ok and l2_key is not None and produced_fresh:
                _write_l2_entry(l2_spec, l2_key, produced_fresh[0])
            return ok

        entry = READ_MODEL_RESPONSE_CACHE.get_or_compute(
            cache_key,
            _produce,
            bypass=bypass,
            verify_commit=_verify_and_persist,
            before_wait=lambda: _release_clean_read_session(self.session),
        )
        headers: dict[str, Any] = {
            "ETag": etag,
            "Cache-Control": cache_control,
            "Vary": "Accept-Encoding",
            "X-Hetaira-Facts-Pack-Version": str(FACTS_PACK_VERSION),
        }
        if entry.gzip_bytes is not None and _accepts_gzip(request):
            headers["Content-Encoding"] = "gzip"
            return Response(
                content=entry.gzip_bytes,
                media_type="application/octet-stream",
                headers=headers,
            )
        return Response(
            content=entry.as_raw_bytes(),
            media_type="application/octet-stream",
            headers=headers,
        )
