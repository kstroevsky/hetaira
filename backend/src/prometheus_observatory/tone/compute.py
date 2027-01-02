"""Shared compute watermarks, local-LLM job queue, hardware-tier budgets, and tone orchestration.

Tone facts stay on-demand. This module never starts work from ``main.py`` lifespan and never
opens a remote model endpoint. Missing Metal never blocks deterministic T0 facts.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage

from ..analysis_resources import PROFILES, AnalysisResourceService
from ..models import (
    AnalysisRun,
    AnalyticalArtifact,
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from ..models_shared import ComputeWatermark, LlmJobQueue
from ..models_tone import SnapshotSignUse, SnapshotToneFact
from ..shared_rules.own_words import activity_day, quietest_hour
from ..shared_rules.talks import group_talks
from ..snapshot_facts import _as_utc
from .census import lottery_sample, snapshot_tone_facts_ready
from .cues import CODEBOOK_VERSION, CUE_VERSION, detect_cues
from .facts import (
    CueResultLike,
    _after_class,
    _before_class,
    _load_rows,
    _place,
    _target_present_ids,
    build_tone_facts,
    bulk_insert_rows,
    orm_row_dict,
)
from .phrases import catchphrases, lexical_lifecycle, rituals, stories
from .reactions import community_reaction_cards
from .signs import list_glosses
from .tokens import SIGN_VERSION, split_tokens

TONE_FOUNDATION_RUN = "tone-foundation"
TONE_CENSUS_RUN = "tone-census"
# PostgreSQL 18 rejects statements with more than 65,535 bind parameters.
_SQL_IN_CHUNK = 5_000


def _id_chunks(ids: Sequence[str] | set[str], size: int | None = None) -> list[tuple[str, ...]]:
    chunk_size = _SQL_IN_CHUNK if size is None else size
    if chunk_size < 1:
        raise ValueError("SQL IN chunk size must be positive")
    ordered = tuple(ids)
    if not ordered:
        return []
    return [ordered[start : start + chunk_size] for start in range(0, len(ordered), chunk_size)]


TONE_ARTIFACT_KINDS: tuple[str, ...] = (
    "tone-census",
    "tone-signs",
    "tone-phrases",
    "tone-arcs",
    "tone-follow-ups",
    "tone-change",
    "tone-reactions",
    "tone-lsm",
    "tone-lifecycle",
    "tone-voices",
    "tone-frames",
    "tone-chills",
    "tone-shapes",
    "tone-shifts",
    "tone-stickers",
    "tone-cascades",
)
TONE_RUN_TYPES: tuple[str, ...] = (TONE_FOUNDATION_RUN, *TONE_ARTIFACT_KINDS)
TONE_ANALYSIS_VERSION = "tone-compute@0.1.0"

COMPUTE_LANES: frozenset[str] = frozenset(
    {
        "tone_facts",
        "tone_frontier",
        "llm_tone",
        "profile_facts",
        "cpie",
        "psych",
        "multiplex",
        "culture",
        "lab",
        "llm_profile",
        "llm_psych",
        "llm_cpie",
    }
)
LLM_LANES: frozenset[str] = frozenset({"llm_tone", "llm_profile", "llm_psych", "llm_cpie"})
HARDWARE_TIERS: frozenset[str] = frozenset({"cpu_only", "apple_silicon_metal"})
WATERMARK_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "pending",
        "running",
        "done",
        "partial",
        "bounded",
        "failed_budget",
        "abstain",
        "failed",
    }
)
QUEUE_OPEN_STATUSES: frozenset[str] = frozenset({"pending", "queued"})
QUEUE_TERMINAL_STATUSES: frozenset[str] = frozenset({"done", "failed", "skipped"})
RULES_VERSION_TONE_FACTS = "tone-facts@0.2.0"
SCALE_PARTIAL_MESSAGES = 1_000_000
SCALE_HARD_MESSAGES = 2_000_000
LLM_RETRY_CAP = 3
LLM_CHECKPOINT_EVERY = 50
LLM_ITEM_TIMEOUT_SECONDS = 30
CENSUS_LOTTERY_TARGET = 40

COMPUTE_MUTEX = threading.Lock()

_SIGN_KIND = {
    "bracket": "bracket",
    "laugh": "laugh",
    "emoji": "emoji",
    "custom_emoji": "custom_emoji",
    "dot": "dot",
    "ellipsis": "ellipsis",
    "elong": "elong",
    "dimin": "dimin",
    "codeswitch": "codeswitch",
    "word": "word",
    "quote": "echo",
}


class ToneRunConflict(RuntimeError):
    """Second start of an already-running tone lane."""


class ComputeOwnershipError(LookupError):
    """Foreign corpus or snapshot."""


@dataclass(frozen=True, slots=True)
class HardwareBudget:
    hardware_tier: str
    t2_enabled_by_default: bool
    llm_workers: int
    llm_item_timeout_seconds: int
    llm_checkpoint_every: int
    n_gpu_layers: int
    t0_100k_seconds: int
    t0_500k_seconds: int
    degrade_at_messages: int
    hard_cap_messages: int


CPU_ONLY_BUDGET = HardwareBudget(
    hardware_tier="cpu_only",
    t2_enabled_by_default=False,
    llm_workers=1,
    llm_item_timeout_seconds=LLM_ITEM_TIMEOUT_SECONDS,
    llm_checkpoint_every=LLM_CHECKPOINT_EVERY,
    n_gpu_layers=0,
    t0_100k_seconds=60,
    t0_500k_seconds=8 * 60,
    degrade_at_messages=SCALE_PARTIAL_MESSAGES,
    hard_cap_messages=SCALE_HARD_MESSAGES,
)
APPLE_SILICON_BUDGET = HardwareBudget(
    hardware_tier="apple_silicon_metal",
    t2_enabled_by_default=True,
    llm_workers=1,
    llm_item_timeout_seconds=LLM_ITEM_TIMEOUT_SECONDS,
    llm_checkpoint_every=LLM_CHECKPOINT_EVERY,
    n_gpu_layers=-1,
    t0_100k_seconds=60,
    t0_500k_seconds=8 * 60,
    degrade_at_messages=SCALE_PARTIAL_MESSAGES,
    hard_cap_messages=SCALE_HARD_MESSAGES,
)


def detect_hardware_tier(*, override: str | None = None) -> str:
    """Return ``cpu_only`` or ``apple_silicon_metal``. Metal is never required."""
    forced = override or os.environ.get("HETAIRA_HARDWARE_TIER")
    if forced in HARDWARE_TIERS:
        return forced
    machine = platform.machine().lower()
    if platform.system() == "Darwin" and machine in {"arm64", "aarch64"}:
        return "apple_silicon_metal"
    return "cpu_only"


def hardware_budget(tier: str | None = None) -> HardwareBudget:
    resolved = tier or detect_hardware_tier()
    if resolved == "apple_silicon_metal":
        return APPLE_SILICON_BUDGET
    return CPU_ONLY_BUDGET


def degradation_plan(message_count: int, *, llm_available: bool) -> dict[str, Any]:
    """Deterministic 1M–2M policy: drop LLM first, keep T0, never hang, never remote."""
    drop_llm = (not llm_available) or message_count >= SCALE_PARTIAL_MESSAGES
    status = "done"
    if message_count >= SCALE_HARD_MESSAGES:
        status = "bounded"
    elif message_count >= SCALE_PARTIAL_MESSAGES:
        status = "partial"
    return {
        "status": status,
        "drop_llm": drop_llm,
        "drop_t1_shuffles": message_count >= SCALE_PARTIAL_MESSAGES,
        "drop_form25": message_count >= SCALE_PARTIAL_MESSAGES,
        "drop_cox": message_count >= SCALE_PARTIAL_MESSAGES,
        "keep_t0": True,
        "remote_egress": False,
        "order": (
            "drop_llm",
            "drop_t1_shuffles",
            "drop_form25",
            "drop_cox",
            "keep_t0",
        ),
    }


def _require_lane(lane: str) -> str:
    if lane not in COMPUTE_LANES:
        raise ValueError(f"unknown compute lane: {lane}")
    return lane


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ComputeOwnershipError("snapshot not found in corpus")
    return snapshot


def _utcnow() -> datetime:
    return now_utc()


def _sqlite_begin_immediate(session: Session) -> None:
    """Take the SQLite writer lock when this session is not already in a transaction."""
    bind = session.get_bind()
    if bind is None or getattr(bind.dialect, "name", "") != "sqlite":
        return
    if session.in_transaction():
        return
    session.connection().exec_driver_sql("BEGIN IMMEDIATE")


def get_watermark(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    lane: str,
    rules_version: str,
) -> ComputeWatermark | None:
    _require_lane(lane)
    _require_snapshot(session, corpus_id, snapshot_id)
    return session.scalar(
        select(ComputeWatermark).where(
            ComputeWatermark.corpus_id == corpus_id,
            ComputeWatermark.snapshot_id == snapshot_id,
            ComputeWatermark.lane == lane,
            ComputeWatermark.rules_version == rules_version,
        )
    )


def advance_watermark(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    lane: str,
    rules_version: str,
    *,
    last_message_id: str | None,
    last_sent_at: datetime | None,
    status: str,
    checkpoint: dict[str, Any] | None = None,
    hardware_tier: str | None = None,
) -> ComputeWatermark:
    """Insert or idempotently advance a composite-owned watermark."""
    _require_lane(lane)
    _require_snapshot(session, corpus_id, snapshot_id)
    if status not in WATERMARK_STATUSES:
        raise ValueError(f"unknown watermark status: {status}")
    tier = hardware_tier or detect_hardware_tier()
    if tier not in HARDWARE_TIERS:
        raise ValueError(f"unknown hardware tier: {tier}")
    sent_at = _as_utc(last_sent_at) if last_sent_at is not None else None
    row = get_watermark(session, corpus_id, snapshot_id, lane, rules_version)
    now = _utcnow()
    if row is None:
        row = ComputeWatermark(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            lane=lane,
            rules_version=rules_version,
            last_message_id=last_message_id,
            last_sent_at=sent_at,
            status=status,
            checkpoint=checkpoint,
            hardware_tier=tier,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        return row
    same_cursor = row.last_message_id == last_message_id and (
        (row.last_sent_at is None and sent_at is None)
        or (
            row.last_sent_at is not None
            and sent_at is not None
            and _as_utc(row.last_sent_at) == sent_at
        )
    )
    if same_cursor and row.status == status and row.checkpoint == checkpoint:
        return row
    if row.status == "done" and status in {"partial", "bounded", "failed_budget"}:
        # Keep the previous done cursor; record degradation on the checkpoint only.
        merged = dict(row.checkpoint or {})
        merged["degraded_status"] = status
        if checkpoint:
            merged.update(checkpoint)
        row.checkpoint = merged
        row.hardware_tier = tier
        row.updated_at = now
        session.flush()
        return row
    row.last_message_id = last_message_id
    row.last_sent_at = sent_at
    row.status = status
    row.checkpoint = checkpoint
    row.hardware_tier = tier
    row.updated_at = now
    session.flush()
    return row


def _snapshot_membership(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[tuple[str, str, datetime, str | None]]:
    _require_snapshot(session, corpus_id, snapshot_id)
    rows = session.execute(
        select(
            Message.id,
            SnapshotMessageRevision.revision_id,
            Message.resolved_timestamp,
            Message.sender_id,
        )
        .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.resolved_timestamp, Message.id)
    ).all()
    membership: list[tuple[str, str, datetime, str | None]] = []
    for message_id, revision_id, sent_at, sender_id in rows:
        membership.append(
            (
                str(message_id),
                str(revision_id),
                _as_utc(sent_at),
                None if sender_id is None else str(sender_id),
            )
        )
    return membership


def _sender_digest(
    membership: Sequence[tuple[str, str, datetime, str | None]],
) -> str:
    payload = [
        (message_id, revision_id, sender_id)
        for message_id, revision_id, _sent_at, sender_id in membership
    ]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _rows_quietest_hour(rows: Sequence[Any]) -> int:
    hour_counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            hour_counts[row.sent_at.astimezone(UTC).hour] += 1
    return quietest_hour(hour_counts)


def _fact_pairs(
    session: Session, corpus_id: str, snapshot_id: str
) -> set[tuple[str, str]]:
    return {
        (str(message_id), str(revision_id))
        for message_id, revision_id in session.execute(
            select(SnapshotToneFact.message_id, SnapshotToneFact.revision_id).where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == snapshot_id,
            )
        )
    }


def incremental_tone_delta(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    membership: list[tuple[str, str, datetime, str | None]] | None = None,
    previous_digest: str | None = None,
) -> dict[str, Any]:
    """Return unchanged vs new/revised ``(message_id, revision_id)`` pairs."""
    rows = membership if membership is not None else _snapshot_membership(
        session, corpus_id, snapshot_id
    )
    existing = _fact_pairs(session, corpus_id, snapshot_id)
    digest = _sender_digest(rows)
    sender_changed = previous_digest is not None and previous_digest != digest
    unchanged: list[tuple[str, str]] = []
    pending: list[tuple[str, str]] = []
    for message_id, revision_id, _sent_at, _sender_id in rows:
        pair = (message_id, revision_id)
        if pair in existing and not sender_changed:
            unchanged.append(pair)
        else:
            pending.append(pair)
    last = None if not rows else (rows[-1][0], rows[-1][1], rows[-1][2])
    return {
        "membership": len(rows),
        "unchanged": unchanged,
        "pending": pending,
        "last": last,
        "sender_digest": digest,
        "sender_changed": sender_changed,
    }


def _copy_tone_fact(row: SnapshotToneFact, snapshot_id: str) -> SnapshotToneFact:
    return SnapshotToneFact(
        snapshot_id=snapshot_id,
        message_id=row.message_id,
        revision_id=row.revision_id,
        corpus_id=row.corpus_id,
        cue_version=row.cue_version,
        codebook_version=row.codebook_version,
        cues=row.cues,
        cue_class=row.cue_class,
        talk_id=row.talk_id,
        activity_day=row.activity_day,
        answers_message_id=row.answers_message_id,
        answers_basis=row.answers_basis,
        next_message_id=row.next_message_id,
        next_gap_seconds=row.next_gap_seconds,
        next_turn_missing=row.next_turn_missing,
        before_class=row.before_class,
        after_class=row.after_class,
        feeling=row.feeling,
        feeling_whose=row.feeling_whose,
        feeling_negated=row.feeling_negated,
        ellipsis=row.ellipsis,
        elong=row.elong,
        dimin=row.dimin,
        codeswitch=row.codeswitch,
        deadpan_candidate=row.deadpan_candidate,
        target_present=row.target_present,
    )


def _copy_sign_use(row: SnapshotSignUse, snapshot_id: str) -> SnapshotSignUse:
    return SnapshotSignUse(
        snapshot_id=snapshot_id,
        message_id=row.message_id,
        sign_key=row.sign_key,
        ordinal=row.ordinal,
        corpus_id=row.corpus_id,
        revision_id=row.revision_id,
        sign_kind=row.sign_kind,
        place=row.place,
        run_length=row.run_length,
        start_codepoint=row.start_codepoint,
        end_codepoint=row.end_codepoint,
        sign_version=row.sign_version,
    )


def _prefix_superset_donor(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    current_pairs: set[tuple[str, str]],
) -> str | None:
    """Return a prior done snapshot whose fact pairs are a subset of current membership."""
    snapshot = _require_snapshot(session, corpus_id, snapshot_id)
    candidates: list[str] = []
    if snapshot.parent_snapshot_id:
        candidates.append(snapshot.parent_snapshot_id)
    others = session.scalars(
        select(CorpusSnapshot.id)
        .where(
            CorpusSnapshot.corpus_id == corpus_id,
            CorpusSnapshot.id != snapshot_id,
        )
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )
    for other_id in others:
        if other_id not in candidates:
            candidates.append(other_id)
    for donor_id in candidates:
        donor = session.get(CorpusSnapshot, donor_id)
        if donor is None or donor.corpus_id != corpus_id:
            continue
        watermark = get_watermark(
            session, corpus_id, donor_id, "tone_facts", RULES_VERSION_TONE_FACTS
        )
        if watermark is None or watermark.status != "done":
            continue
        donor_pairs = _fact_pairs(session, corpus_id, donor_id)
        if donor_pairs and donor_pairs <= current_pairs:
            return donor_id
    return None


def _talk_index(
    rows: list[Any],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    by_external: dict[tuple[str, str], str] = {
        (row.conversation_id, row.external_id): row.message_id for row in rows
    }
    chat_messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=row.sent_at,
            text=row.own,
            reply_to=(
                by_external.get((row.conversation_id, row.reply_to_external_id))
                if row.reply_to_external_id
                else None
            ),
            topic=row.conversation_id,
            forwarded=row.forwarded,
        )
        for row in rows
    ]
    talks = group_talks(chat_messages)
    talk_of = {message_id: talk.id for talk in talks for message_id in talk.message_ids}
    talk_members: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        talk_members[talk_of.get(row.message_id, row.message_id)].append(row.message_id)
    return talk_of, talk_members


def _talk_neighbors(
    talk_members: dict[str, list[str]],
) -> tuple[dict[str, str | None], dict[str, str | None]]:
    previous_in_talk: dict[str, str | None] = {}
    next_in_talk: dict[str, str | None] = {}
    for members in talk_members.values():
        for index, message_id in enumerate(members):
            previous_in_talk[message_id] = members[index - 1] if index else None
            next_in_talk[message_id] = members[index + 1] if index + 1 < len(members) else None
    return previous_in_talk, next_in_talk


def _dirty_message_ids(
    pending_ids: set[str],
    talk_members: dict[str, list[str]],
    *,
    donor_talk_of: dict[str, str] | None = None,
    current_talk_of: dict[str, str] | None = None,
) -> set[str]:
    """Recompute new/revised messages and their immediate talk neighbors."""
    previous_in_talk, next_in_talk = _talk_neighbors(talk_members)
    dirty = set(pending_ids)
    for message_id in pending_ids:
        prior_id = previous_in_talk.get(message_id)
        nxt_id = next_in_talk.get(message_id)
        if prior_id:
            dirty.add(prior_id)
        if nxt_id:
            dirty.add(nxt_id)
    if donor_talk_of and current_talk_of:
        for message_id, talk_id in current_talk_of.items():
            prior_talk = donor_talk_of.get(message_id)
            if prior_talk is not None and prior_talk != talk_id:
                dirty.add(message_id)
    return dirty


def _write_tone_facts_for_messages(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_ids: set[str],
) -> int:
    """Recompute fact and sign rows for ``message_ids`` using the full snapshot talk context."""
    if not message_ids:
        return 0
    rows = _load_rows(session, corpus_id, snapshot_id)
    hour_counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            hour_counts[row.sent_at.astimezone(UTC).hour] += 1
    h0 = quietest_hour(hour_counts)
    by_external: dict[tuple[str, str], str] = {
        (row.conversation_id, row.external_id): row.message_id for row in rows
    }
    talk_of, talk_members = _talk_index(rows)
    lemma_df: Counter[str] = Counter()
    tokens_of: dict[str, list] = {}
    for row in rows:
        tokens = split_tokens(row.own)
        tokens_of[row.message_id] = tokens
        seen = {(token.lemma or token.key) for token in tokens if token.kind in {"word", "laugh"}}
        lemma_df.update(seen)
    message_count = max(len(rows), 1)
    cue_of: dict[str, Any] = {}
    like_of: dict[str, CueResultLike] = {}
    by_id = {row.message_id: row for row in rows}
    previous_in_talk: dict[str, str | None] = {}
    next_in_talk: dict[str, str | None] = {}
    for members in talk_members.values():
        for index, message_id in enumerate(members):
            previous_in_talk[message_id] = members[index - 1] if index else None
            next_in_talk[message_id] = members[index + 1] if index + 1 < len(members) else None
    for row in rows:
        prior_id = previous_in_talk.get(row.message_id)
        prior_text = by_id[prior_id].own if prior_id else None
        if row.forwarded or not row.own:
            cue_of[row.message_id] = None
            like_of[row.message_id] = CueResultLike("none", frozenset(), False)
            continue
        result = detect_cues(
            row.own,
            prior_text=prior_text,
            is_reply=bool(row.reply_to_external_id),
            lemma_df=dict(lemma_df),
            message_count=message_count,
        )
        cue_of[row.message_id] = result
        like_of[row.message_id] = CueResultLike(
            result.cue_class,
            result.names,
            row.own.strip().endswith("?") or "repair_ask" in result.names,
        )
    targets = _target_present_ids(session, corpus_id, snapshot_id)
    for chunk in _id_chunks(message_ids):
        session.execute(
            delete(SnapshotToneFact).where(
                SnapshotToneFact.snapshot_id == snapshot_id,
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.message_id.in_(chunk),
            )
        )
        session.execute(
            delete(SnapshotSignUse).where(
                SnapshotSignUse.snapshot_id == snapshot_id,
                SnapshotSignUse.corpus_id == corpus_id,
                SnapshotSignUse.message_id.in_(chunk),
            )
        )
    written = 0
    fact_rows: list[dict[str, Any]] = []
    sign_rows: list[dict[str, Any]] = []
    for row in rows:
        if row.message_id not in message_ids:
            continue
        result = cue_of[row.message_id]
        prior_id = previous_in_talk.get(row.message_id)
        nxt_id = next_in_talk.get(row.message_id)
        missing = nxt_id is None
        prior_like = like_of.get(prior_id) if prior_id else None
        nxt_like = like_of.get(nxt_id) if nxt_id else None
        nxt_row = by_id.get(nxt_id) if nxt_id else None
        gap = None
        if nxt_row is not None:
            gap = int((nxt_row.sent_at - row.sent_at).total_seconds())
        answers_id = None
        answers_basis = None
        if row.reply_to_external_id:
            answers_id = by_external.get((row.conversation_id, row.reply_to_external_id))
            answers_basis = "reply" if answers_id else None
        elif prior_id:
            answers_id = prior_id
            answers_basis = "talk"
        if row.forwarded or result is None:
            fact = SnapshotToneFact(
                snapshot_id=snapshot_id,
                message_id=row.message_id,
                revision_id=row.revision_id,
                corpus_id=corpus_id,
                cue_version=CUE_VERSION,
                codebook_version=CODEBOOK_VERSION,
                cues=0,
                cue_class="none",
                talk_id=talk_of.get(row.message_id, row.message_id),
                activity_day=activity_day(row.sent_at, h0),
                answers_message_id=answers_id,
                answers_basis=answers_basis,
                next_message_id=nxt_id,
                next_gap_seconds=gap,
                next_turn_missing=missing,
                before_class=_before_class(prior_like, bool(row.reply_to_external_id)),
                after_class=_after_class(nxt_like, missing),
                feeling=None,
                feeling_whose=None,
                feeling_negated=None,
                ellipsis=False,
                elong=False,
                dimin=False,
                codeswitch=False,
                deadpan_candidate=False,
                target_present=row.message_id in targets,
            )
        else:
            fact = SnapshotToneFact(
                snapshot_id=snapshot_id,
                message_id=row.message_id,
                revision_id=row.revision_id,
                corpus_id=corpus_id,
                cue_version=CUE_VERSION,
                codebook_version=CODEBOOK_VERSION,
                cues=result.cues,
                cue_class=result.cue_class,
                talk_id=talk_of.get(row.message_id, row.message_id),
                activity_day=activity_day(row.sent_at, h0),
                answers_message_id=answers_id,
                answers_basis=answers_basis,
                next_message_id=nxt_id,
                next_gap_seconds=gap,
                next_turn_missing=missing,
                before_class=_before_class(prior_like, bool(row.reply_to_external_id)),
                after_class=_after_class(nxt_like, missing),
                feeling=result.feeling.feeling,
                feeling_whose=result.feeling.whose,
                feeling_negated=result.feeling.negated,
                ellipsis=result.ellipsis,
                elong=result.elong,
                dimin=result.dimin,
                codeswitch=result.codeswitch,
                deadpan_candidate=result.deadpan_candidate,
                target_present=row.message_id in targets,
            )
        fact_rows.append(orm_row_dict(fact))
        written += 1
        if row.forwarded or not row.own:
            continue
        ordinals: dict[str, int] = defaultdict(int)
        for token in tokens_of[row.message_id]:
            sign_kind = _SIGN_KIND.get(token.kind)
            if sign_kind is None:
                continue
            key = token.key[:120]
            ordinal = ordinals[key]
            ordinals[key] += 1
            sign_rows.append(
                orm_row_dict(
                    SnapshotSignUse(
                        snapshot_id=snapshot_id,
                        message_id=row.message_id,
                        sign_key=key,
                        ordinal=ordinal,
                        corpus_id=corpus_id,
                        revision_id=row.revision_id,
                        sign_kind=sign_kind,
                        place=_place(token.start, len(row.own)),
                        run_length=max(1, token.end - token.start),
                        start_codepoint=token.start,
                        end_codepoint=token.end,
                        sign_version=SIGN_VERSION,
                    )
                )
            )
    bulk_insert_rows(session, SnapshotToneFact, fact_rows)
    bulk_insert_rows(session, SnapshotSignUse, sign_rows)
    session.flush()
    return written


def _load_copy_forward_rows(
    session: Session,
    corpus_id: str,
    donor_snapshot_id: str,
    keep_ids: set[str],
) -> tuple[list[SnapshotToneFact], list[SnapshotSignUse]]:
    if not keep_ids:
        return [], []
    facts: list[SnapshotToneFact] = []
    signs: list[SnapshotSignUse] = []
    for chunk in _id_chunks(keep_ids):
        facts.extend(
            session.scalars(
                select(SnapshotToneFact).where(
                    SnapshotToneFact.corpus_id == corpus_id,
                    SnapshotToneFact.snapshot_id == donor_snapshot_id,
                    SnapshotToneFact.message_id.in_(chunk),
                )
            )
        )
        signs.extend(
            session.scalars(
                select(SnapshotSignUse).where(
                    SnapshotSignUse.corpus_id == corpus_id,
                    SnapshotSignUse.snapshot_id == donor_snapshot_id,
                    SnapshotSignUse.message_id.in_(chunk),
                )
            )
        )
    return facts, signs


def _incremental_reuse_or_rebuild(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    membership: list[tuple[str, str, datetime, str | None]] | None = None,
    force_rebuild: bool = False,
) -> tuple[int, int, str | None]:
    rows_membership = membership if membership is not None else _snapshot_membership(
        session, corpus_id, snapshot_id
    )
    current_pairs = {
        (message_id, revision_id) for message_id, revision_id, _, _ in rows_membership
    }
    current_facts = _fact_pairs(session, corpus_id, snapshot_id)
    donor_id: str | None = None
    if force_rebuild:
        written = build_tone_facts(session, corpus_id, snapshot_id)
        return written, 0, None
    if current_facts:
        reusable_pairs = current_facts & current_pairs
        pending_ids = {
            message_id
            for message_id, revision_id in current_pairs
            if (message_id, revision_id) not in reusable_pairs
        }
        donor_id = snapshot_id
    else:
        donor_id = _prefix_superset_donor(session, corpus_id, snapshot_id, current_pairs)
        if donor_id is None:
            written = build_tone_facts(session, corpus_id, snapshot_id)
            return written, 0, None
        donor_pairs = _fact_pairs(session, corpus_id, donor_id)
        pending_ids = {
            message_id
            for message_id, revision_id in current_pairs
            if (message_id, revision_id) not in donor_pairs
        }
        reusable_pairs = donor_pairs & current_pairs
    rows = _load_rows(session, corpus_id, snapshot_id)
    current_h0 = _rows_quietest_hour(rows)
    if donor_id is not None and donor_id != snapshot_id:
        donor_h0 = _rows_quietest_hour(_load_rows(session, corpus_id, donor_id))
        if donor_h0 != current_h0:
            written = build_tone_facts(session, corpus_id, snapshot_id)
            return written, 0, None
    talk_of, talk_members = _talk_index(rows)
    donor_talk_of = {
        str(message_id): str(talk_id)
        for message_id, talk_id in session.execute(
            select(SnapshotToneFact.message_id, SnapshotToneFact.talk_id).where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == donor_id,
            )
        )
    }
    dirty_ids = _dirty_message_ids(
        pending_ids,
        talk_members,
        donor_talk_of=donor_talk_of,
        current_talk_of=talk_of,
    )
    keep_ids = {
        message_id
        for message_id, revision_id in reusable_pairs
        if message_id not in dirty_ids
    }
    donor_facts, donor_signs = _load_copy_forward_rows(
        session, corpus_id, donor_id, keep_ids
    )
    session.execute(
        delete(SnapshotToneFact).where(
            SnapshotToneFact.snapshot_id == snapshot_id,
            SnapshotToneFact.corpus_id == corpus_id,
        )
    )
    session.execute(
        delete(SnapshotSignUse).where(
            SnapshotSignUse.snapshot_id == snapshot_id,
            SnapshotSignUse.corpus_id == corpus_id,
        )
    )
    reused = 0
    copied_facts = []
    for row in donor_facts:
        copied_facts.append(orm_row_dict(_copy_tone_fact(row, snapshot_id)))
        reused += 1
    copied_signs = [orm_row_dict(_copy_sign_use(row, snapshot_id)) for row in donor_signs]
    bulk_insert_rows(session, SnapshotToneFact, copied_facts)
    bulk_insert_rows(session, SnapshotSignUse, copied_signs)
    session.flush()
    written = _write_tone_facts_for_messages(session, corpus_id, snapshot_id, dirty_ids)
    return written, reused, donor_id


def build_tone_facts_incremental(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    hardware_tier: str | None = None,
) -> dict[str, Any]:
    """On-demand incremental tone-facts helper. Never called from process lifespan."""
    budget = hardware_budget(hardware_tier)
    with COMPUTE_MUTEX:
        _sqlite_begin_immediate(session)
        snapshot = _require_snapshot(session, corpus_id, snapshot_id)
        AnalysisResourceService(session).require_allowed(
            snapshot,
            TONE_FOUNDATION_RUN,
            batch_size=int(PROFILES[TONE_FOUNDATION_RUN].bounded_state["tone_batch_messages"]),
        )
        membership = _snapshot_membership(session, corpus_id, snapshot_id)
        plan = degradation_plan(len(membership), llm_available=False)
        previous = get_watermark(
            session, corpus_id, snapshot_id, "tone_facts", RULES_VERSION_TONE_FACTS
        )
        previous_digest = None
        if previous is not None and isinstance(previous.checkpoint, dict):
            stored = previous.checkpoint.get("sender_digest")
            previous_digest = str(stored) if stored else None
        delta = incremental_tone_delta(
            session,
            corpus_id,
            snapshot_id,
            membership=membership,
            previous_digest=previous_digest,
        )
        digest_stale = previous is not None and previous.status == "done" and (
            previous_digest is None or previous_digest != delta["sender_digest"]
        )
        if (
            previous is not None
            and previous.status == "done"
            and not delta["pending"]
            and not digest_stale
            and plan["status"] == "done"
        ):
            return {
                "status": "done",
                "written": 0,
                "reused": len(delta["unchanged"]),
                "hardware_tier": budget.hardware_tier,
                "degradation": plan,
                "watermark_id": previous.id,
            }
        if (
            plan["status"] in {"partial", "bounded"}
            and previous is not None
            and previous.status == "done"
            and not digest_stale
        ):
            kept = advance_watermark(
                session,
                corpus_id,
                snapshot_id,
                "tone_facts",
                RULES_VERSION_TONE_FACTS,
                last_message_id=previous.last_message_id,
                last_sent_at=previous.last_sent_at,
                status=plan["status"],
                checkpoint={
                    "kept_done": True,
                    "membership": len(membership),
                    "sender_digest": delta["sender_digest"],
                },
                hardware_tier=budget.hardware_tier,
            )
            return {
                "status": plan["status"],
                "written": 0,
                "reused": len(delta["unchanged"]),
                "kept_previous_done": True,
                "hardware_tier": budget.hardware_tier,
                "degradation": plan,
                "watermark_id": kept.id,
            }
        written, reused, donor_id = _incremental_reuse_or_rebuild(
            session,
            corpus_id,
            snapshot_id,
            membership=membership,
            force_rebuild=bool(delta["sender_changed"] or digest_stale),
        )
        last = delta["last"]
        status = "done" if plan["status"] == "done" else plan["status"]
        watermark = advance_watermark(
            session,
            corpus_id,
            snapshot_id,
            "tone_facts",
            RULES_VERSION_TONE_FACTS,
            last_message_id=None if last is None else last[0],
            last_sent_at=None if last is None else last[2],
            status=status,
            checkpoint={
                "written": written,
                "reused": reused,
                "pending": len(delta["pending"]),
                "donor_snapshot_id": donor_id,
                "snapshot_manifest_hash": snapshot.manifest_hash,
                "cue_version": CUE_VERSION,
                "sign_version": SIGN_VERSION,
                "codebook_version": CODEBOOK_VERSION,
                "sender_digest": delta["sender_digest"],
            },
            hardware_tier=budget.hardware_tier,
        )
        return {
            "status": status,
            "written": written,
            "reused": reused,
            "donor_snapshot_id": donor_id,
            "hardware_tier": budget.hardware_tier,
            "degradation": plan,
            "watermark_id": watermark.id,
        }


def enqueue_llm_job(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    lane: str,
    message_id: str,
    revision_id: str,
    *,
    checkpoint: dict[str, Any] | None = None,
) -> LlmJobQueue:
    _require_lane(lane)
    if lane not in LLM_LANES:
        raise ValueError(f"lane {lane} is not an LLM queue lane")
    _require_snapshot(session, corpus_id, snapshot_id)
    revision = session.get(MessageRevision, revision_id)
    message = session.get(Message, message_id)
    if revision is None or message is None or revision.message_id != message.id:
        raise ComputeOwnershipError("message revision not found")
    membership = session.scalar(
        select(SnapshotMessageRevision.id).where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id == message_id,
            SnapshotMessageRevision.revision_id == revision_id,
        )
    )
    if membership is None:
        raise ComputeOwnershipError("revision is not in snapshot")
    existing = session.scalar(
        select(LlmJobQueue).where(
            LlmJobQueue.corpus_id == corpus_id,
            LlmJobQueue.snapshot_id == snapshot_id,
            LlmJobQueue.lane == lane,
            LlmJobQueue.message_id == message_id,
            LlmJobQueue.revision_id == revision_id,
        )
    )
    if existing is not None:
        return existing
    now = _utcnow()
    job = LlmJobQueue(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        lane=lane,
        message_id=message_id,
        revision_id=revision_id,
        status="pending",
        attempt=0,
        checkpoint=checkpoint,
        error_code=None,
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    session.flush()
    return job


def claim_llm_job(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    lane: str,
    *,
    force_llm: bool = False,
    hardware_tier: str | None = None,
    lease_seconds: float | None = None,
) -> LlmJobQueue | None:
    _require_lane(lane)
    _require_snapshot(session, corpus_id, snapshot_id)
    budget = hardware_budget(hardware_tier)
    if lane in LLM_LANES and not budget.t2_enabled_by_default and not force_llm:
        return None
    timeout = (
        float(budget.llm_item_timeout_seconds) if lease_seconds is None else float(lease_seconds)
    )
    now = _utcnow()
    cutoff = now - timedelta(seconds=max(timeout, 0.0))
    candidates = list(
        session.scalars(
            select(LlmJobQueue)
            .where(
                LlmJobQueue.corpus_id == corpus_id,
                LlmJobQueue.snapshot_id == snapshot_id,
                LlmJobQueue.lane == lane,
                LlmJobQueue.status.in_(tuple(QUEUE_OPEN_STATUSES | {"running"})),
            )
            .order_by(LlmJobQueue.created_at, LlmJobQueue.id)
        )
    )
    for job in candidates:
        if job.status == "running":
            updated = _as_utc(job.updated_at)
            if updated > cutoff:
                continue
            expected_status = "running"
        elif job.status in QUEUE_OPEN_STATUSES:
            expected_status = job.status
        else:
            continue
        claimed = session.execute(
            update(LlmJobQueue)
            .where(
                LlmJobQueue.id == job.id,
                LlmJobQueue.corpus_id == corpus_id,
                LlmJobQueue.snapshot_id == snapshot_id,
                LlmJobQueue.status == expected_status,
            )
            .values(
                status="running",
                attempt=int(job.attempt or 0) + 1,
                updated_at=now,
            )
        )
        if claimed.rowcount != 1:
            continue
        session.flush()
        session.refresh(job)
        return job
    return None


def complete_llm_job(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    job_id: str,
    *,
    checkpoint: dict[str, Any] | None = None,
) -> LlmJobQueue:
    job = _owned_job(session, corpus_id, snapshot_id, job_id)
    job.status = "done"
    job.checkpoint = checkpoint if checkpoint is not None else job.checkpoint
    job.error_code = None
    job.updated_at = _utcnow()
    session.flush()
    return job


def fail_llm_job(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    job_id: str,
    *,
    error_code: str,
    retry_cap: int = LLM_RETRY_CAP,
) -> LlmJobQueue:
    job = _owned_job(session, corpus_id, snapshot_id, job_id)
    job.error_code = error_code[:40]
    job.updated_at = _utcnow()
    if int(job.attempt or 0) < retry_cap:
        job.status = "pending"
    else:
        job.status = "failed"
    session.flush()
    return job


def skip_llm_job(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    job_id: str,
    *,
    error_code: str = "skipped",
) -> LlmJobQueue:
    job = _owned_job(session, corpus_id, snapshot_id, job_id)
    job.status = "skipped"
    job.error_code = error_code[:40]
    job.updated_at = _utcnow()
    session.flush()
    return job


def resume_llm_jobs(
    session: Session, corpus_id: str, snapshot_id: str, lane: str
) -> int:
    """Return interrupted ``running`` jobs to ``pending`` so a later claim can resume."""
    _require_lane(lane)
    _require_snapshot(session, corpus_id, snapshot_id)
    jobs = list(
        session.scalars(
            select(LlmJobQueue).where(
                LlmJobQueue.corpus_id == corpus_id,
                LlmJobQueue.snapshot_id == snapshot_id,
                LlmJobQueue.lane == lane,
                LlmJobQueue.status == "running",
            )
        )
    )
    now = _utcnow()
    for job in jobs:
        job.status = "pending"
        job.updated_at = now
    session.flush()
    return len(jobs)


def cancel_llm_jobs(
    session: Session, corpus_id: str, snapshot_id: str, lane: str
) -> int:
    _require_lane(lane)
    _require_snapshot(session, corpus_id, snapshot_id)
    jobs = list(
        session.scalars(
            select(LlmJobQueue).where(
                LlmJobQueue.corpus_id == corpus_id,
                LlmJobQueue.snapshot_id == snapshot_id,
                LlmJobQueue.lane == lane,
                LlmJobQueue.status.in_(("pending", "queued", "running")),
            )
        )
    )
    now = _utcnow()
    for job in jobs:
        job.status = "skipped"
        job.error_code = "cancelled"
        job.updated_at = now
    session.flush()
    return len(jobs)


def _owned_job(
    session: Session, corpus_id: str, snapshot_id: str, job_id: str
) -> LlmJobQueue:
    _require_snapshot(session, corpus_id, snapshot_id)
    job = session.get(LlmJobQueue, job_id)
    if job is None or job.corpus_id != corpus_id or job.snapshot_id != snapshot_id:
        raise ComputeOwnershipError("llm job not found in corpus snapshot")
    return job


def tone_run_fingerprint(
    corpus_id: str,
    snapshot_id: str,
    run_type: str,
    *,
    census_set_ids: Sequence[str] = (),
    seed: str = "",
    exclusion_epoch: int = 0,
) -> str:
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "run_type": run_type,
        "cue_version": CUE_VERSION,
        "sign_version": SIGN_VERSION,
        "codebook_version": CODEBOOK_VERSION,
        "census_set_ids": sorted(census_set_ids),
        "seed": seed,
        "exclusion_epoch": exclusion_epoch,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _canonical_payload(payload: dict[str, Any]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _unavailable_tone_payload(run_type: str, fact_count: int) -> dict[str, Any]:
    return {
        "schema": "hetaira.tone-artifact.v1",
        "artifact_kind": run_type,
        "status": "unavailable",
        "reason": "producer_not_available",
        "fact_count": fact_count,
        "on_demand": True,
    }


def compute_tone_artifact_payload(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_type: str,
    *,
    seed: str = "",
    census_set_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Compute a real tone artifact payload from available local producers."""
    build_tone_facts_incremental(session, corpus_id, snapshot_id)
    fact_count = int(
        session.scalar(
            select(func.count())
            .select_from(SnapshotToneFact)
            .where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == snapshot_id,
            )
        )
        or 0
    )
    base = {
        "schema": "hetaira.tone-artifact.v1",
        "artifact_kind": run_type,
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "fact_count": fact_count,
        "cue_version": CUE_VERSION,
        "sign_version": SIGN_VERSION,
        "codebook_version": CODEBOOK_VERSION,
        "census_set_ids": list(census_set_ids),
        "seed": seed,
        "on_demand": True,
    }
    if run_type == TONE_FOUNDATION_RUN:
        return {**base, "status": "done", "written_facts": fact_count}
    if run_type == "tone-census":
        if not snapshot_tone_facts_ready(session, corpus_id, snapshot_id):
            return {**base, "status": "unavailable", "reason": "tone_facts_not_ready"}
        lottery_seed = seed or "tone-census"
        selected, diagnostics = lottery_sample(
            session,
            corpus_id,
            snapshot_id,
            seed=lottery_seed,
            target_size=min(CENSUS_LOTTERY_TARGET, max(fact_count, 1)),
            cue_version=CUE_VERSION,
            codebook_version=CODEBOOK_VERSION,
        )
        units = [
            {
                "message_id": row["message_id"],
                "revision_id": row["revision_id"],
                "cue_class": row["cue_class"],
                "cues": row["cues"],
                "strata": row["strata"],
            }
            for row in selected
        ]
        return {
            **base,
            "status": "done",
            "units": units,
            "diagnostics": diagnostics,
        }
    if run_type == "tone-phrases":
        return {
            **base,
            "status": "done",
            "catchphrases": catchphrases(session, corpus_id, snapshot_id),
            "rituals": rituals(session, corpus_id, snapshot_id),
            "stories": stories(session, corpus_id, snapshot_id),
        }
    if run_type == "tone-lifecycle":
        return {
            **base,
            "status": "done",
            "lexical_lifecycle": lexical_lifecycle(session, corpus_id, snapshot_id),
        }
    if run_type == "tone-reactions":
        return {
            **base,
            "status": "done",
            "cards": community_reaction_cards(session, corpus_id, snapshot_id),
        }
    if run_type == "tone-signs":
        counts = {
            str(kind): int(count)
            for kind, count in session.execute(
                select(SnapshotSignUse.sign_kind, func.count())
                .where(
                    SnapshotSignUse.corpus_id == corpus_id,
                    SnapshotSignUse.snapshot_id == snapshot_id,
                )
                .group_by(SnapshotSignUse.sign_kind)
                .order_by(SnapshotSignUse.sign_kind)
            )
        }
        return {
            **base,
            "status": "done",
            "sign_kind_counts": counts,
            "glosses": list_glosses(session, corpus_id),
        }
    return {**base, **_unavailable_tone_payload(run_type, fact_count)}


