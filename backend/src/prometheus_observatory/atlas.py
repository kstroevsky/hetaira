"""P0.4 Continuing Threads, P1.3 Relationship Atlas (Pair View), and P1.4 Idea & Debate History.

Strict corpus/snapshot ownership, immutable versioned thread history, separated engagement vs
expressed-agreement dimensions, archive-bounded first observations, and P0.2 source anchors.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, desc, func, select, union
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from .identity import active_linked_clusters
from .investigations import (
    VALID_LENSES,
    InvestigationConflictError,
    InvestigationNotFoundError,
    InvestigationService,
    InvestigationValidationError,
)
from .models import (
    AnalysisRun,
    ComparisonArtifact,
    ContinuingThread,
    ContinuingThreadLink,
    ContinuingThreadMembership,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DiscourseRelation,
    InterpretationPlacement,
    InterpretationRevision,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageFact,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from .read_cache import (
    CachedJsonSpec,
    build_weak_etag,
    db_cache_identity,
    has_uncommitted_writes,
    read_snapshot_epochs,
    resolve_cached_json_dict,
)
from .snapshot_facts import ensure_snapshot_facts
from .workspace import sender_display_name

VALID_DEBATE_CATEGORIES = frozenset(
    {"fact", "definition", "evidence_standard", "value", "practical_tradeoff"}
)
VALID_TRANSITION_KINDS = frozenset(
    {
        "first_observed",
        "formulation",
        "objection",
        "distinction",
        "qualification",
        "revision",
        "repetition",
        "reuse_without_endorsement",
        "endorsement",
        "unresolved_branch",
        "context",
    }
)
VALID_MEMBERSHIP_STATUSES = frozenset({"primary", "plausible_alternative"})
VALID_LINK_KINDS = frozenset(
    {
        "native_reply",
        "explicit_reference",
        "cross_episode_continuation",
        "branch",
        "competing_continuation",
    }
)
VALID_LINK_REVIEW_STATUSES = frozenset({"provisional", "accepted", "rejected"})
VALID_REVIEW_DECISIONS = frozenset({"accepted", "rejected"})

AGREEING_DISCOURSE = frozenset(
    {"ACCEPTS", "AGREES_WITH", "SUPPORTS", "ENDORSES", "ACKNOWLEDGES"}
)
DISAGREEING_DISCOURSE = frozenset(
    {
        "REJECTS",
        "CONTRASTS",
        "CORRECTS",
        "DISAGREES_WITH",
        "CONTRADICTS",
        "CHALLENGES",
        "OBJECTS_TO",
    }
)
UNCERTAIN_OR_REPAIR_DISCOURSE = frozenset(
    {"CLARIFIES", "QUALIFIES", "REPAIRS", "QUESTIONS", "UNCERTAIN"}
)
LONG_GAP_HOURS = 24.0
SUBSTANTIVE_MIN_CHARS = 60


def canonical_pair_key(participant_a_id: str, participant_b_id: str) -> str:
    """Return canonical unordered dyad key '<min>:<max>' from two distinct participant IDs."""
    a = participant_a_id.strip()
    b = participant_b_id.strip()
    if not a or not b:
        raise InvestigationValidationError("Both participant IDs are required for a pair key.")
    if a == b:
        raise InvestigationValidationError(
            "A relationship pair requires two distinct participants."
        )
    first, second = sorted((a, b))
    return f"{first}:{second}"


def parse_pair_key(pair_key: str) -> tuple[str, str]:
    """Parse canonical '<id1>:<id2>' pair key, enforcing strict canonical ordering."""
    raw = pair_key.strip()
    if ":" not in raw:
        raise InvestigationValidationError(
            "pair subject_id must use canonical '<participant_a_id>:<participant_b_id>' format."
        )
    parts = raw.split(":")
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        raise InvestigationValidationError(
            "pair subject_id must contain exactly two non-empty participant IDs separated by ':'."
        )
    a, b = parts[0].strip(), parts[1].strip()
    if a == b:
        raise InvestigationValidationError("pair subject_id must name two distinct participants.")
    if a > b:
        raise InvestigationValidationError(
            f"pair subject_id '{raw}' must be canonically ordered as '{b}:{a}'."
        )
    return a, b


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_dt(value: datetime | None) -> str:
    if value is None:
        return ""
    return _as_utc(value).isoformat()


def _initials(name: str) -> str:
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _sender_identity_status(message: Message, participant: Participant | None) -> str:
    if participant is not None and message.sender_id is not None:
        return "resolved"
    return "unresolved"


@dataclass(frozen=True, slots=True)
class _AtlasPart:
    id: str
    display_name: str


@dataclass(frozen=True, slots=True)
class _AtlasTurnMeta:
    id: str
    conversation_id: str
    external_id: str
    sent_at: datetime
    reply_to_external_id: str | None
    sender_id: str | None
    revision_id: str
    is_service: bool = False
    source_tombstone: bool = False


class AtlasService:
    """Service for P0.4 Continuing Threads, P1.3 Relationship Atlas, and P1.4 Idea History."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _require_corpus(self, corpus_id: str) -> Corpus:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise InvestigationNotFoundError(f"Corpus '{corpus_id}' not found.")
        return corpus

    def _resolve_snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        self._require_corpus(corpus_id)
        if snapshot_id:
            snap = self.session.get(CorpusSnapshot, snapshot_id)
            if snap is None or snap.corpus_id != corpus_id:
                raise InvestigationNotFoundError(
                    f"Snapshot '{snapshot_id}' not found for corpus '{corpus_id}'."
                )
            return snap
        snap = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(desc(CorpusSnapshot.created_at), desc(CorpusSnapshot.id))
            .limit(1)
        )
        if snap is None:
            raise InvestigationNotFoundError(f"Corpus '{corpus_id}' has no imported snapshots.")
        return snap

    def _require_participant_exists(self, corpus_id: str, participant_id: str) -> str:
        found = self.session.scalar(
            select(Participant.id).where(
                Participant.id == participant_id,
                Participant.corpus_id == corpus_id,
            )
        )
        if found is None:
            raise InvestigationNotFoundError(
                f"Participant '{participant_id}' not found in corpus '{corpus_id}'."
            )
        return found

    def _require_participant(self, corpus_id: str, participant_id: str) -> _AtlasPart:
        row = self.session.execute(
            select(Participant.id, Participant.display_name).where(
                Participant.id == participant_id,
                Participant.corpus_id == corpus_id,
            )
        ).one_or_none()
        if row is None:
            raise InvestigationNotFoundError(
                f"Participant '{participant_id}' not found in corpus '{corpus_id}'."
            )
        return _AtlasPart(id=row[0], display_name=row[1])

    def _load_scoped_turn(
        self,
        corpus_id: str,
        snapshot_id: str,
        message_id: str,
        revision_id: str | None = None,
    ) -> tuple[Message, MessageRevision, Participant | None]:
        row = self.session.execute(
            select(Message, MessageRevision, Participant)
            .select_from(SnapshotMessageRevision)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == corpus_id,
                ),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == message_id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        ).one_or_none()
        if row is None:
            raise InvestigationValidationError(
                f"Message '{message_id}' does not belong to corpus '{corpus_id}' "
                f"snapshot '{snapshot_id}'."
            )
        msg, rev, participant = row
        if revision_id and rev.id != revision_id:
            raise InvestigationConflictError(
                "revision_mismatch",
                f"Requested revision '{revision_id}' does not match snapshot '{snapshot_id}' "
                f"revision '{rev.id}' for message '{message_id}'.",
            )
        return msg, rev, participant

    def _archive_bounds(self, corpus_id: str, snapshot_id: str) -> tuple[str | None, str | None]:
        row = self.session.execute(
            select(func.min(Message.sent_at), func.max(Message.sent_at))
            .select_from(SnapshotMessageRevision)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        ).one()
        return (
            _format_dt(row[0]) if row[0] is not None else None,
            _format_dt(row[1]) if row[1] is not None else None,
        )

    # ------------------------------------------------------------------
    # P0.4 Continuing Threads & P1.4 Idea / Debate History
    # ------------------------------------------------------------------

    def create_thread(
        self,
        corpus_id: str,
        *,
        snapshot_id: str,
        thread_key: str,
        title: str,
        memberships: list[dict[str, Any]],
        links: list[dict[str, Any]] | None = None,
        topic_summary: str = "",
        debate_category: str | None = None,
        reviewer: str = "operator",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        clean_key = thread_key.strip()
        clean_title = title.strip()
        if not clean_key:
            raise InvestigationValidationError("thread_key must not be empty.")
        if not clean_title:
            raise InvestigationValidationError("title must not be empty.")
        clean_cat = debate_category.strip() if debate_category else None
        if clean_cat is not None and clean_cat not in VALID_DEBATE_CATEGORIES:
            raise InvestigationValidationError(f"Unsupported debate_category '{clean_cat}'.")
        if not memberships:
            raise InvestigationValidationError("A continuing thread requires at least one message.")

        # Validate memberships strictly within (corpus_id, snapshot_id)
        validated_members: list[dict[str, Any]] = []
        member_turns: dict[str, tuple[Message, MessageRevision, Participant | None]] = {}
        seen_msg_ids: set[str] = set()
        for idx, item in enumerate(memberships):
            msg_id = str(item.get("message_id", "")).strip()
            req_rev = str(item["revision_id"]).strip() if item.get("revision_id") else None
            if not msg_id:
                raise InvestigationValidationError(f"memberships[{idx}] missing message_id.")
            if msg_id in seen_msg_ids:
                raise InvestigationValidationError(
                    f"Duplicate message_id '{msg_id}' within the same continuing thread."
                )
            seen_msg_ids.add(msg_id)
            msg, rev, participant = self._load_scoped_turn(corpus_id, snapshot.id, msg_id, req_rev)
            member_turns[msg.id] = (msg, rev, participant)

            ep_idx = int(item.get("episode_index", 1))
            if ep_idx < 1:
                raise InvestigationValidationError("episode_index must be >= 1.")
            transition = str(item.get("transition_kind") or "context").strip()
            if transition not in VALID_TRANSITION_KINDS:
                raise InvestigationValidationError(f"Unsupported transition_kind '{transition}'.")
            branch_label = str(item.get("branch_label") or "main").strip() or "main"
            mem_status = str(item.get("membership_status") or "primary").strip()
            if mem_status not in VALID_MEMBERSHIP_STATUSES:
                raise InvestigationValidationError(
                    f"Unsupported membership_status '{mem_status}'."
                )
            validated_members.append(
                {
                    "message_id": msg.id,
                    "revision_id": rev.id,
                    "sent_at": _as_utc(msg.sent_at),
                    "episode_index": ep_idx,
                    "transition_kind": transition,
                    "branch_label": branch_label,
                    "membership_status": mem_status,
                    "attribution_note": str(item.get("attribution_note") or "").strip(),
                }
            )

        # Deterministic chronological ordering within the thread
        validated_members.sort(key=lambda m: (m["sent_at"], m["episode_index"], m["message_id"]))
        for pos, m in enumerate(validated_members):
            m["position_in_thread"] = pos

        # Validate links strictly against member turns in the same snapshot
        validated_links: list[dict[str, Any]] = []
        seen_link_keys: set[tuple[str, str, str]] = set()
        for idx, raw_link in enumerate(links or []):
            src_id = str(raw_link.get("source_message_id", "")).strip()
            tgt_id = str(raw_link.get("target_message_id", "")).strip()
            if not src_id or not tgt_id:
                raise InvestigationValidationError(
                    f"links[{idx}] requires source_message_id and target_message_id."
                )
            if src_id == tgt_id:
                raise InvestigationValidationError("A thread link cannot reference the same turn.")
            if src_id not in member_turns or tgt_id not in member_turns:
                raise InvestigationValidationError(
                    "Both source_message_id and target_message_id must belong to "
                    "thread memberships."
                )
            link_kind = str(raw_link.get("link_kind") or "cross_episode_continuation").strip()
            if link_kind not in VALID_LINK_KINDS:
                raise InvestigationValidationError(f"Unsupported link_kind '{link_kind}'.")
            edge_key = (src_id, tgt_id, link_kind)
            if edge_key in seen_link_keys:
                raise InvestigationValidationError(
                    f"Duplicate thread link ({src_id} -> {tgt_id}, {link_kind})."
                )
            seen_link_keys.add(edge_key)

            rev_status = str(raw_link.get("review_status") or "").strip()
            if not rev_status:
                rev_status = "accepted" if link_kind == "native_reply" else "provisional"
            if rev_status not in VALID_LINK_REVIEW_STATUSES:
                raise InvestigationValidationError(f"Unsupported review_status '{rev_status}'.")

            src_msg, src_rev, _ = member_turns[src_id]
            tgt_msg, tgt_rev, _ = member_turns[tgt_id]
            gap_hours = round(
                abs((_as_utc(src_msg.sent_at) - _as_utc(tgt_msg.sent_at)).total_seconds())
                / 3600.0,
                3,
            )
            prov = raw_link.get("provenance")
            if prov is None:
                prov = {"origin": "source_native" if link_kind == "native_reply" else "curated"}
            elif not isinstance(prov, dict):
                raise InvestigationValidationError("link provenance must be a JSON object.")

            validated_links.append(
                {
                    "source_message_id": src_msg.id,
                    "source_revision_id": src_rev.id,
                    "target_message_id": tgt_msg.id,
                    "target_revision_id": tgt_rev.id,
                    "link_kind": link_kind,
                    "evidence_rationale": str(raw_link.get("evidence_rationale") or "").strip(),
                    "time_gap_hours": gap_hours,
                    "provenance": prov,
                    "review_status": rev_status,
                    "reviewer": (
                        str(raw_link.get("reviewer") or reviewer).strip()
                        if rev_status in VALID_REVIEW_DECISIONS
                        else None
                    ),
                    "reviewed_at": now_utc() if rev_status in VALID_REVIEW_DECISIONS else None,
                    "review_note": str(raw_link.get("review_note") or "").strip(),
                }
            )

        membership_hash = _canonical_hash(
            [
                {
                    "message_id": m["message_id"],
                    "revision_id": m["revision_id"],
                    "episode_index": m["episode_index"],
                    "transition_kind": m["transition_kind"],
                    "branch_label": m["branch_label"],
                    "membership_status": m["membership_status"],
                }
                for m in validated_members
            ]
        )
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "thread_key": clean_key,
                "title": clean_title,
                "topic_summary": topic_summary.strip(),
                "debate_category": clean_cat,
                "membership_hash": membership_hash,
                "links": [
                    {
                        "source_message_id": lk["source_message_id"],
                        "target_message_id": lk["target_message_id"],
                        "link_kind": lk["link_kind"],
                        "review_status": lk["review_status"],
                        "evidence_rationale": lk["evidence_rationale"],
                    }
                    for lk in sorted(
                        validated_links,
                        key=lambda x: (
                            x["source_message_id"],
                            x["target_message_id"],
                            x["link_kind"],
                        ),
                    )
                ],
            }
        )

        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(ContinuingThread).where(
                    ContinuingThread.corpus_id == corpus_id,
                    ContinuingThread.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return self.get_thread(corpus_id, existing.id)

        latest_existing = self.session.scalar(
            select(ContinuingThread)
            .where(
                ContinuingThread.corpus_id == corpus_id,
                ContinuingThread.thread_key == clean_key,
            )
            .order_by(desc(ContinuingThread.version))
            .limit(1)
        )
        next_version = (latest_existing.version + 1) if latest_existing is not None else 1
        predecessor_id = latest_existing.id if latest_existing is not None else None

        thread = ContinuingThread(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            thread_key=clean_key,
            version=next_version,
            predecessor_id=predecessor_id,
            title=clean_title,
            topic_summary=topic_summary.strip(),
            debate_category=clean_cat,
            status="active",
            reviewer=reviewer.strip() or "operator",
            idempotency_key=clean_idem,
            membership_hash=membership_hash,
            content_hash=content_hash,
        )
        try:
            self.session.add(thread)
            self.session.flush()

            for m in validated_members:
                self.session.add(
                    ContinuingThreadMembership(
                        id=new_id(),
                        thread_id=thread.id,
                        message_id=m["message_id"],
                        revision_id=m["revision_id"],
                        episode_index=m["episode_index"],
                        position_in_thread=m["position_in_thread"],
                        transition_kind=m["transition_kind"],
                        branch_label=m["branch_label"],
                        membership_status=m["membership_status"],
                        attribution_note=m["attribution_note"],
                    )
                )
            for lk in validated_links:
                self.session.add(
                    ContinuingThreadLink(
                        id=new_id(),
                        thread_id=thread.id,
                        source_message_id=lk["source_message_id"],
                        source_revision_id=lk["source_revision_id"],
                        target_message_id=lk["target_message_id"],
                        target_revision_id=lk["target_revision_id"],
                        link_kind=lk["link_kind"],
                        evidence_rationale=lk["evidence_rationale"],
                        time_gap_hours=lk["time_gap_hours"],
                        provenance=lk["provenance"],
                        review_status=lk["review_status"],
                        reviewer=lk["reviewer"],
                        reviewed_at=lk["reviewed_at"],
                        review_note=lk["review_note"],
                    )
                )
            if (
                latest_existing is not None
                and content_hash != latest_existing.content_hash
            ):
                InvestigationService(self.session).invalidate_dependency(
                    corpus_id,
                    dependency_type="continuing_thread",
                    dependency_key=clean_key,
                    previous_version_hash=latest_existing.content_hash,
                    new_version_hash=content_hash,
                    reason=(
                        f"Thread '{clean_key}' updated to v{next_version} "
                        f"(predecessor v{latest_existing.version})."
                    ),
                    actor=reviewer.strip() or "operator",
                )
            else:
                self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent ContinuingThread version or idempotency key conflict.",
            ) from exc
        return self.get_thread(corpus_id, thread.id)

    def review_thread_link(
        self,
        corpus_id: str,
        thread_id: str,
        link_id: str,
        *,
        decision: str,
        reviewer: str = "operator",
        reason: str = "",
        expected_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Append-only link review: creates immutable thread v+1 without mutating v."""
        self._require_corpus(corpus_id)
        clean_decision = decision.strip()
        if clean_decision not in VALID_REVIEW_DECISIONS:
            raise InvestigationValidationError(
                f"decision must be one of {sorted(VALID_REVIEW_DECISIONS)}."
            )
        clean_reviewer = reviewer.strip() or "operator"
        clean_reason = reason.strip()

        thread = self.session.scalar(
            select(ContinuingThread).where(
                ContinuingThread.id == thread_id,
                ContinuingThread.corpus_id == corpus_id,
            )
        )
        if thread is None:
            raise InvestigationNotFoundError(
                f"ContinuingThread '{thread_id}' not found in corpus '{corpus_id}'."
            )

        links = list(
            self.session.scalars(
                select(ContinuingThreadLink)
                .where(ContinuingThreadLink.thread_id == thread.id)
                .order_by(ContinuingThreadLink.created_at.asc(), ContinuingThreadLink.id.asc())
            )
        )
        target_link = next((lk for lk in links if lk.id == link_id), None)
        if target_link is None:
            raise InvestigationNotFoundError(
                f"ContinuingThreadLink '{link_id}' not found in thread '{thread.id}'."
            )

        members = list(
            self.session.scalars(
                select(ContinuingThreadMembership)
                .where(ContinuingThreadMembership.thread_id == thread.id)
                .order_by(ContinuingThreadMembership.position_in_thread.asc())
            )
        )

        new_links_payload: list[dict[str, Any]] = []
        now = now_utc()
        for lk in links:
            is_target = lk.id == target_link.id
            new_links_payload.append(
                {
                    "source_message_id": lk.source_message_id,
                    "source_revision_id": lk.source_revision_id,
                    "target_message_id": lk.target_message_id,
                    "target_revision_id": lk.target_revision_id,
                    "link_kind": lk.link_kind,
                    "evidence_rationale": lk.evidence_rationale,
                    "time_gap_hours": lk.time_gap_hours,
                    "provenance": dict(lk.provenance or {}),
                    "review_status": clean_decision if is_target else lk.review_status,
                    "reviewer": clean_reviewer if is_target else lk.reviewer,
                    "reviewed_at": now if is_target else lk.reviewed_at,
                    "review_note": clean_reason if is_target else lk.review_note,
                }
            )

        new_content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "snapshot_id": thread.snapshot_id,
                "thread_key": thread.thread_key,
                "title": thread.title,
                "topic_summary": thread.topic_summary,
                "debate_category": thread.debate_category,
                "membership_hash": thread.membership_hash,
                "links": [
                    {
                        "source_message_id": lk["source_message_id"],
                        "target_message_id": lk["target_message_id"],
                        "link_kind": lk["link_kind"],
                        "review_status": lk["review_status"],
                        "evidence_rationale": lk["evidence_rationale"],
                    }
                    for lk in sorted(
                        new_links_payload,
                        key=lambda x: (
                            x["source_message_id"],
                            x["target_message_id"],
                            x["link_kind"],
                        ),
                    )
                ],
            }
        )

        # Check idempotency BEFORE stale-version check so network retries replay v+1 cleanly!
        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(ContinuingThread).where(
                    ContinuingThread.corpus_id == corpus_id,
                    ContinuingThread.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if (
                    existing.content_hash != new_content_hash
                    or existing.predecessor_id != thread.id
                ):
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return self.get_thread(corpus_id, existing.id)

        latest = self.session.scalar(
            select(ContinuingThread)
            .where(
                ContinuingThread.corpus_id == corpus_id,
                ContinuingThread.thread_key == thread.thread_key,
            )
            .order_by(desc(ContinuingThread.version))
            .limit(1)
        )
        assert latest is not None
        if latest.id != thread.id or (
            expected_version is not None and latest.version != expected_version
        ):
            raise InvestigationConflictError(
                "stale_thread_version",
                f"Thread '{thread.thread_key}' is at version {latest.version}; "
                f"cannot review older version {thread.version}.",
            )

        new_thread = ContinuingThread(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=thread.snapshot_id,
            thread_key=thread.thread_key,
            version=thread.version + 1,
            predecessor_id=thread.id,
            title=thread.title,
            topic_summary=thread.topic_summary,
            debate_category=thread.debate_category,
            status=thread.status,
            reviewer=clean_reviewer,
            idempotency_key=clean_idem,
            membership_hash=thread.membership_hash,
            content_hash=new_content_hash,
        )
        try:
            self.session.add(new_thread)
            self.session.flush()

            for m in members:
                self.session.add(
                    ContinuingThreadMembership(
                        id=new_id(),
                        thread_id=new_thread.id,
                        message_id=m.message_id,
                        revision_id=m.revision_id,
                        episode_index=m.episode_index,
                        position_in_thread=m.position_in_thread,
                        transition_kind=m.transition_kind,
                        branch_label=m.branch_label,
                        membership_status=m.membership_status,
                        attribution_note=m.attribution_note,
                    )
                )
            for lk in new_links_payload:
                self.session.add(
                    ContinuingThreadLink(
                        id=new_id(),
                        thread_id=new_thread.id,
                        source_message_id=lk["source_message_id"],
                        source_revision_id=lk["source_revision_id"],
                        target_message_id=lk["target_message_id"],
                        target_revision_id=lk["target_revision_id"],
                        link_kind=lk["link_kind"],
                        evidence_rationale=lk["evidence_rationale"],
                        time_gap_hours=lk["time_gap_hours"],
                        provenance=lk["provenance"],
                        review_status=lk["review_status"],
                        reviewer=lk["reviewer"],
                        reviewed_at=lk["reviewed_at"],
                        review_note=lk["review_note"],
                    )
                )

            if new_content_hash != thread.content_hash:
                invalidation_reason = (
                    clean_reason
                    or f"Thread '{thread.thread_key}' link reviewed as '{clean_decision}' "
                    f"(v{thread.version} -> v{new_thread.version})."
                )
                InvestigationService(self.session).invalidate_dependency(
                    corpus_id,
                    dependency_type="continuing_thread",
                    dependency_key=thread.thread_key,
                    previous_version_hash=thread.content_hash,
                    new_version_hash=new_thread.content_hash,
                    reason=invalidation_reason,
                    actor=clean_reviewer,
                )
            else:
                self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent thread link review version or idempotency conflict.",
            ) from exc
        return self.get_thread(corpus_id, new_thread.id)

    def _latest_threads_map(
        self, corpus_id: str, snapshot_id: str | None = None
    ) -> dict[str, ContinuingThread]:
        stmt = select(ContinuingThread).where(ContinuingThread.corpus_id == corpus_id)
        if snapshot_id is not None:
            stmt = stmt.where(ContinuingThread.snapshot_id == snapshot_id)
        rows = self.session.scalars(
            stmt.order_by(ContinuingThread.thread_key.asc(), desc(ContinuingThread.version))
        ).all()
        latest: dict[str, ContinuingThread] = {}
        for row in rows:
            if row.thread_key not in latest:
                latest[row.thread_key] = row
        return latest

    def list_threads(
        self, corpus_id: str, *, snapshot_id: str | None = None
    ) -> list[dict[str, Any]]:
        self._require_corpus(corpus_id)
        if snapshot_id is not None:
            self._resolve_snapshot(corpus_id, snapshot_id)
        latest = self._latest_threads_map(corpus_id, snapshot_id)
        if not latest:
            return []
        ordered_threads = sorted(latest.values(), key=lambda t: (t.created_at, t.thread_key))
        thread_ids = [t.id for t in ordered_threads]

        members_by_thread: dict[
            str, list[tuple[ContinuingThreadMembership, datetime]]
        ] = defaultdict(list)
        links_by_thread: dict[str, list[ContinuingThreadLink]] = defaultdict(list)
        for idx in range(0, len(thread_ids), 500):
            chunk = thread_ids[idx : idx + 500]
            for mem, sent_at in self.session.execute(
                select(ContinuingThreadMembership, Message.sent_at)
                .join(Message, Message.id == ContinuingThreadMembership.message_id)
                .where(ContinuingThreadMembership.thread_id.in_(chunk))
                .order_by(ContinuingThreadMembership.position_in_thread.asc())
            ).all():
                members_by_thread[mem.thread_id].append((mem, sent_at))
            for lk in self.session.scalars(
                select(ContinuingThreadLink).where(ContinuingThreadLink.thread_id.in_(chunk))
            ).all():
                links_by_thread[lk.thread_id].append(lk)

        summaries: list[dict[str, Any]] = []
        for thread in ordered_threads:
            member_rows = members_by_thread.get(thread.id, [])
            links = links_by_thread.get(thread.id, [])
            ep_bounds: dict[int, list[datetime]] = defaultdict(list)
            branches: set[str] = set()
            for mem, sent_at in member_rows:
                ep_bounds[mem.episode_index].append(_as_utc(sent_at))
                branches.add(mem.branch_label)

            # Match get_thread: compute max gap across BOTH inter-episode intervals AND
            # non-rejected cross-episode links.
            max_gap = max(
                (lk.time_gap_hours or 0.0 for lk in links if lk.review_status != "rejected"),
                default=0.0,
            )
            prev_end: datetime | None = None
            for ep_idx in sorted(ep_bounds):
                ep_start = min(ep_bounds[ep_idx])
                ep_end = max(ep_bounds[ep_idx])
                if prev_end is not None:
                    ep_gap = max(0.0, (ep_start - prev_end).total_seconds() / 3600.0)
                    max_gap = max(max_gap, ep_gap)
                prev_end = ep_end
            summaries.append(
                {
                    "id": thread.id,
                    "corpus_id": thread.corpus_id,
                    "snapshot_id": thread.snapshot_id,
                    "thread_key": thread.thread_key,
                    "version": thread.version,
                    "title": thread.title,
                    "topic_summary": thread.topic_summary,
                    "debate_category": thread.debate_category,
                    "status": thread.status,
                    "turn_count": len(member_rows),
                    "episode_count": len(ep_bounds),
                    "branch_count": len(branches),
                    "link_count": len(links),
                    "provisional_link_count": sum(
                        1 for lk in links if lk.review_status == "provisional"
                    ),
                    "max_gap_hours": round(max_gap, 2),
                    "has_long_gap": max_gap >= LONG_GAP_HOURS,
                    "content_hash": thread.content_hash,
                    "created_at": _format_dt(thread.created_at),
                }
            )
        return summaries

    def get_thread_by_key(
        self,
        corpus_id: str,
        thread_key: str,
        *,
        version: int | None = None,
        lens: str | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        if lens is not None and lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        stmt = select(ContinuingThread).where(
            ContinuingThread.corpus_id == corpus_id,
            ContinuingThread.thread_key == thread_key.strip(),
        )
        if version is not None:
            stmt = stmt.where(ContinuingThread.version == version)
        else:
            stmt = stmt.order_by(desc(ContinuingThread.version)).limit(1)
        thread = self.session.scalar(stmt)
        if thread is None:
            raise InvestigationNotFoundError(
                f"ContinuingThread '{thread_key}' (version={version}) not found in corpus "
                f"'{corpus_id}'."
            )
        return self.get_thread(corpus_id, thread.id, lens=lens)

    def get_thread(
        self, corpus_id: str, thread_id: str, *, lens: str | None = None
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        if lens is not None and lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        thread = self.session.scalar(
            select(ContinuingThread).where(
                ContinuingThread.id == thread_id,
                ContinuingThread.corpus_id == corpus_id,
            )
        )
        if thread is None:
            raise InvestigationNotFoundError(
                f"ContinuingThread '{thread_id}' not found in corpus '{corpus_id}'."
            )

        versions = list(
            self.session.scalars(
                select(ContinuingThread)
                .where(
                    ContinuingThread.corpus_id == corpus_id,
                    ContinuingThread.thread_key == thread.thread_key,
                )
                .order_by(ContinuingThread.version.asc())
            )
        )
        members = list(
            self.session.scalars(
                select(ContinuingThreadMembership)
                .where(ContinuingThreadMembership.thread_id == thread.id)
                .order_by(ContinuingThreadMembership.position_in_thread.asc())
            )
        )
        links = list(
            self.session.scalars(
                select(ContinuingThreadLink)
                .where(ContinuingThreadLink.thread_id == thread.id)
                .order_by(ContinuingThreadLink.created_at.asc(), ContinuingThreadLink.id.asc())
            )
        )

        # Interleaved multi-thread cross-references on the SAME corpus + snapshot (latest versions)
        other_latest = {
            k: v
            for k, v in self._latest_threads_map(corpus_id, thread.snapshot_id).items()
            if k != thread.thread_key
        }
        other_memberships_by_msg: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if other_latest:
            other_ids = [t.id for t in other_latest.values()]
            other_by_id = {t.id: t for t in other_latest.values()}
            other_rows = self.session.scalars(
                select(ContinuingThreadMembership).where(
                    ContinuingThreadMembership.thread_id.in_(other_ids),
                    ContinuingThreadMembership.message_id.in_([m.message_id for m in members]),
                )
            ).all()
            for om in other_rows:
                ot = other_by_id[om.thread_id]
                other_memberships_by_msg[om.message_id].append(
                    {
                        "thread_id": ot.id,
                        "thread_key": ot.thread_key,
                        "title": ot.title,
                        "version": ot.version,
                        "membership_status": om.membership_status,
                        "branch_label": om.branch_label,
                    }
                )

        # Hydrate turns with strict corpus/snapshot verification
        turns: list[dict[str, Any]] = []
        episodes_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
        branches_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        participant_roles: dict[str, dict[str, Any]] = {}
        separated_counts = {
            "attention_turns": len(members),
            "formulations": 0,
            "objections": 0,
            "distinctions": 0,
            "qualifications": 0,
            "revisions": 0,
            "repetitions": 0,
            "reuses_without_endorsement": 0,
            "endorsements": 0,
            "unresolved_branches": 0,
        }
        kind_to_counter = {
            "formulation": "formulations",
            "objection": "objections",
            "distinction": "distinctions",
            "qualification": "qualifications",
            "revision": "revisions",
            "repetition": "repetitions",
            "reuse_without_endorsement": "reuses_without_endorsement",
            "endorsement": "endorsements",
            "unresolved_branch": "unresolved_branches",
        }

        # Batch-load all member turns with strict corpus/snapshot verification (eliminating N+1)
        member_msg_ids = list(dict.fromkeys(m.message_id for m in members))
        scoped_turns_by_msg: dict[str, tuple[Message, MessageRevision, Participant | None]] = {}
        for idx in range(0, len(member_msg_ids), 500):
            chunk = member_msg_ids[idx : idx + 500]
            turn_rows = self.session.execute(
                select(Message, MessageRevision, Participant)
                .select_from(SnapshotMessageRevision)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .outerjoin(
                    Participant,
                    and_(
                        Participant.id == Message.sender_id,
                        Participant.corpus_id == corpus_id,
                    ),
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == thread.snapshot_id,
                    SnapshotMessageRevision.message_id.in_(chunk),
                    Conversation.corpus_id == corpus_id,
                    MessageRevision.message_id == Message.id,
                )
            ).all()
            for msg, rev, participant in turn_rows:
                scoped_turns_by_msg[msg.id] = (msg, rev, participant)

        for m in members:
            scoped_turn = scoped_turns_by_msg.get(m.message_id)
            if scoped_turn is None:
                raise InvestigationValidationError(
                    f"Message '{m.message_id}' does not belong to corpus '{corpus_id}' "
                    f"snapshot '{thread.snapshot_id}'."
                )
            msg, rev, participant = scoped_turn
            if m.revision_id and rev.id != m.revision_id:
                raise InvestigationConflictError(
                    "revision_mismatch",
                    f"Requested revision '{m.revision_id}' does not match snapshot "
                    f"'{thread.snapshot_id}' revision '{rev.id}' for message '{m.message_id}'.",
                )
            identity_status = _sender_identity_status(msg, participant)
            display_name = sender_display_name(msg, participant)
            if m.transition_kind in kind_to_counter:
                separated_counts[kind_to_counter[m.transition_kind]] += 1

            # Unresolved senders appear on turns in context, NEVER in person-level aggregates!
            if identity_status == "resolved" and participant is not None:
                entry = participant_roles.setdefault(
                    participant.id,
                    {
                        "participant_id": participant.id,
                        "display_name": participant.display_name,
                        "initials": _initials(participant.display_name),
                        "total_turns": 0,
                        "roles": defaultdict(int),
                    },
                )
                entry["total_turns"] += 1
                entry["roles"][m.transition_kind] += 1

            turn_payload = {
                "membership_id": m.id,
                "message_id": msg.id,
                "revision_id": rev.id,
                "external_id": msg.external_id,
                "conversation_id": msg.conversation_id,
                "sender_id": (
                    participant.id if identity_status == "resolved" and participant else None
                ),
                "sender_name": display_name,
                "sender_identity_status": identity_status,
                "sent_at": _format_dt(msg.sent_at),
                "text": rev.text,
                "text_hash": rev.text_hash,
                "episode_index": m.episode_index,
                "position_in_thread": m.position_in_thread,
                "transition_kind": m.transition_kind,
                "branch_label": m.branch_label,
                "membership_status": m.membership_status,
                "attribution_note": m.attribution_note,
                "also_in_threads": sorted(
                    other_memberships_by_msg.get(msg.id, []),
                    key=lambda x: x["thread_key"],
                ),
                "source_anchor": {
                    "corpus_id": corpus_id,
                    "snapshot_id": thread.snapshot_id,
                    "message_id": msg.id,
                    "revision_id": rev.id,
                },
            }
            turns.append(turn_payload)
            episodes_map[m.episode_index].append(turn_payload)
            branches_map[m.branch_label].append(turn_payload)

        # Build ordered episodes with explicit long-gap durations
        ordered_episodes: list[dict[str, Any]] = []
        prev_end: datetime | None = None
        for ep_idx in sorted(episodes_map):
            ep_turns = episodes_map[ep_idx]
            start_dt = _as_utc(datetime.fromisoformat(ep_turns[0]["sent_at"]))
            end_dt = _as_utc(datetime.fromisoformat(ep_turns[-1]["sent_at"]))
            gap_hours = (
                round(max(0.0, (start_dt - prev_end).total_seconds() / 3600.0), 2)
                if prev_end is not None
                else None
            )
            ordered_episodes.append(
                {
                    "episode_index": ep_idx,
                    "started_at": ep_turns[0]["sent_at"],
                    "ended_at": ep_turns[-1]["sent_at"],
                    "turn_count": len(ep_turns),
                    "gap_hours_since_previous": gap_hours,
                    "is_long_gap": bool(gap_hours is not None and gap_hours >= LONG_GAP_HOURS),
                    "turns": ep_turns,
                }
            )
            prev_end = end_dt

        branches_summary = [
            {
                "branch_label": label,
                "turn_count": len(b_turns),
                "has_unresolved": any(
                    t["transition_kind"] == "unresolved_branch" for t in b_turns
                ),
                "status": (
                    "unresolved"
                    if any(t["transition_kind"] == "unresolved_branch" for t in b_turns)
                    else "active"
                ),
                "first_seen_at": b_turns[0]["sent_at"],
                "last_seen_at": b_turns[-1]["sent_at"],
            }
            for label, b_turns in sorted(branches_map.items())
        ]

        archive_earliest, archive_latest = self._archive_bounds(corpus_id, thread.snapshot_id)
        first_observed_at = turns[0]["sent_at"] if turns else None

        serialized_links = [
            {
                "id": lk.id,
                "source_message_id": lk.source_message_id,
                "source_revision_id": lk.source_revision_id,
                "target_message_id": lk.target_message_id,
                "target_revision_id": lk.target_revision_id,
                "link_kind": lk.link_kind,
                "evidence_rationale": lk.evidence_rationale,
                "time_gap_hours": lk.time_gap_hours,
                "provenance": lk.provenance,
                "review_status": lk.review_status,
                "reviewer": lk.reviewer,
                "reviewed_at": _format_dt(lk.reviewed_at) if lk.reviewed_at else None,
                "review_note": lk.review_note,
            }
            for lk in links
        ]

        # Linked live interpretations placed on this idea/debate key
        live_claims = InvestigationService(self.session).list_live_claims(
            corpus_id,
            view_type="idea",
            subject_id=thread.thread_key,
            lens=lens,
        )

        contributions = [
            {
                "participant_id": item["participant_id"],
                "display_name": item["display_name"],
                "initials": item["initials"],
                "total_turns": item["total_turns"],
                "roles": dict(sorted(item["roles"].items())),
            }
            for item in sorted(
                participant_roles.values(),
                key=lambda x: (-x["total_turns"], x["display_name"]),
            )
        ]

        return {
            "id": thread.id,
            "corpus_id": thread.corpus_id,
            "snapshot_id": thread.snapshot_id,
            "thread_key": thread.thread_key,
            "version": thread.version,
            "latest_version": versions[-1].version if versions else thread.version,
            "predecessor_id": thread.predecessor_id,
            "title": thread.title,
            "topic_summary": thread.topic_summary,
            "debate_category": thread.debate_category,
            "status": thread.status,
            "reviewer": thread.reviewer,
            "membership_hash": thread.membership_hash,
            "content_hash": thread.content_hash,
            "created_at": _format_dt(thread.created_at),
            "first_observed_at": first_observed_at,
            "archive_earliest_at": archive_earliest,
            "archive_latest_at": archive_latest,
            "archive_bound_note": (
                "Первое наблюдаемое появление ограничено границами загруженного архива; "
                "разрывы между эпизодами отражают наблюдаемые интервалы в снимке."
            ),
            "separated_evidence_counts": separated_counts,
            "episodes": ordered_episodes,
            "branches": branches_summary,
            "turns": turns,
            "links": serialized_links,
            "participant_contributions": contributions,
            "versions": [
                {
                    "id": v.id,
                    "version": v.version,
                    "reviewer": v.reviewer,
                    "content_hash": v.content_hash,
                    "created_at": _format_dt(v.created_at),
                }
                for v in versions
            ],
            "live_claims": live_claims,
        }

    # ------------------------------------------------------------------
    # P1.3 Relationship Atlas (Pair View)
    # ------------------------------------------------------------------

    def _snapshot_turn_meta(
        self,
        corpus_id: str,
        snapshot_id: str,
    ) -> tuple[dict[str, _AtlasTurnMeta], dict[str, _AtlasPart]]:
        """Load lightweight snapshot turn metadata & corpus participants via scalar tuples.

        Avoids hydrating full ORM Message/MessageRevision entities, raw_metadata JSON blobs,
        and full-snapshot MessageRevision.text strings on large archives (100k+ messages).
        """
        part_rows = self.session.execute(
            select(Participant.id, Participant.display_name)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        ).all()
        part_by_id = {pid: _AtlasPart(id=pid, display_name=name) for pid, name in part_rows}

        rows = self.session.execute(
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.sent_at,
                Message.reply_to_external_id,
                Message.sender_id,
                MessageRevision.id,
                Message.message_type,
                Message.source_tombstone,
            )
            .select_from(SnapshotMessageRevision)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        ).all()
        turn_meta = {
            msg_id: _AtlasTurnMeta(
                id=msg_id,
                conversation_id=conv_id,
                external_id=ext_id,
                sent_at=sent_at,
                reply_to_external_id=reply_to_ext,
                sender_id=sender_id if sender_id in part_by_id else None,
                revision_id=rev_id,
                is_service=msg_type == "service",
                source_tombstone=bool(tombstone),
            )
            for (
                msg_id,
                conv_id,
                ext_id,
                sent_at,
                reply_to_ext,
                sender_id,
                rev_id,
                msg_type,
                tombstone,
            ) in rows
        }
        return turn_meta, part_by_id

    def _snapshot_explicit_replies_meta(
        self,
        snapshot_id: str,
        turn_meta: dict[str, _AtlasTurnMeta],
    ) -> list[tuple[str, str]]:
        """Return (source_message_id, target_message_id) explicit replies strictly in snapshot."""
        if not turn_meta:
            return []
        edges: set[tuple[str, str]] = set()
        src_smr = aliased(SnapshotMessageRevision)
        tgt_smr = aliased(SnapshotMessageRevision)
        rows = self.session.execute(
            select(ResponseRelation.source_message_id, ResponseRelation.target_message_id)
            .join(
                src_smr,
                and_(
                    src_smr.snapshot_id == snapshot_id,
                    src_smr.message_id == ResponseRelation.source_message_id,
                ),
            )
            .join(
                tgt_smr,
                and_(
                    tgt_smr.snapshot_id == snapshot_id,
                    tgt_smr.message_id == ResponseRelation.target_message_id,
                ),
            )
            .where(ResponseRelation.explicit.is_(True))
        ).all()
        for src_id, tgt_id in rows:
            if src_id != tgt_id and src_id in turn_meta and tgt_id in turn_meta:
                if turn_meta[src_id].source_tombstone or turn_meta[tgt_id].source_tombstone:
                    continue
                edges.add((src_id, tgt_id))

        # Also resolve native reply_to_external_id inside the same conversation & snapshot
        by_conv_ext: dict[tuple[str, str], str] = {
            (meta.conversation_id, meta.external_id): meta.id for meta in turn_meta.values()
        }
        for meta in turn_meta.values():
            if meta.reply_to_external_id:
                tgt_id = by_conv_ext.get((meta.conversation_id, meta.reply_to_external_id))
                if not tgt_id or tgt_id == meta.id:
                    continue
                if meta.source_tombstone or turn_meta[tgt_id].source_tombstone:
                    continue
                edges.add((meta.id, tgt_id))
        return sorted(edges)

    @staticmethod
    def _unresolved_parent_reply_count(turn_meta: dict[str, _AtlasTurnMeta]) -> int:
        by_conv_ext = {
            (meta.conversation_id, meta.external_id): meta for meta in turn_meta.values()
        }
        unresolved = 0
        for meta in turn_meta.values():
            parent_ext = meta.reply_to_external_id
            if not parent_ext:
                continue
            parent = by_conv_ext.get((meta.conversation_id, parent_ext))
            if parent is None or parent.source_tombstone:
                unresolved += 1
        return unresolved

    def _load_revision_texts(self, revision_ids: set[str]) -> dict[str, str]:
        """Fetch MessageRevision.text ONLY for targeted revision IDs in safe SQL chunks."""
        if not revision_ids:
            return {}
        ordered = sorted(revision_ids)
        texts: dict[str, str] = {}
        chunk_size = 500
        for idx in range(0, len(ordered), chunk_size):
            chunk = ordered[idx : idx + chunk_size]
            rows = self.session.execute(
                select(MessageRevision.id, MessageRevision.text).where(
                    MessageRevision.id.in_(chunk)
                )
            ).all()
            for rev_id, text in rows:
                texts[rev_id] = text
        return texts

    def list_pairs(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        payload, _etag = self.list_pairs_with_etag(
            corpus_id,
            snapshot_id=snapshot_id,
            limit=limit,
        )
        return payload

    def _allowed_snapshot_ids(self, corpus_id: str, snapshot: CorpusSnapshot) -> set[str]:
        """Return snapshot.id and its ancestor lineage within corpus_id (never future snapshots)."""
        snaps = list(
            self.session.scalars(
                select(CorpusSnapshot).where(CorpusSnapshot.corpus_id == corpus_id)
            )
        )
        by_id = {s.id: s for s in snaps}
        allowed: set[str] = set()
        curr_id: str | None = snapshot.id
        while curr_id and curr_id not in allowed and curr_id in by_id:
            allowed.add(curr_id)
            curr_id = by_id[curr_id].parent_snapshot_id
        descendants: set[str] = set()
        for s in snaps:
            walk = s.parent_snapshot_id
            seen_walk: set[str] = {s.id}
            while walk and walk not in seen_walk and walk in by_id:
                if walk == snapshot.id:
                    descendants.add(s.id)
                    break
                seen_walk.add(walk)
                walk = by_id[walk].parent_snapshot_id
        target_key = (_as_utc(snapshot.created_at), snapshot.id)
        for s in snaps:
            if s.id in allowed or s.id in descendants:
                continue
            if s.parent_snapshot_id is None and (_as_utc(s.created_at), s.id) < target_key:
                allowed.add(s.id)
        return allowed

    def list_pairs_cache_spec(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        limit: int = 50,
    ) -> CachedJsonSpec:
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        clamped_limit = max(1, min(limit, 200))
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (corpus_id, snapshot.id, epochs.base, epochs.claims, clamped_limit)
        etag = build_weak_etag("relationship-pairs-v2", *etag_parts)
        cache_key = ("relationship-pairs-v2", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_list_pairs(corpus_id, snapshot, limit=clamped_limit),
            verify_commit=lambda: (
                (after := read_snapshot_epochs(self.session, corpus_id, snapshot)).base
                == epochs.base
                and after.claims == epochs.claims
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="relationship-pairs-v2",
            l2_key_parts=etag_parts,
        )

    def list_pairs_with_etag(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        limit: int = 50,
    ) -> tuple[dict[str, Any], str]:
        spec = self.list_pairs_cache_spec(corpus_id, snapshot_id=snapshot_id, limit=limit)
        return resolve_cached_json_dict(spec), spec.etag

    def _compute_list_pairs(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        *,
        limit: int,
    ) -> dict[str, Any]:
        part_rows = self.session.execute(
            select(Participant.id, Participant.display_name)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        ).all()
        participants = [_AtlasPart(id=pid, display_name=name) for pid, name in part_rows]
        part_by_id = {p.id: p for p in participants}

        # Aggregate directed explicit reply pairs directly in SQL using DISTINCT UNION across
        # explicit ResponseRelation edges and native reply_to_external_id edges, enforcing
        # composite (corpus_id, snapshot_id, MessageRevision.message_id == Message.id) and
        # corpus-scoped resolved Participant joins without hydrating message rows in Python!
        src_smr = aliased(SnapshotMessageRevision)
        tgt_smr = aliased(SnapshotMessageRevision)
        src_msg = aliased(Message)
        tgt_msg = aliased(Message)
        src_conv = aliased(Conversation)
        tgt_conv = aliased(Conversation)
        src_rev = aliased(MessageRevision)
        tgt_rev = aliased(MessageRevision)
        src_part = aliased(Participant)
        tgt_part = aliased(Participant)

        q_rr = (
            select(
                src_msg.id.label("src_id"),
                tgt_msg.id.label("tgt_id"),
                src_part.id.label("src_pid"),
                tgt_part.id.label("tgt_pid"),
            )
            .select_from(ResponseRelation)
            .join(
                src_smr,
                and_(
                    src_smr.snapshot_id == snapshot.id,
                    src_smr.message_id == ResponseRelation.source_message_id,
                ),
            )
            .join(
                tgt_smr,
                and_(
                    tgt_smr.snapshot_id == snapshot.id,
                    tgt_smr.message_id == ResponseRelation.target_message_id,
                ),
            )
            .join(src_msg, src_msg.id == src_smr.message_id)
            .join(tgt_msg, tgt_msg.id == tgt_smr.message_id)
            .join(
                src_conv,
                and_(src_conv.id == src_msg.conversation_id, src_conv.corpus_id == corpus_id),
            )
            .join(
                tgt_conv,
                and_(tgt_conv.id == tgt_msg.conversation_id, tgt_conv.corpus_id == corpus_id),
            )
            .join(
                src_rev,
                and_(src_rev.id == src_smr.revision_id, src_rev.message_id == src_msg.id),
            )
            .join(
                tgt_rev,
                and_(tgt_rev.id == tgt_smr.revision_id, tgt_rev.message_id == tgt_msg.id),
            )
            .join(
                src_part,
                and_(src_part.id == src_msg.sender_id, src_part.corpus_id == corpus_id),
            )
            .join(
                tgt_part,
                and_(tgt_part.id == tgt_msg.sender_id, tgt_part.corpus_id == corpus_id),
            )
            .where(
                ResponseRelation.explicit.is_(True),
                src_msg.id != tgt_msg.id,
                src_part.id != tgt_part.id,
                src_msg.source_tombstone.is_(False),
                tgt_msg.source_tombstone.is_(False),
            )
        )

        src_smr2 = aliased(SnapshotMessageRevision)
        tgt_smr2 = aliased(SnapshotMessageRevision)
        src_msg2 = aliased(Message)
        tgt_msg2 = aliased(Message)
        src_conv2 = aliased(Conversation)
        src_rev2 = aliased(MessageRevision)
        tgt_rev2 = aliased(MessageRevision)
        src_part2 = aliased(Participant)
        tgt_part2 = aliased(Participant)

        q_native = (
            select(
                src_msg2.id.label("src_id"),
                tgt_msg2.id.label("tgt_id"),
                src_part2.id.label("src_pid"),
                tgt_part2.id.label("tgt_pid"),
            )
            .select_from(src_smr2)
            .join(src_msg2, src_msg2.id == src_smr2.message_id)
            .join(
                src_conv2,
                and_(src_conv2.id == src_msg2.conversation_id, src_conv2.corpus_id == corpus_id),
            )
            .join(
                src_rev2,
                and_(src_rev2.id == src_smr2.revision_id, src_rev2.message_id == src_msg2.id),
            )
            .join(
                src_part2,
                and_(src_part2.id == src_msg2.sender_id, src_part2.corpus_id == corpus_id),
            )
            .join(
                tgt_msg2,
                and_(
                    tgt_msg2.conversation_id == src_msg2.conversation_id,
                    tgt_msg2.external_id == src_msg2.reply_to_external_id,
                    tgt_msg2.id != src_msg2.id,
                ),
            )
            .join(
                tgt_smr2,
                and_(tgt_smr2.snapshot_id == snapshot.id, tgt_smr2.message_id == tgt_msg2.id),
            )
            .join(
                tgt_rev2,
                and_(tgt_rev2.id == tgt_smr2.revision_id, tgt_rev2.message_id == tgt_msg2.id),
            )
            .join(
                tgt_part2,
                and_(tgt_part2.id == tgt_msg2.sender_id, tgt_part2.corpus_id == corpus_id),
            )
            .where(
                src_smr2.snapshot_id == snapshot.id,
                src_msg2.reply_to_external_id.is_not(None),
                src_msg2.reply_to_external_id != "",
                src_part2.id != tgt_part2.id,
                src_msg2.source_tombstone.is_(False),
                tgt_msg2.source_tombstone.is_(False),
            )
        )

        dedup_edges = union(q_rr, q_native).subquery()
        directed_rows = self.session.execute(
            select(
                dedup_edges.c.src_pid,
                dedup_edges.c.tgt_pid,
                func.count().label("cnt"),
            ).group_by(dedup_edges.c.src_pid, dedup_edges.c.tgt_pid)
        ).all()

        pair_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"a_to_b": 0, "b_to_a": 0, "total": 0}
        )
        for src_pid, tgt_pid, cnt in directed_rows:
            pkey = canonical_pair_key(src_pid, tgt_pid)
            a_id, _ = pkey.split(":")
            count_int = int(cnt)
            if src_pid == a_id:
                pair_counts[pkey]["a_to_b"] += count_int
            else:
                pair_counts[pkey]["b_to_a"] += count_int
            pair_counts[pkey]["total"] += count_int

        # Include pairs with live interpretations scoped strictly to `snapshot` + ancestors
        # (never leaking future-snapshot pair claims into historical snapshot pair lists).
        allowed_snaps = self._allowed_snapshot_ids(corpus_id, snapshot)
        claim_counts: dict[str, int] = defaultdict(int)
        if allowed_snaps:
            claim_rows = self.session.execute(
                select(InterpretationPlacement.subject_id, func.count())
                .join(
                    InterpretationRevision,
                    InterpretationRevision.id == InterpretationPlacement.active_revision_id,
                )
                .where(
                    InterpretationPlacement.corpus_id == corpus_id,
                    InterpretationPlacement.view_type == "pair",
                    InterpretationPlacement.subject_id.is_not(None),
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.snapshot_id.in_(allowed_snaps),
                )
                .group_by(InterpretationPlacement.subject_id)
            ).all()
            for subj_id, cnt in claim_rows:
                if subj_id:
                    claim_counts[subj_id] = int(cnt)
                    pair_counts.setdefault(subj_id, {"a_to_b": 0, "b_to_a": 0, "total": 0})

        ordered_keys = sorted(
            pair_counts.keys(),
            key=lambda k: (-pair_counts[k]["total"], -claim_counts[k], k),
        )[: max(1, min(limit, 200))]

        linked_clusters = active_linked_clusters(self.session, corpus_id)
        pairs: list[dict[str, Any]] = []
        for pkey in ordered_keys:
            parts = pkey.split(":")
            if len(parts) != 2:
                continue
            a_id, b_id = parts
            pa = part_by_id.get(a_id)
            pb = part_by_id.get(b_id)
            if pa is None or pb is None:
                continue
            counts = pair_counts[pkey]
            pairs.append(
                {
                    "pair_key": pkey,
                    "participant_a": {
                        "id": pa.id,
                        "display_name": pa.display_name,
                        "initials": _initials(pa.display_name),
                        "linked_accounts_count": max(
                            len(linked_clusters.get(pa.id, {pa.id})) - 1, 0
                        ),
                    },
                    "participant_b": {
                        "id": pb.id,
                        "display_name": pb.display_name,
                        "initials": _initials(pb.display_name),
                        "linked_accounts_count": max(
                            len(linked_clusters.get(pb.id, {pb.id})) - 1, 0
                        ),
                    },
                    "a_to_b_replies": counts["a_to_b"],
                    "b_to_a_replies": counts["b_to_a"],
                    "total_directed_replies": counts["total"],
                    "live_claim_count": claim_counts[pkey],
                }
            )

        turn_meta, _parts = self._snapshot_turn_meta(corpus_id, snapshot.id)
        unresolved_parent_replies = self._unresolved_parent_reply_count(turn_meta)
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "participants": [
                {
                    "id": p.id,
                    "display_name": p.display_name,
                    "initials": _initials(p.display_name),
                    "linked_accounts_count": max(
                        len(linked_clusters.get(p.id, {p.id})) - 1, 0
                    ),
                }
                for p in participants
            ],
            "pairs": pairs,
            "unresolved_parent_replies": unresolved_parent_replies,
        }

    def get_pair_atlas(
        self,
        corpus_id: str,
        participant_a_id: str,
        participant_b_id: str,
        *,
        snapshot_id: str | None = None,
        topic_thread_key: str | None = None,
        lens: str | None = None,
    ) -> dict[str, Any]:
        payload, _etag = self.get_pair_atlas_with_etag(
            corpus_id,
            participant_a_id,
            participant_b_id,
            snapshot_id=snapshot_id,
            topic_thread_key=topic_thread_key,
            lens=lens,
        )
        return payload

    def get_pair_atlas_cache_spec(
        self,
        corpus_id: str,
        participant_a_id: str,
        participant_b_id: str,
        *,
        snapshot_id: str | None = None,
        topic_thread_key: str | None = None,
        lens: str | None = None,
    ) -> CachedJsonSpec:
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        if lens is not None and lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        pkey = canonical_pair_key(participant_a_id, participant_b_id)
        a_id, b_id = pkey.split(":")
        self._require_participant_exists(corpus_id, a_id)
        self._require_participant_exists(corpus_id, b_id)
        # Preserve original topic_thread_key validation semantics BEFORE 304 negotiation so
        # unknown/whitespace thread keys always return 404 even with `If-None-Match: *`.
        if topic_thread_key:
            clean_topic: str | None = topic_thread_key.strip()
            if not clean_topic:
                raise InvestigationNotFoundError(
                    f"ContinuingThread '{topic_thread_key}' not found in snapshot '{snapshot.id}'."
                )
            thread_exists = self.session.scalar(
                select(ContinuingThread.id)
                .where(
                    ContinuingThread.corpus_id == corpus_id,
                    ContinuingThread.snapshot_id == snapshot.id,
                    ContinuingThread.thread_key == clean_topic,
                )
                .limit(1)
            )
            if thread_exists is None:
                raise InvestigationNotFoundError(
                    f"ContinuingThread '{topic_thread_key}' not found in snapshot '{snapshot.id}'."
                )
        else:
            clean_topic = None
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (
            corpus_id,
            snapshot.id,
            pkey,
            epochs.base,
            epochs.discourse,
            epochs.claims,
            clean_topic,
            lens,
        )
        etag = build_weak_etag("relationship-pair-atlas-v4", *etag_parts)
        cache_key = ("relationship-pair-atlas-v4", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_pair_atlas(
                corpus_id,
                snapshot,
                pkey=pkey,
                a_id=a_id,
                b_id=b_id,
                topic_thread_key=clean_topic,
                lens=lens,
            ),
            verify_commit=lambda: (
                (after := read_snapshot_epochs(self.session, corpus_id, snapshot)).base
                == epochs.base
                and after.discourse == epochs.discourse
                and after.claims == epochs.claims
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="relationship-pair-atlas-v4",
            l2_key_parts=etag_parts,
        )

    def get_pair_atlas_with_etag(
        self,
        corpus_id: str,
        participant_a_id: str,
        participant_b_id: str,
        *,
        snapshot_id: str | None = None,
        topic_thread_key: str | None = None,
        lens: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        spec = self.get_pair_atlas_cache_spec(
            corpus_id,
            participant_a_id,
            participant_b_id,
            snapshot_id=snapshot_id,
            topic_thread_key=topic_thread_key,
            lens=lens,
        )
        return resolve_cached_json_dict(spec), spec.etag

    def _compute_pair_atlas(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        *,
        pkey: str,
        a_id: str,
        b_id: str,
        topic_thread_key: str | None,
        lens: str | None,
    ) -> dict[str, Any]:
        # Lightweight metadata scan (no raw_metadata, no full-snapshot text hydration!)
        full_meta, part_by_id = self._snapshot_turn_meta(corpus_id, snapshot.id)
        pa = part_by_id.get(a_id) or self._require_participant(corpus_id, a_id)
        pb = part_by_id.get(b_id) or self._require_participant(corpus_id, b_id)
        full_edges = self._snapshot_explicit_replies_meta(snapshot.id, full_meta)

        latest_threads = self._latest_threads_map(corpus_id, snapshot.id)
        active_thread: ContinuingThread | None = None
        topic_member_ids: set[str] | None = None

        # Batch-load memberships for ALL latest snapshot threads in chunked queries (no N+1)
        members_by_thread: dict[str, list[ContinuingThreadMembership]] = defaultdict(list)
        if latest_threads:
            all_thread_ids = [t.id for t in latest_threads.values()]
            for start in range(0, len(all_thread_ids), 400):
                chunk = all_thread_ids[start : start + 400]
                for mem in self.session.scalars(
                    select(ContinuingThreadMembership).where(
                        ContinuingThreadMembership.thread_id.in_(chunk)
                    )
                ).all():
                    members_by_thread[mem.thread_id].append(mem)

        if topic_thread_key:
            active_thread = latest_threads.get(topic_thread_key.strip())
            if active_thread is None:
                raise InvestigationNotFoundError(
                    f"ContinuingThread '{topic_thread_key}' not found in snapshot '{snapshot.id}'."
                )
            topic_member_ids = {m.message_id for m in members_by_thread.get(active_thread.id, [])}
            scoped_meta = {mid: val for mid, val in full_meta.items() if mid in topic_member_ids}
            scoped_edges = [
                (s, t)
                for s, t in full_edges
                if s in topic_member_ids and t in topic_member_ids
            ]
        else:
            scoped_meta = full_meta
            scoped_edges = full_edges

        # Broader interaction baseline across the FULL snapshot (excluding unresolved senders)
        a_total_msgs = 0
        b_total_msgs = 0
        for meta in full_meta.values():
            if meta.is_service:
                continue
            if meta.sender_id == a_id:
                a_total_msgs += 1
            elif meta.sender_id == b_id:
                b_total_msgs += 1

        a_total_replies = 0
        b_total_replies = 0
        a_full_to_b = 0
        b_full_to_a = 0
        for src_id, tgt_id in full_edges:
            src_sid = full_meta[src_id].sender_id
            tgt_sid = full_meta[tgt_id].sender_id
            if src_sid == a_id:
                a_total_replies += 1
                if tgt_sid == b_id:
                    a_full_to_b += 1
            elif src_sid == b_id:
                b_total_replies += 1
                if tgt_sid == a_id:
                    b_full_to_a += 1

        # Directed engagement inside the active scope (full snapshot or topic_thread_key)
        a_to_b_edges: list[tuple[str, str]] = []
        b_to_a_edges: list[tuple[str, str]] = []
        pair_msg_ids: set[str] = set()
        latencies_a_to_b: list[float] = []
        latencies_b_to_a: list[float] = []
        pair_reply_rev_ids: list[str] = []

        for src_id, tgt_id in scoped_edges:
            src_meta = scoped_meta[src_id]
            tgt_meta = scoped_meta[tgt_id]
            if src_meta.sender_id is None or tgt_meta.sender_id is None:
                continue
            if src_meta.sender_id == a_id and tgt_meta.sender_id == b_id:
                delta_s = max(
                    0.0, (_as_utc(src_meta.sent_at) - _as_utc(tgt_meta.sent_at)).total_seconds()
                )
                a_to_b_edges.append((src_id, tgt_id))
                pair_msg_ids.update((src_id, tgt_id))
                latencies_a_to_b.append(delta_s)
                pair_reply_rev_ids.append(src_meta.revision_id)
            elif src_meta.sender_id == b_id and tgt_meta.sender_id == a_id:
                delta_s = max(
                    0.0, (_as_utc(src_meta.sent_at) - _as_utc(tgt_meta.sent_at)).total_seconds()
                )
                b_to_a_edges.append((src_id, tgt_id))
                pair_msg_ids.update((src_id, tgt_id))
                latencies_b_to_a.append(delta_s)
                pair_reply_rev_ids.append(src_meta.revision_id)

        # Build connected exchange chains among pair edges for initiations & sustained exchanges
        adj: dict[str, set[str]] = defaultdict(set)
        for s, t in [*a_to_b_edges, *b_to_a_edges]:
            adj[s].add(t)
            adj[t].add(s)

        visited: set[str] = set()
        a_initiations = 0
        b_initiations = 0
        sustained_exchanges = 0
        raw_episodes: list[tuple[_AtlasTurnMeta, _AtlasTurnMeta, int]] = []

        for mid in sorted(
            pair_msg_ids, key=lambda x: (_as_utc(scoped_meta[x].sent_at), x)
        ):
            if mid in visited:
                continue
            comp: list[str] = []
            stack = [mid]
            while stack:
                cur = stack.pop()
                if cur in visited:
                    continue
                visited.add(cur)
                comp.append(cur)
                stack.extend(adj[cur] - visited)
            comp.sort(key=lambda x: (_as_utc(scoped_meta[x].sent_at), x))
            first_meta = scoped_meta[comp[0]]
            last_meta = scoped_meta[comp[-1]]
            if first_meta.sender_id == a_id:
                a_initiations += 1
            elif first_meta.sender_id == b_id:
                b_initiations += 1
            if len(comp) >= 3:
                sustained_exchanges += 1
            raw_episodes.append((first_meta, last_meta, len(comp)))

        # Triad / third-party context: resolved third participant replying to or replied-to by
        # a message inside the pair's exchange chains within the same snapshot!
        raw_triads: list[tuple[str, _AtlasTurnMeta, _AtlasTurnMeta]] = []
        seen_triad_msgs: set[str] = set()
        for src_id, tgt_id in scoped_edges:
            src_meta = scoped_meta[src_id]
            tgt_meta = scoped_meta[tgt_id]
            if src_meta.sender_id is None or tgt_meta.sender_id is None:
                continue
            if tgt_id in pair_msg_ids and src_meta.sender_id not in {a_id, b_id}:
                if src_id not in seen_triad_msgs:
                    seen_triad_msgs.add(src_id)
                    raw_triads.append(("third_replied_to_pair", src_meta, tgt_meta))
            elif (
                src_id in pair_msg_ids
                and tgt_meta.sender_id not in {a_id, b_id}
                and tgt_id not in seen_triad_msgs
            ):
                seen_triad_msgs.add(tgt_id)
                raw_triads.append(("pair_replied_to_third", tgt_meta, src_meta))

        # SEPARATE DIMENSION: Expressed agreement / disagreement / uncertainty
        raw_alignment: list[tuple[str, dict[str, Any], str]] = []
        seen_alignment: set[tuple[str, str, str]] = set()

        # 1) Latest completed conversation-graph DiscourseRelation rows between A and B
        latest_cg_run_id = self.session.scalar(
            select(AnalysisRun.id)
            .where(
                AnalysisRun.snapshot_id == snapshot.id,
                AnalysisRun.status == "completed",
                AnalysisRun.id.in_(
                    select(DiscourseRelation.run_id).where(
                        DiscourseRelation.snapshot_id == snapshot.id
                    )
                ),
            )
            .order_by(desc(AnalysisRun.created_at), desc(AnalysisRun.id))
            .limit(1)
        )
        discourse_rows: list[DiscourseRelation] = []
        if latest_cg_run_id is not None and scoped_meta:
            src_smr = aliased(SnapshotMessageRevision)
            tgt_smr = aliased(SnapshotMessageRevision)
            src_msg = aliased(Message)
            tgt_msg = aliased(Message)
            discourse_rows = list(
                self.session.scalars(
                    select(DiscourseRelation)
                    .join(
                        src_smr,
                        and_(
                            src_smr.snapshot_id == snapshot.id,
                            src_smr.message_id == DiscourseRelation.source_message_id,
                            src_smr.revision_id == DiscourseRelation.source_revision_id,
                        ),
                    )
                    .join(
                        tgt_smr,
                        and_(
                            tgt_smr.snapshot_id == snapshot.id,
                            tgt_smr.message_id == DiscourseRelation.target_message_id,
                            tgt_smr.revision_id == DiscourseRelation.target_revision_id,
                        ),
                    )
                    .join(src_msg, src_msg.id == src_smr.message_id)
                    .join(tgt_msg, tgt_msg.id == tgt_smr.message_id)
                    .where(
                        DiscourseRelation.snapshot_id == snapshot.id,
                        DiscourseRelation.run_id == latest_cg_run_id,
                        DiscourseRelation.status != "rejected",
                        src_msg.sender_id.in_((a_id, b_id)),
                        tgt_msg.sender_id.in_((a_id, b_id)),
                        src_msg.sender_id != tgt_msg.sender_id,
                    )
                    .order_by(DiscourseRelation.created_at.asc(), DiscourseRelation.id.asc())
                ).all()
            )
        for rel in discourse_rows:
            src_meta = scoped_meta.get(rel.source_message_id)
            tgt_meta = scoped_meta.get(rel.target_message_id)
            if (
                src_meta is None
                or tgt_meta is None
                or src_meta.revision_id != rel.source_revision_id
                or tgt_meta.revision_id != rel.target_revision_id
                or src_meta.sender_id is None
                or tgt_meta.sender_id is None
                or {src_meta.sender_id, tgt_meta.sender_id} != {a_id, b_id}
            ):
                continue
            if rel.relation_type in AGREEING_DISCOURSE:
                bucket = "agreeing"
            elif rel.relation_type in DISAGREEING_DISCOURSE:
                bucket = "disagreeing"
            elif rel.relation_type in UNCERTAIN_OR_REPAIR_DISCOURSE:
                bucket = "uncertain"
            else:
                continue
            dedup_key = (bucket, src_meta.sender_id, src_meta.id)
            if dedup_key in seen_alignment:
                continue
            seen_alignment.add(dedup_key)
            src_part = part_by_id[src_meta.sender_id]
            tgt_part = part_by_id[tgt_meta.sender_id]
            raw_alignment.append(
                (
                    bucket,
                    {
                        "origin": "discourse_relation",
                        "relation_type": rel.relation_type,
                        "status": rel.status,
                        "speaker_id": src_part.id,
                        "speaker_name": src_part.display_name,
                        "target_speaker_id": tgt_part.id,
                        "target_speaker_name": tgt_part.display_name,
                        "message_id": src_meta.id,
                        "revision_id": src_meta.revision_id,
                        "sent_at": _format_dt(src_meta.sent_at),
                        "source_anchor": {
                            "corpus_id": corpus_id,
                            "snapshot_id": snapshot.id,
                            "message_id": src_meta.id,
                            "revision_id": src_meta.revision_id,
                        },
                    },
                    src_meta.revision_id,
                )
            )

        # 2) Reviewed ContinuingThread transitions between A and B inside this snapshot
        available_topics: list[dict[str, Any]] = []
        for th in latest_threads.values():
            th_mems = members_by_thread.get(th.id, [])
            senders = {
                full_meta[m.message_id].sender_id
                for m in th_mems
                if m.message_id in full_meta and full_meta[m.message_id].sender_id is not None
            }
            if a_id in senders and b_id in senders:
                available_topics.append(
                    {
                        "thread_key": th.thread_key,
                        "title": th.title,
                        "version": th.version,
                        "debate_category": th.debate_category,
                    }
                )

        threads_to_scan = (
            [active_thread] if active_thread is not None else list(latest_threads.values())
        )
        links_by_thread: dict[str, list[ContinuingThreadLink]] = defaultdict(list)
        if threads_to_scan:
            link_opts = {} if has_uncommitted_writes(self.session) else {"populate_existing": True}
            scan_ids = [t.id for t in threads_to_scan]
            for start in range(0, len(scan_ids), 400):
                chunk = scan_ids[start : start + 400]
                for lk in self.session.scalars(
                    select(ContinuingThreadLink)
                    .where(
                        ContinuingThreadLink.thread_id.in_(chunk),
                        ContinuingThreadLink.review_status != "rejected",
                    )
                    .execution_options(**link_opts)
                ).all():
                    links_by_thread[lk.thread_id].append(lk)

        for th in threads_to_scan:
            th_members = {m.message_id: m for m in members_by_thread.get(th.id, [])}
            for lk in links_by_thread.get(th.id, []):
                src_meta = scoped_meta.get(lk.source_message_id)
                tgt_meta = scoped_meta.get(lk.target_message_id)
                if (
                    src_meta is None
                    or tgt_meta is None
                    or src_meta.sender_id is None
                    or tgt_meta.sender_id is None
                    or {src_meta.sender_id, tgt_meta.sender_id} != {a_id, b_id}
                ):
                    continue
                mem = th_members.get(lk.source_message_id)
                if mem is None:
                    continue
                if mem.transition_kind == "endorsement":
                    bucket = "agreeing"
                elif mem.transition_kind == "objection":
                    bucket = "disagreeing"
                elif mem.transition_kind in {
                    "qualification",
                    "distinction",
                    "unresolved_branch",
                    "reuse_without_endorsement",
                }:
                    bucket = "uncertain"
                else:
                    continue
                dedup_key = (bucket, src_meta.sender_id, src_meta.id)
                if dedup_key in seen_alignment:
                    continue
                seen_alignment.add(dedup_key)
                src_part = part_by_id[src_meta.sender_id]
                tgt_part = part_by_id[tgt_meta.sender_id]
                raw_alignment.append(
                    (
                        bucket,
                        {
                            "origin": "continuing_thread",
                            "thread_key": th.thread_key,
                            "thread_title": th.title,
                            "relation_type": mem.transition_kind,
                            "status": lk.review_status,
                            "speaker_id": src_part.id,
                            "speaker_name": src_part.display_name,
                            "target_speaker_id": tgt_part.id,
                            "target_speaker_name": tgt_part.display_name,
                            "message_id": src_meta.id,
                            "revision_id": src_meta.revision_id,
                            "sent_at": _format_dt(src_meta.sent_at),
                            "source_anchor": {
                                "corpus_id": corpus_id,
                                "snapshot_id": snapshot.id,
                                "message_id": src_meta.id,
                                "revision_id": src_meta.revision_id,
                            },
                        },
                        src_meta.revision_id,
                    )
                )

        # Hydrate MessageRevision.text ONLY for displayed episode/triad/alignment excerpts!
        # Compute substantive turn count from compact `snapshot_message_facts.char_count` when
        # available instead of loading full text for every pair reply turn.
        needed_rev_ids: set[str] = set()
        for first_meta, _last_meta, _cnt in raw_episodes[:25]:
            needed_rev_ids.add(first_meta.revision_id)
        for _direction, third_meta, _pair_meta in raw_triads:
            needed_rev_ids.add(third_meta.revision_id)
        for _bucket, _ep, rev_id in raw_alignment:
            needed_rev_ids.add(rev_id)

        total_pair_reply_turns = len(pair_reply_rev_ids)
        use_facts_for_substantive = bool(pair_reply_rev_ids) and ensure_snapshot_facts(
            self.session,
            corpus_id,
            snapshot,
            allow_backfill=not has_uncommitted_writes(self.session),
        )
        if use_facts_for_substantive:
            pair_reply_msg_ids = [s for s, _t in [*a_to_b_edges, *b_to_a_edges]]
            fact_char_counts: dict[str, int] = {}
            unique_reply_mids = list(dict.fromkeys(pair_reply_msg_ids))
            for start in range(0, len(unique_reply_mids), 400):
                chunk = unique_reply_mids[start : start + 400]
                for mid, cc in self.session.execute(
                    select(SnapshotMessageFact.message_id, SnapshotMessageFact.char_count).where(
                        SnapshotMessageFact.snapshot_id == snapshot.id,
                        SnapshotMessageFact.message_id.in_(chunk),
                    )
                ).all():
                    fact_char_counts[mid] = int(cc)
            substantive_turns = sum(
                1
                for mid in pair_reply_msg_ids
                if fact_char_counts.get(mid, 0) >= SUBSTANTIVE_MIN_CHARS
            )
            rev_texts = self._load_revision_texts(needed_rev_ids)
        else:
            needed_rev_ids.update(pair_reply_rev_ids)
            rev_texts = self._load_revision_texts(needed_rev_ids)
            substantive_turns = sum(
                1
                for rev_id in pair_reply_rev_ids
                if len(rev_texts.get(rev_id, "").strip()) >= SUBSTANTIVE_MIN_CHARS
            )

        engagement_episodes: list[dict[str, Any]] = []
        for first_meta, last_meta, turn_count in raw_episodes[:25]:
            first_part = (
                part_by_id.get(first_meta.sender_id) if first_meta.sender_id is not None else None
            )
            engagement_episodes.append(
                {
                    "anchor_message_id": first_meta.id,
                    "anchor_revision_id": first_meta.revision_id,
                    "started_at": _format_dt(first_meta.sent_at),
                    "ended_at": _format_dt(last_meta.sent_at),
                    "initiator_id": first_part.id if first_part else None,
                    "initiator_name": (
                        first_part.display_name if first_part else "Неизвестный отправитель"
                    ),
                    "turn_count": turn_count,
                    "is_sustained": turn_count >= 3,
                    "excerpt": rev_texts.get(first_meta.revision_id, "")[:220],
                    "source_anchor": {
                        "corpus_id": corpus_id,
                        "snapshot_id": snapshot.id,
                        "message_id": first_meta.id,
                        "revision_id": first_meta.revision_id,
                    },
                }
            )

        triad_episodes: list[dict[str, Any]] = []
        for direction, third_meta, pair_meta in raw_triads:
            assert third_meta.sender_id is not None and pair_meta.sender_id is not None
            third_part = part_by_id[third_meta.sender_id]
            pair_part = part_by_id[pair_meta.sender_id]
            triad_episodes.append(
                {
                    "third_participant_id": third_part.id,
                    "third_participant_name": third_part.display_name,
                    "direction": direction,
                    "message_id": third_meta.id,
                    "revision_id": third_meta.revision_id,
                    "target_message_id": pair_meta.id,
                    "target_sender_name": pair_part.display_name,
                    "sent_at": _format_dt(third_meta.sent_at),
                    "excerpt": rev_texts.get(third_meta.revision_id, "")[:220],
                    "source_anchor": {
                        "corpus_id": corpus_id,
                        "snapshot_id": snapshot.id,
                        "message_id": third_meta.id,
                        "revision_id": third_meta.revision_id,
                    },
                }
            )
        triad_episodes.sort(key=lambda ep: (ep["sent_at"], ep["message_id"]))

        agreeing_episodes: list[dict[str, Any]] = []
        disagreeing_episodes: list[dict[str, Any]] = []
        uncertain_episodes: list[dict[str, Any]] = []
        for bucket, ep, rev_id in raw_alignment:
            ep["excerpt"] = rev_texts.get(rev_id, "")[:220]
            if bucket == "agreeing":
                agreeing_episodes.append(ep)
            elif bucket == "disagreeing":
                disagreeing_episodes.append(ep)
            else:
                uncertain_episodes.append(ep)

        total_directed = len(a_to_b_edges) + len(b_to_a_edges)
        total_alignment = (
            len(agreeing_episodes) + len(disagreeing_episodes) + len(uncertain_episodes)
        )

        if total_directed >= 3:
            interaction_status = "observed"
            availability_note = (
                f"Наблюдается устойчивое взаимодействие ({total_directed} направленных ответов) "
                "в выбранной области снимка."
            )
        elif total_directed > 0 or total_alignment > 0:
            interaction_status = "sparse"
            availability_note = (
                "Наблюдаемое взаимодействие в выбранной области разрежено "
                f"({total_directed} направленных ответов); выводы требуют осторожности."
            )
        else:
            interaction_status = "none"
            availability_note = (
                "В выбранном снимке и фильтре темы не обнаружено прямых направленных ответов "
                "между этими участниками."
            )

        stance_status = "observed" if total_alignment > 0 else "unavailable"
        stance_note = (
            "Согласие, возражения и неопределённые/уточняющие ходы показаны отдельно от объёма "
            "вовлечённости."
            if total_alignment > 0
            else "В этом снимке нет проверенных меток согласия/возражения для пары — "
            "вовлечённость (ответы) не следует трактовать как согласие."
        )

        raw_live_claims_all = InvestigationService(self.session).list_live_claims(
            corpus_id,
            view_type="pair",
            subject_id=pkey,
            lens=None,
            preloaded_participants=list(part_by_id.values()),
        )
        allowed_snaps = self._allowed_snapshot_ids(corpus_id, snapshot)
        scoped_all = [
            item
            for item in raw_live_claims_all.get("items", [])
            if item.get("revision", {}).get("snapshot_id") in allowed_snaps
        ]
        lens_counts: dict[str, int] = {}
        for item in scoped_all:
            item_lens = item.get("lens") or item.get("revision", {}).get("lens")
            if item_lens:
                lens_counts[item_lens] = lens_counts.get(item_lens, 0) + 1
        available_lenses = sorted(lens_counts.keys())
        scoped_claim_items = (
            [
                item
                for item in scoped_all
                if (item.get("lens") or item.get("revision", {}).get("lens")) == lens
            ]
            if lens is not None
            else scoped_all
        )
        live_claims = {
            **raw_live_claims_all,
            "lens": lens,
            "items": scoped_claim_items,
            "available_lenses": available_lenses,
            "lens_counts": lens_counts,
        }
        linked_comparison_ids = {
            item["revision"]["comparison_id"]
            for item in live_claims["items"]
            if item["revision"].get("comparison_id")
        }
        pair_comparisons: list[dict[str, Any]] = []
        if linked_comparison_ids:
            comp_rows: list[ComparisonArtifact] = []
            sorted_comp_ids = sorted(linked_comparison_ids)
            for start in range(0, len(sorted_comp_ids), 400):
                chunk = sorted_comp_ids[start : start + 400]
                comp_rows.extend(
                    self.session.scalars(
                        select(ComparisonArtifact).where(
                            ComparisonArtifact.corpus_id == corpus_id,
                            ComparisonArtifact.snapshot_id == snapshot.id,
                            ComparisonArtifact.comparison_kind == "pair_baseline",
                            ComparisonArtifact.id.in_(chunk),
                        )
                    ).all()
                )
            comp_rows.sort(key=lambda c: c.created_at, reverse=True)
            inv_svc = InvestigationService(self.session)
            pair_comparisons = [inv_svc._serialize_comparison(c) for c in comp_rows]

        linked_clusters = active_linked_clusters(self.session, corpus_id)
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "pair_key": pkey,
            "topic_thread_key": active_thread.thread_key if active_thread else None,
            "topic_thread_title": active_thread.title if active_thread else None,
            "available_topics": sorted(available_topics, key=lambda x: x["thread_key"]),
            "participant_a": {
                "id": pa.id,
                "display_name": pa.display_name,
                "initials": _initials(pa.display_name),
                "linked_accounts_count": max(
                    len(linked_clusters.get(pa.id, {pa.id})) - 1, 0
                ),
            },
            "participant_b": {
                "id": pb.id,
                "display_name": pb.display_name,
                "initials": _initials(pb.display_name),
                "linked_accounts_count": max(
                    len(linked_clusters.get(pb.id, {pb.id})) - 1, 0
                ),
            },
            "interaction_status": interaction_status,
            "availability_note": availability_note,
            "engagement": {
                "total_directed_replies": total_directed,
                "a_to_b_replies": len(a_to_b_edges),
                "b_to_a_replies": len(b_to_a_edges),
                "unresolved_parent_replies": self._unresolved_parent_reply_count(full_meta),
                "a_initiations": a_initiations,
                "b_initiations": b_initiations,
                "sustained_exchange_count": sustained_exchanges,
                "median_a_to_b_latency_seconds": (
                    round(statistics.median(latencies_a_to_b), 1) if latencies_a_to_b else None
                ),
                "median_b_to_a_latency_seconds": (
                    round(statistics.median(latencies_b_to_a), 1) if latencies_b_to_a else None
                ),
                "substantive_turn_count": substantive_turns,
                "substantive_turn_share": (
                    round(substantive_turns / total_pair_reply_turns, 4)
                    if total_pair_reply_turns
                    else None
                ),
                "episodes": engagement_episodes[:25],
            },
            "expressed_alignment": {
                "status": stance_status,
                "note": stance_note,
                "agreeing_count": len(agreeing_episodes),
                "disagreeing_count": len(disagreeing_episodes),
                "uncertain_or_repair_count": len(uncertain_episodes),
                "agreeing_episodes": agreeing_episodes[:20],
                "disagreeing_episodes": disagreeing_episodes[:20],
                "uncertain_or_repair_episodes": uncertain_episodes[:20],
            },
            "baseline": {
                "scope_snapshot_id": snapshot.id,
                "a_total_messages": a_total_msgs,
                "a_total_explicit_replies": a_total_replies,
                "a_full_snapshot_to_b_replies": a_full_to_b,
                "a_share_directed_to_b": (
                    round(a_full_to_b / a_total_replies, 4) if a_total_replies else None
                ),
                "b_total_messages": b_total_msgs,
                "b_total_explicit_replies": b_total_replies,
                "b_full_snapshot_to_a_replies": b_full_to_a,
                "b_share_directed_to_a": (
                    round(b_full_to_a / b_total_replies, 4) if b_total_replies else None
                ),
                "pair_baseline_comparisons": pair_comparisons,
            },
            "triad_episodes": triad_episodes[:20],
            "live_claims": live_claims,
        }
