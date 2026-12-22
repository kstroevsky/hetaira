"""Snapshot-pinned session state: symbolic aliases (@P/@M/@T/@H/@D) and Handle set algebra.

Small language models corrupt 36-character UUIDs and waste 30%+ of their context window
re-emitting raw IDs. ObservatorySessionState pins one immutable (corpus_id, snapshot_id,
snapshot_manifest_hash) scope and maps every referenced object to compact session aliases
bound to immutable revision IDs, UTC timestamps, SHA-256 text hashes, and immutable @D* dossiers.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .packer import FactSkeleton

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _safe_ledger_label(value: str, *, max_chars: int = 36) -> str:
    clean = unicodedata.normalize("NFC", value or "")
    clean = _CTRL_RE.sub(" ", clean)
    clean = clean.replace("```", "'''").replace("<<<", "«").replace(">>>", "»")
    clean = clean.replace("##", " ").replace("SYSTEM:", "sys:")
    clean = " ".join(clean.split())
    if len(clean) > max_chars:
        return f"{clean[: max(6, max_chars - 1)].rstrip()}…"
    return clean


def _normalize_utc_iso(raw: str) -> str:
    clean = (raw or "").strip()
    if not clean:
        return ""
    try:
        dt = datetime.fromisoformat(clean.replace("Z", "+00:00"))
    except ValueError:
        return clean
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt.isoformat()


def _parse_utc_iso(raw: str) -> datetime | None:
    clean = (raw or "").strip()
    if not clean:
        return None
    try:
        dt = datetime.fromisoformat(clean.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ParticipantAliasBinding:
    alias: str
    participant_id: str
    display_name: str
    corpus_id: str
    linked_account_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MessageAliasBinding:
    alias: str
    corpus_id: str
    snapshot_id: str
    message_id: str
    revision_id: str
    conversation_id: str
    sender_id: str | None
    sender_name: str
    sender_identity_status: str
    sent_at_iso: str
    text_hash: str
    excerpt: str
    episode_key: str | None = None


@dataclass(frozen=True, slots=True)
class ThreadAliasBinding:
    alias: str
    corpus_id: str
    snapshot_id: str
    thread_id: str
    thread_key: str
    title: str


@dataclass(frozen=True, slots=True)
class EvidenceHandle:
    handle_id: str
    corpus_id: str
    snapshot_id: str
    source_tool: str
    summary: str
    message_aliases: tuple[str, ...]
    metadata: dict[str, Any] = field(default_factory=dict)


class ObservatorySessionState:
    """In-memory, immutable-snapshot-pinned session registry for MCP and XS_HARNESS runs."""

    def __init__(
        self,
        *,
        corpus_id: str,
        corpus_name: str,
        snapshot_id: str,
        snapshot_manifest_hash: str,
        archive_min_iso: str | None = None,
        archive_max_iso: str | None = None,
        snapshot_message_count: int = 0,
    ) -> None:
        self.corpus_id = corpus_id
        self.corpus_name = corpus_name
        self.snapshot_id = snapshot_id
        self.snapshot_manifest_hash = snapshot_manifest_hash
        self.archive_min_iso = _normalize_utc_iso(archive_min_iso) if archive_min_iso else None
        self.archive_max_iso = _normalize_utc_iso(archive_max_iso) if archive_max_iso else None
        self.snapshot_message_count = snapshot_message_count

        self._p_by_id: dict[str, ParticipantAliasBinding] = {}
        self._p_by_alias: dict[str, ParticipantAliasBinding] = {}
        self._m_by_key: dict[tuple[str, str], MessageAliasBinding] = {}
        self._m_by_alias: dict[str, MessageAliasBinding] = {}
        self._t_by_key: dict[str, ThreadAliasBinding] = {}
        self._t_by_alias: dict[str, ThreadAliasBinding] = {}
        self._handles: dict[str, EvidenceHandle] = {}
        self._dossiers: dict[str, FactSkeleton] = {}
        self._latest_analytical_dossier_id: str | None = None

    def assert_scope(self, *, corpus_id: str, snapshot_id: str) -> None:
        """Refuse any cross-corpus or cross-snapshot leakage into the session registry."""
        if corpus_id != self.corpus_id:
            raise ValueError(
                f"Cross-corpus isolation violation: session is pinned to {self.corpus_id}, "
                f"got {corpus_id}"
            )
        if snapshot_id != self.snapshot_id:
            raise ValueError(
                f"Cross-snapshot isolation violation: session is pinned to {self.snapshot_id}, "
                f"got {snapshot_id}"
            )

    def bind_dossier(
        self,
        skeleton: FactSkeleton,
        *,
        is_analytical: bool = True,
    ) -> str:
        """Register an immutable FactSkeleton under @D1, @D2, ... so check_claim never drifts."""
        dossier_id = f"@D{len(self._dossiers) + 1}"
        skeleton.dossier_id = dossier_id
        self._dossiers[dossier_id] = skeleton
        if is_analytical:
            self._latest_analytical_dossier_id = dossier_id
        return dossier_id

    def get_dossier(self, dossier_id: str | None = None) -> FactSkeleton | None:
        if dossier_id:
            return self._dossiers.get(dossier_id.strip())
        if self._latest_analytical_dossier_id:
            return self._dossiers.get(self._latest_analytical_dossier_id)
        if self._dossiers:
            return list(self._dossiers.values())[-1]
        return None

    def bind_participant(
        self,
        *,
        corpus_id: str,
        participant_id: str,
        display_name: str,
        linked_account_ids: tuple[str, ...] = (),
    ) -> ParticipantAliasBinding:
        if corpus_id != self.corpus_id:
            raise ValueError("Cannot bind foreign-corpus participant into session")
        existing = self._p_by_id.get(participant_id)
        if existing is not None:
            return existing
        alias = f"@P{len(self._p_by_id) + 1}"
        binding = ParticipantAliasBinding(
            alias=alias,
            participant_id=participant_id,
            display_name=display_name,
            corpus_id=corpus_id,
            linked_account_ids=tuple(sorted(set(linked_account_ids))),
        )
        self._p_by_id[participant_id] = binding
        self._p_by_alias[alias] = binding
        return binding

    def bind_message(
        self,
        *,
        corpus_id: str,
        snapshot_id: str,
        message_id: str,
        revision_id: str,
        conversation_id: str,
        sender_id: str | None,
        sender_name: str,
        sender_identity_status: str,
        sent_at_iso: str,
        text_hash: str,
        excerpt: str,
        episode_key: str | None = None,
    ) -> MessageAliasBinding:
        self.assert_scope(corpus_id=corpus_id, snapshot_id=snapshot_id)
        key = (message_id, revision_id)
        existing = self._m_by_key.get(key)
        if existing is not None:
            if existing.episode_key is None and episode_key is not None:
                upgraded = MessageAliasBinding(
                    alias=existing.alias,
                    corpus_id=existing.corpus_id,
                    snapshot_id=existing.snapshot_id,
                    message_id=existing.message_id,
                    revision_id=existing.revision_id,
                    conversation_id=existing.conversation_id,
                    sender_id=existing.sender_id,
                    sender_name=existing.sender_name,
                    sender_identity_status=existing.sender_identity_status,
                    sent_at_iso=existing.sent_at_iso,
                    text_hash=existing.text_hash,
                    excerpt=existing.excerpt,
                    episode_key=episode_key,
                )
                self._m_by_key[key] = upgraded
                self._m_by_alias[existing.alias] = upgraded
                return upgraded
            return existing
        alias = f"@M{len(self._m_by_key) + 1}"
        binding = MessageAliasBinding(
            alias=alias,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            message_id=message_id,
            revision_id=revision_id,
            conversation_id=conversation_id,
            sender_id=sender_id,
            sender_name=sender_name,
            sender_identity_status=sender_identity_status,
            sent_at_iso=_normalize_utc_iso(sent_at_iso),
            text_hash=text_hash,
            excerpt=excerpt,
            episode_key=episode_key,
        )
        self._m_by_key[key] = binding
        self._m_by_alias[alias] = binding
        return binding

    def bind_thread(
        self,
        *,
        corpus_id: str,
        snapshot_id: str,
        thread_id: str,
        thread_key: str,
        title: str,
    ) -> ThreadAliasBinding:
        self.assert_scope(corpus_id=corpus_id, snapshot_id=snapshot_id)
        existing = self._t_by_key.get(thread_key)
        if existing is not None:
            return existing
        alias = f"@T{len(self._t_by_key) + 1}"
        binding = ThreadAliasBinding(
            alias=alias,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            thread_id=thread_id,
            thread_key=thread_key,
            title=title,
        )
        self._t_by_key[thread_key] = binding
        self._t_by_alias[alias] = binding
        return binding

    def create_handle(
        self,
        *,
        source_tool: str,
        summary: str,
        message_aliases: list[str] | tuple[str, ...],
        metadata: dict[str, Any] | None = None,
    ) -> EvidenceHandle:
        deduped: list[str] = []
        seen: set[str] = set()
        for alias in message_aliases:
            if alias not in self._m_by_alias:
                raise KeyError(f"Unknown message alias '{alias}' in handle creation")
            if alias not in seen:
                seen.add(alias)
                deduped.append(alias)
        handle_id = f"@H{len(self._handles) + 1}"
        handle = EvidenceHandle(
            handle_id=handle_id,
            corpus_id=self.corpus_id,
            snapshot_id=self.snapshot_id,
            source_tool=source_tool,
            summary=summary,
            message_aliases=tuple(deduped),
            metadata=dict(metadata or {}),
        )
        self._handles[handle_id] = handle
        return handle

    def get_participant(self, alias_or_id: str) -> ParticipantAliasBinding | None:
        key = alias_or_id.strip()
        return self._p_by_alias.get(key) or self._p_by_id.get(key)

    def get_message(self, alias: str) -> MessageAliasBinding | None:
        return self._m_by_alias.get(alias.strip())

    def get_thread(self, alias_or_key: str) -> ThreadAliasBinding | None:
        key = alias_or_key.strip()
        return self._t_by_alias.get(key) or self._t_by_key.get(key)

    def get_handle(self, handle_id: str) -> EvidenceHandle | None:
        return self._handles.get(handle_id.strip())

    def list_handles(self) -> list[EvidenceHandle]:
        return list(self._handles.values())

    def list_participants(self) -> list[ParticipantAliasBinding]:
        return list(self._p_by_alias.values())

    def list_threads(self) -> list[ThreadAliasBinding]:
        return list(self._t_by_alias.values())

    def list_messages(self) -> list[MessageAliasBinding]:
        return list(self._m_by_alias.values())

    def unit_counts(self, handle_id: str) -> dict[str, Any]:
        """Switch analysis unit on an EvidenceHandle: messages vs episodes vs contributors."""
        handle = self.get_handle(handle_id)
        if handle is None:
            raise LookupError(f"Handle '{handle_id}' not found in current session")
        bindings = [self._m_by_alias[a] for a in handle.message_aliases]
        conversations = {b.conversation_id for b in bindings}
        episodes = {
            b.episode_key or f"{b.conversation_id}:{b.sent_at_iso[:10]}"
            for b in bindings
        }
        resolved_senders = {b.sender_id for b in bindings if b.sender_id is not None}
        unresolved_msgs = sum(1 for b in bindings if b.sender_id is None)
        by_sender: dict[str, int] = {}
        for b in bindings:
            if b.sender_id is not None:
                p = self._p_by_id.get(b.sender_id)
                label = (
                    f"{p.alias} ({_safe_ledger_label(p.display_name)})"
                    if p
                    else _safe_ledger_label(b.sender_name)
                )
                by_sender[label] = by_sender.get(label, 0) + 1
        top_contributors = sorted(by_sender.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        dominant_share = (
            round(top_contributors[0][1] / max(len(bindings) - unresolved_msgs, 1), 4)
            if top_contributors
            else 0.0
        )
        return {
            "handle_id": handle.handle_id,
            "summary": handle.summary,
            "message_count": len(bindings),
            "distinct_conversations": len(conversations),
            "distinct_episodes": len(episodes),
            "distinct_resolved_contributors": len(resolved_senders),
            "unresolved_sender_messages": unresolved_msgs,
            "dominant_contributor_share": dominant_share,
            "top_contributors": [
                {"contributor": name, "messages": count} for name, count in top_contributors
            ],
        }

    def combine_handles(
        self,
        *,
        operation: str,
        left_handle_id: str,
        right_handle_id: str | None = None,
        exclude_participant_id: str | None = None,
        exclude_label: str | None = None,
        date_from: datetime | None = None,
        date_to_exclusive: datetime | None = None,
    ) -> EvidenceHandle:
        """Deterministic server-side set algebra over EvidenceHandles."""
        left = self.get_handle(left_handle_id)
        if left is None:
            raise LookupError(f"Handle '{left_handle_id}' not found in current session")

        op = operation.strip().lower()
        if op in {"intersect", "union", "difference"}:
            if not right_handle_id:
                raise ValueError(f"Operation '{op}' requires right_handle_id")
            right = self.get_handle(right_handle_id)
            if right is None:
                raise LookupError(f"Handle '{right_handle_id}' not found in current session")
            right_set = set(right.message_aliases)
            if op == "intersect":
                result_aliases = [a for a in left.message_aliases if a in right_set]
                summary = f"{left.handle_id} ∩ {right.handle_id}"
            elif op == "union":
                seen = set(left.message_aliases)
                result_aliases = list(left.message_aliases) + [
                    a for a in right.message_aliases if a not in seen
                ]
                summary = f"{left.handle_id} ∪ {right.handle_id}"
            else:
                result_aliases = [a for a in left.message_aliases if a not in right_set]
                summary = f"{left.handle_id} \\ {right.handle_id}"
        elif op == "exclude_participant":
            if not exclude_participant_id:
                raise ValueError("Operation 'exclude_participant' requires participant_id")
            result_aliases = [
                a
                for a in left.message_aliases
                if self._m_by_alias[a].sender_id != exclude_participant_id
            ]
            pb = self._p_by_id.get(exclude_participant_id)
            label = exclude_label or (pb.alias if pb is not None else "participant")
            summary = f"{left.handle_id} excluding {label}"
        elif op == "filter_period":
            df_utc = (
                date_from.replace(tzinfo=UTC)
                if date_from is not None and date_from.tzinfo is None
                else (date_from.astimezone(UTC) if date_from is not None else None)
            )
            dt_utc = (
                date_to_exclusive.replace(tzinfo=UTC)
                if date_to_exclusive is not None and date_to_exclusive.tzinfo is None
                else (
                    date_to_exclusive.astimezone(UTC) if date_to_exclusive is not None else None
                )
            )
            result_aliases = []
            for a in left.message_aliases:
                b = self._m_by_alias[a]
                ts = _parse_utc_iso(b.sent_at_iso)
                if ts is None:
                    continue
                if df_utc is not None and ts < df_utc:
                    continue
                if dt_utc is not None and ts >= dt_utc:
                    continue
                result_aliases.append(a)
            summary = f"{left.handle_id} filtered by period"
        else:
            raise ValueError(
                f"Unsupported handle operation '{operation}'. "
                "Expected: intersect, union, difference, exclude_participant, filter_period"
            )

        return self.create_handle(
            source_tool="combine_handles",
            summary=summary,
            message_aliases=result_aliases,
            metadata={"operation": op, "left": left.handle_id, "right": right_handle_id},
        )

    def compact_ledger(self, *, max_items: int = 12) -> str:
        """Compact sanitized pinned alias/handle/dossier index safe across compactions."""
        lines = [
            f"[SESSION_LEDGER corpus={self.corpus_id} snap={self.snapshot_id[:12]} "
            f"manifest={self.snapshot_manifest_hash[:12]} msgs={self.snapshot_message_count}]"
        ]
        if self._p_by_alias:
            p_str = ", ".join(
                f"{b.alias}={_safe_ledger_label(b.display_name)}"
                for b in list(self._p_by_alias.values())[:max_items]
            )
            lines.append(f"Participants: {p_str}")
        if self._t_by_alias:
            t_str = ", ".join(
                f"{b.alias}={_safe_ledger_label(b.title)}"
                for b in list(self._t_by_alias.values())[:max_items]
            )
            lines.append(f"Threads: {t_str}")
        if self._handles:
            h_str = ", ".join(
                f"{h.handle_id}({len(h.message_aliases)} msgs: "
                f"{_safe_ledger_label(h.summary, max_chars=32)})"
                for h in list(self._handles.values())[:max_items]
            )
            lines.append(f"Handles: {h_str}")
        if self._dossiers:
            d_str = ", ".join(list(self._dossiers.keys())[:max_items])
            lines.append(f"Dossiers: {d_str}")
        lines.append(f"Bound messages: {len(self._m_by_alias)} (@M1..@M{len(self._m_by_alias)})")
        return "\n".join(lines)