def _persist_tone_artifact(
    session: Session,
    run: AnalysisRun,
    corpus_id: str,
    snapshot_id: str,
    payload: dict[str, Any],
) -> AnalyticalArtifact:
    encoded = _canonical_payload(payload)
    content_hash = hashlib.sha256(encoded.encode()).hexdigest()
    fingerprint = hashlib.sha256(f"{run.id}:{content_hash}".encode()).hexdigest()
    artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        run_id=run.id,
        artifact_type=run.run_type,
        analysis_version=TONE_ANALYSIS_VERSION,
        fingerprint=fingerprint,
        content_hash=content_hash,
        payload=payload,
        validity_report=None,
    )
    session.add(artifact)
    session.flush()
    return artifact


def start_tone_run(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_type: str,
    *,
    census_set_ids: Sequence[str] = (),
    seed: str = "",
    exclusion_epoch: int = 0,
    batch_size: int | None = None,
) -> AnalysisRun:
    """Start an on-demand tone run. A second concurrent start raises ``ToneRunConflict``."""
    if run_type not in TONE_RUN_TYPES:
        raise ValueError(f"unknown tone run type: {run_type}")
    snapshot = _require_snapshot(session, corpus_id, snapshot_id)
    resolved_batch_size = (
        batch_size
        if batch_size is not None
        else int(PROFILES[run_type].bounded_state["tone_batch_messages"])
    )
    resource_preflight = AnalysisResourceService(session).require_allowed(
        snapshot,
        run_type,
        batch_size=resolved_batch_size,
    )
    running = session.scalar(
        select(AnalysisRun.id)
        .join(CorpusSnapshot, CorpusSnapshot.id == AnalysisRun.snapshot_id)
        .where(
            CorpusSnapshot.corpus_id == corpus_id,
            AnalysisRun.snapshot_id == snapshot_id,
            AnalysisRun.run_type == run_type,
            AnalysisRun.status == "running",
        )
    )
    if running is not None:
        raise ToneRunConflict(f"{run_type} already running")
    fingerprint = tone_run_fingerprint(
        corpus_id,
        snapshot_id,
        run_type,
        census_set_ids=census_set_ids,
        seed=seed,
        exclusion_epoch=exclusion_epoch,
    )
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot_id,
        run_type=run_type,
        status="running",
        progress=0,
        started_at=datetime.now(UTC),
        configuration={
            "fingerprint": fingerprint,
            "corpus_id": corpus_id,
            "cue_version": CUE_VERSION,
            "sign_version": SIGN_VERSION,
            "codebook_version": CODEBOOK_VERSION,
            "census_set_ids": list(census_set_ids),
            "seed": seed,
            "exclusion_epoch": exclusion_epoch,
            "on_demand": True,
            "batch_size": resolved_batch_size,
            "resource_preflight": resource_preflight,
        },
    )
    session.add(run)
    session.flush()
    payload = compute_tone_artifact_payload(
        session,
        corpus_id,
        snapshot_id,
        run_type,
        seed=seed,
        census_set_ids=census_set_ids,
    )
    artifact = _persist_tone_artifact(session, run, corpus_id, snapshot_id, payload)
    run.configuration = {
        **run.configuration,
        "artifact_id": artifact.id,
        "content_hash": artifact.content_hash,
        "artifact_status": payload.get("status"),
        "fact_count": payload.get("fact_count"),
    }
    run.status = "completed"
    run.progress = 1
    run.completed_at = datetime.now(UTC)
    session.flush()
    return run


def replay_tone_run(session: Session, run: AnalysisRun) -> dict[str, Any]:
    snapshot = session.get(CorpusSnapshot, run.snapshot_id)
    if snapshot is None:
        raise LookupError("corpus snapshot not found")
    fingerprint = tone_run_fingerprint(
        snapshot.corpus_id,
        snapshot.id,
        run.run_type,
        census_set_ids=tuple(run.configuration.get("census_set_ids") or ()),
        seed=str(run.configuration.get("seed") or ""),
        exclusion_epoch=int(run.configuration.get("exclusion_epoch") or 0),
    )
    payload = compute_tone_artifact_payload(
        session,
        snapshot.corpus_id,
        snapshot.id,
        run.run_type,
        seed=str(run.configuration.get("seed") or ""),
        census_set_ids=tuple(run.configuration.get("census_set_ids") or ()),
    )
    fact_count = int(payload.get("fact_count") or 0)
    return {
        "schema": "hetaira.tone-run.v1",
        "run_type": run.run_type,
        "corpus_id": snapshot.corpus_id,
        "snapshot_id": snapshot.id,
        "fingerprint": fingerprint,
        "fact_count": fact_count,
        "cue_version": CUE_VERSION,
        "sign_version": SIGN_VERSION,
        "codebook_version": CODEBOOK_VERSION,
        "on_demand": True,
        "recomputed": True,
        "payload": payload,
        "content_hash": hashlib.sha256(_canonical_payload(payload).encode()).hexdigest(),
    }


def recalculate_tone_run(
    session: Session, corpus_id: str, snapshot_id: str, run_type: str
) -> AnalysisRun:
    return start_tone_run(session, corpus_id, snapshot_id, run_type)


def _invoke_handler_with_timeout(
    handler: Callable[[LlmJobQueue], dict[str, Any] | None],
    job: LlmJobQueue,
    timeout_seconds: float,
) -> dict[str, Any] | None:
    box: dict[str, Any] = {}

    def runner() -> None:
        try:
            box["value"] = handler(job)
        except Exception as exc:  # noqa: BLE001 — recorded by the consumer as a typed failure
            box["error"] = exc

    worker = threading.Thread(target=runner, daemon=True)
    worker.start()
    worker.join(max(timeout_seconds, 0.0))
    if worker.is_alive():
        raise TimeoutError("llm_item_timeout")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def llm_queue_consumer(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    lane: str,
    handler: Callable[[LlmJobQueue], dict[str, Any] | None],
    *,
    force_llm: bool = False,
    limit: int = LLM_CHECKPOINT_EVERY,
    timeout_seconds: float | None = None,
    hardware_tier: str | None = None,
) -> dict[str, int]:
    """Local-only consumer. Handler must not perform remote egress."""
    budget = hardware_budget(hardware_tier)
    timeout = (
        float(budget.llm_item_timeout_seconds)
        if timeout_seconds is None
        else float(timeout_seconds)
    )
    done = failed = skipped = 0
    for _ in range(max(limit, 0)):
        job = claim_llm_job(
            session,
            corpus_id,
            snapshot_id,
            lane,
            force_llm=force_llm,
            hardware_tier=hardware_tier,
            lease_seconds=timeout,
        )
        if job is None:
            break
        try:
            checkpoint = _invoke_handler_with_timeout(handler, job, timeout)
        except TimeoutError:
            fail_llm_job(
                session, corpus_id, snapshot_id, job.id, error_code="timeout"
            )
            failed += 1
            continue
        except Exception as exc:  # noqa: BLE001 — queue records a typed failure, never hangs
            fail_llm_job(session, corpus_id, snapshot_id, job.id, error_code=type(exc).__name__)
            failed += 1
            continue
        if checkpoint is None:
            skip_llm_job(
                session, corpus_id, snapshot_id, job.id, error_code="handler_skipped"
            )
            skipped += 1
            continue
        complete_llm_job(
            session, corpus_id, snapshot_id, job.id, checkpoint=checkpoint
        )
        done += 1
    return {"done": done, "failed": failed, "skipped": skipped}
