from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .investigations import (
    InvestigationConflictError,
    InvestigationNotFoundError,
    InvestigationValidationError,
    _canonical_hash,
    _participant_identity_version_hash,
)
from .models import (
    Conversation,
    DependencyInvalidation,
    EvidenceSet,
    InterpretationPlacement,
    InterpretationRevision,
    Message,
    MessageRevision,
    Participant,
    ParticipantIdentity,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from .selectors import resolve_corpus_snapshot

_PLACEHOLDER_SENDER_NAMES = frozenset(
    {
        "deleted account",
        "удалённый аккаунт",
        "удаленный аккаунт",
        "unknown",
        "unknown sender",
        "неизвестный",
        "неизвестный отправитель",
        "системное сообщение",
        "system",
    }
)
_PLACEHOLDER_PREFIXES = (
    "удалённый аккаунт ·",
    "удаленный аккаунт ·",
    "deleted account ·",
)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


def _is_placeholder_sender_name(name: str) -> tuple[bool, str | None]:
    clean = unicodedata.normalize("NFC", name).strip()
    if not clean:
        return (
            True,
            "У сообщений отсутствует имя отправителя в исходном экспорте — "
            "массовое связывание запрещено.",
        )
    folded = clean.casefold()
    if folded in _PLACEHOLDER_SENDER_NAMES or folded.startswith(_PLACEHOLDER_PREFIXES):
        return (
            True,
            "Обобщённая метка удалённого или системного аккаунта может относиться "
            "к разным людям — массовое объединение в одного участника запрещено.",
        )
    return (False, None)


def _pick_representative_indices(total: int, limit: int) -> list[int]:
    if total <= 0 or limit <= 0:
        return []
    if total <= limit:
        return list(range(total))
    if limit == 1:
        return [0]
    indices: list[int] = []
    seen: set[int] = set()
    for step in range(limit):
        idx = round(step * (total - 1) / (limit - 1))
        if idx not in seen:
            seen.add(idx)
            indices.append(idx)
    return indices


def _serialize_invalidation(record: DependencyInvalidation) -> dict[str, Any]:
    return {
        "id": record.id,
        "corpus_id": record.corpus_id,
        "dependency_type": record.dependency_type,
        "dependency_key": record.dependency_key,
        "previous_version_hash": record.previous_version_hash,
        "new_version_hash": record.new_version_hash,
        "reason": record.reason,
        "affected_placement_count": record.affected_placement_count,
        "actor": record.actor,
        "content_hash": record.content_hash,
        "created_at": _format_dt(record.created_at),
    }


class ParticipantIdentityService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_unresolved_senders(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        sample_limit: int = 5,
    ) -> dict[str, Any]:
        """List unresolved-sender display-name groups in a snapshot for human review."""
        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        bounded_limit = max(1, min(sample_limit, 10))

        participants = list(
            self.session.scalars(
                select(Participant)
                .where(Participant.corpus_id == corpus_id)
                .order_by(Participant.display_name.asc(), Participant.id.asc())
            )
        )
        msg_counts_rows = self.session.execute(
            select(Message.sender_id, func.count(Message.id))
            .select_from(SnapshotMessageRevision)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                Message.sender_id.is_not(None),
            )
            .group_by(Message.sender_id)
        ).all()
        msg_counts: dict[str, int] = {
            str(sender_id): int(count) for sender_id, count in msg_counts_rows if sender_id
        }

        participant_options = sorted(
            [
                {
                    "id": p.id,
                    "display_name": p.display_name,
                    "snapshot_message_count": msg_counts.get(p.id, 0),
                }
                for p in participants
            ],
            key=lambda item: (-item["snapshot_message_count"], item["display_name"].casefold()),
        )
        by_folded_name: dict[str, list[dict[str, Any]]] = {}
        for opt in participant_options:
            folded = unicodedata.normalize("NFC", opt["display_name"]).strip().casefold()
            if folded:
                by_folded_name.setdefault(folded, []).append(opt)

        raw_rows = self.session.execute(
            select(
                Message.id,
                Message.sent_at,
                Message.message_type,
                Message.raw_metadata,
                MessageRevision.id,
                MessageRevision.text,
                Conversation.title,
            )
            .select_from(SnapshotMessageRevision)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
                Message.sender_id.is_(None),
            )
        ).all()

        grouped: dict[str, list[tuple[datetime, str, str, str, str, str | None]]] = {}
        non_message_unresolved_count = 0
        for msg_id, sent_at, msg_type, raw_meta, rev_id, rev_text, conv_title in raw_rows:
            if msg_type != "message":
                non_message_unresolved_count += 1
                continue
            meta = raw_meta if isinstance(raw_meta, dict) else {}
            clean_name = unicodedata.normalize(
                "NFC", str(meta.get("source_sender_name") or "")
            ).strip()
            presence = meta.get("presence_status")
            presence_str = str(presence) if isinstance(presence, str) and presence else None
            grouped.setdefault(clean_name, []).append(
                (_as_utc(sent_at), msg_id, rev_id, rev_text or "", conv_title or "", presence_str)
            )

        groups: list[dict[str, Any]] = []
        for clean_name, items in grouped.items():
            items.sort(key=lambda entry: (entry[0], entry[1]))
            is_placeholder, non_linkable_reason = _is_placeholder_sender_name(clean_name)
            linkable = not is_placeholder
            presence_counts = Counter(entry[5] or "observed" for entry in items)
            sample_indices = _pick_representative_indices(len(items), bounded_limit)
            samples = []
            for idx in sample_indices:
                utc_dt, msg_id, rev_id, rev_text, conv_title, presence_str = items[idx]
                excerpt = " ".join(rev_text.split())
                if len(excerpt) > 220:
                    excerpt = f"{excerpt[:217]}…"
                samples.append(
                    {
                        "message_id": msg_id,
                        "revision_id": rev_id,
                        "snapshot_id": snapshot.id,
                        "sent_at": utc_dt.isoformat(),
                        "excerpt": excerpt,
                        "conversation_title": conv_title,
                        "presence_status": presence_str,
                    }
                )
            suggested = (
                list(by_folded_name.get(clean_name.casefold(), []))
                if linkable and clean_name
                else []
            )
            groups.append(
                {
                    "source_sender_name": clean_name,
                    "message_count": len(items),
                    "first_sent_at": items[0][0].isoformat(),
                    "last_sent_at": items[-1][0].isoformat(),
                    "is_placeholder": is_placeholder,
                    "linkable": linkable,
                    "non_linkable_reason": non_linkable_reason,
                    "presence_counts": dict(presence_counts),
                    "suggested_participants": suggested,
                    "sample_messages": samples,
                }
            )

        groups.sort(
            key=lambda g: (
                not g["linkable"],
                -g["message_count"],
                g["source_sender_name"].casefold(),
            )
        )
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "total_unresolved_messages": len(raw_rows),
            "linkable_unresolved_messages": sum(
                g["message_count"] for g in groups if g["linkable"]
            ),
            "non_message_unresolved_count": non_message_unresolved_count,
            "groups": groups,
            "participants": participant_options,
        }

    def link_unresolved_sender(
        self,
        corpus_id: str,
        *,
        source_sender_name: str,
        target_participant_id: str,
        reason: str,
        actor: str = "operator",
        snapshot_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Audited human-reviewed linking of an unresolved display-name group to a Participant."""
        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        participant = self.session.scalar(
            select(Participant).where(
                Participant.id == target_participant_id,
                Participant.corpus_id == corpus_id,
            )
        )
        if participant is None:
            raise InvestigationNotFoundError(
                f"Participant '{target_participant_id}' was not found in corpus '{corpus_id}'."
            )

        clean_source_name = unicodedata.normalize("NFC", source_sender_name).strip()
        is_placeholder, non_linkable_reason = _is_placeholder_sender_name(clean_source_name)
        if is_placeholder:
            raise InvestigationValidationError(
                non_linkable_reason or "Недопустимое имя неразрешённого отправителя."
            )

        clean_reason = unicodedata.normalize("NFC", reason).strip()
        if not clean_reason or len(clean_reason) > 1000:
            raise InvestigationValidationError(
                "Укажите обоснование привязки (от 1 до 1000 символов)."
            )
        clean_actor = unicodedata.normalize("NFC", actor).strip() or "operator"

        dep_type = "participant_identity"
        dep_key = f"participant:{participant.id}"
        content_hash = _canonical_hash(
            {
                "kind": "unresolved_sender_link",
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "source_sender_name": clean_source_name,
                "target_participant_id": participant.id,
                "reason": clean_reason,
                "actor": clean_actor,
            }
        )
        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(DependencyInvalidation).where(
                    DependencyInvalidation.corpus_id == corpus_id,
                    DependencyInvalidation.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                linked_rows = self.session.scalars(
                    select(Message.raw_metadata)
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .join(
                        SnapshotMessageRevision,
                        SnapshotMessageRevision.message_id == Message.id,
                    )
                    .where(
                        SnapshotMessageRevision.snapshot_id == snapshot.id,
                        Conversation.corpus_id == corpus_id,
                        Message.sender_id == participant.id,
                    )
                ).all()
                replayed_count = sum(
                    1
                    for meta in linked_rows
                    if isinstance(meta, dict)
                    and isinstance(meta.get("human_identity_link"), dict)
                    and meta["human_identity_link"].get("invalidation_event_id") == existing.id
                )
                return {
                    "corpus_id": corpus_id,
                    "snapshot_id": snapshot.id,
                    "source_sender_name": clean_source_name,
                    "linked_message_count": replayed_count,
                    "target_participant": {
                        "id": participant.id,
                        "corpus_id": participant.corpus_id,
                        "display_name": participant.display_name,
                    },
                    "invalidation": _serialize_invalidation(existing),
                    "affected_placement_count": existing.affected_placement_count,
                    "idempotent_replay": True,
                }

        candidate_messages = list(
            self.session.scalars(
                select(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                    Message.sender_id.is_(None),
                    Message.message_type == "message",
                )
            )
        )
        matched_messages = [
            msg
            for msg in candidate_messages
            if unicodedata.normalize(
                "NFC", str((msg.raw_metadata or {}).get("source_sender_name") or "")
            ).strip()
            == clean_source_name
        ]
        if not matched_messages:
            raise InvestigationValidationError(
                f"В снимке не найдено неразрешённых сообщений с именем «{clean_source_name}»."
            )

        linked_message_ids = {msg.id for msg in matched_messages}

        prev_ev = self.session.scalar(
            select(DependencyInvalidation)
            .where(
                DependencyInvalidation.corpus_id == corpus_id,
                DependencyInvalidation.dependency_type == dep_type,
                DependencyInvalidation.dependency_key == dep_key,
            )
            .order_by(desc(DependencyInvalidation.sequence), desc(DependencyInvalidation.id))
            .limit(1)
        )
        next_seq = (prev_ev.sequence if prev_ev is not None else 0) + 1
        prev_hash = (
            prev_ev.new_version_hash
            if prev_ev is not None
            else _participant_identity_version_hash(
                corpus_id, participant.id, participant.display_name, 0
            )
        )
        new_hash = _participant_identity_version_hash(
            corpus_id, participant.id, participant.display_name, next_seq
        )

        rows = self.session.execute(
            select(InterpretationPlacement, InterpretationRevision, EvidenceSet)
            .join(
                InterpretationRevision,
                InterpretationRevision.id == InterpretationPlacement.active_revision_id,
            )
            .outerjoin(EvidenceSet, EvidenceSet.id == InterpretationRevision.evidence_set_id)
            .where(InterpretationPlacement.corpus_id == corpus_id)
        ).all()

        placements_by_key: dict[str, list[InterpretationPlacement]] = {}
        affected_keys: set[str] = set()
        for placement, revision, ev_set in rows:
            placements_by_key.setdefault(placement.interpretation_key, []).append(placement)
            consumes_dep = any(
                dep.get("dependency_type") == dep_type
                and dep.get("dependency_key") == dep_key
                and dep.get("version_hash") != new_hash
                for dep in (revision.consumed_dependencies or [])
            )
            matches_placement_subject = (
                placement.view_type == "group"
                or (placement.view_type == "participant" and placement.subject_id == participant.id)
                or (
                    placement.view_type == "pair"
                    and participant.id in (placement.subject_id or "").split(":")
                )
            )
            matches_revision_subject = (
                revision.subject_type == "group"
                or (
                    revision.subject_type == "participant"
                    and revision.subject_id == participant.id
                )
                or (
                    revision.subject_type == "pair"
                    and participant.id in (revision.subject_id or "").split(":")
                )
            )
            matches_evidence = bool(
                ev_set is not None
                and any(
                    item.get("sender_id") == participant.id
                    or item.get("message_id") in linked_message_ids
                    for item in (ev_set.items or [])
                )
            )
            if (
                consumes_dep
                or matches_placement_subject
                or matches_revision_subject
                or matches_evidence
            ):
                affected_keys.add(placement.interpretation_key)

        stale_placements: list[InterpretationPlacement] = [
            pl for key in sorted(affected_keys) for pl in placements_by_key.get(key, [])
        ]

        now = now_utc()
        event_id = new_id()
        event = DependencyInvalidation(
            id=event_id,
            corpus_id=corpus_id,
            dependency_type=dep_type,
            dependency_key=dep_key,
            sequence=next_seq,
            previous_version_hash=prev_hash,
            new_version_hash=new_hash,
            reason=clean_reason,
            affected_placement_count=len(stale_placements),
            actor=clean_actor,
            idempotency_key=clean_idem,
            content_hash=content_hash,
        )
        self.session.add(event)

        for msg in matched_messages:
            updated_meta = dict(msg.raw_metadata or {})
            prev_basis = updated_meta.get("sender_identity_basis")
            updated_meta["sender_identity_basis"] = "human_reviewed_link"
            updated_meta["human_identity_link"] = {
                "invalidation_event_id": event_id,
                "linked_to_participant_id": participant.id,
                "linked_to_display_name": participant.display_name,
                "previous_source_sender_name": clean_source_name,
                "previous_sender_identity_basis": prev_basis,
                "linked_by": clean_actor,
                "reason": clean_reason,
                "snapshot_id": snapshot.id,
                "linked_at": now.isoformat(),
            }
            msg.sender_id = participant.id
            msg.raw_metadata = updated_meta

        for placement in stale_placements:
            placement.live_status = "pending_review"
            placement.invalidation_reason = clean_reason
            placement.invalidated_by_event_id = event_id
            placement.updated_at = now

        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent identity linking or idempotency conflict detected.",
            ) from exc
        self.session.refresh(event)

        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "source_sender_name": clean_source_name,
            "linked_message_count": len(matched_messages),
            "target_participant": {
                "id": participant.id,
                "corpus_id": participant.corpus_id,
                "display_name": participant.display_name,
            },
            "invalidation": _serialize_invalidation(event),
            "affected_placement_count": len(stale_placements),
            "idempotent_replay": False,
        }

    def profile(self, participant_id: str) -> dict[str, Any]:
        participant = self.session.get(Participant, participant_id)
        if participant is None:
            raise LookupError("participant not found")
        identities = list(
            self.session.scalars(
                select(ParticipantIdentity)
                .where(ParticipantIdentity.participant_id == participant.id)
                .order_by(ParticipantIdentity.created_at)
            )
        )
        rows = self.session.execute(
            select(Message.id, Message.raw_metadata)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.sender_id == participant.id,
                Conversation.corpus_id == participant.corpus_id,
            )
        ).all()
        observed_names: Counter[str] = Counter()
        identity_basis: Counter[str] = Counter()
        for row in rows:
            metadata = row.raw_metadata or {}
            source_name = metadata.get("source_sender_name")
            if isinstance(source_name, str) and source_name.strip():
                observed_names[source_name] += 1
            basis = metadata.get("sender_identity_basis")
            if isinstance(basis, str) and basis:
                identity_basis[basis] += 1
        roster_aliases = self._roster_aliases(participant.corpus_id, identities)
        return {
            "participant_id": participant.id,
            "corpus_id": participant.corpus_id,
            "display_name": participant.display_name,
            "message_count": len(rows),
            "identities": [
                {
                    "platform": identity.platform,
                    "source_namespace": identity.source_namespace,
                    "external_id": identity.external_id,
                    "display_name": identity.display_name,
                }
                for identity in identities
            ],
            "observed_names": [
                {"name": name, "messages": count} for name, count in observed_names.most_common()
            ],
            "identity_basis": [
                {"basis": basis, "messages": count} for basis, count in identity_basis.most_common()
            ],
            "roster_aliases": roster_aliases,
            "status": "source_backed",
            "guardrail": (
                "Псевдонимы из roster подтверждены источником, но не доказывают, что имя "
                "использовалось участником на всём временном диапазоне."
            ),
        }

    def _roster_aliases(
        self,
        corpus_id: str,
        identities: list[ParticipantIdentity],
    ) -> list[dict[str, Any]]:
        user_ids = {
            identity.external_id.removeprefix("user")
            for identity in identities
            if identity.external_id.startswith("user")
            and identity.external_id.removeprefix("user").isdigit()
        }
        aliases: dict[tuple[str, str], dict[str, Any]] = {}
        for user_id in user_ids:
            pattern = re.compile(rf"(?:^|\n)\s*-?\s*{re.escape(user_id)}\s*:\s*([^\n]+)")
            evidence_rows = self.session.execute(
                select(Message.id, MessageRevision.text)
                .join(MessageRevision, MessageRevision.message_id == Message.id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    Conversation.corpus_id == corpus_id,
                    MessageRevision.text.contains(user_id),
                )
            ).all()
            for row in evidence_rows:
                for match in pattern.finditer(row.text):
                    alias = match.group(1).strip()
                    if not alias:
                        continue
                    key = (user_id, alias.casefold())
                    record = aliases.setdefault(
                        key,
                        {
                            "external_id": f"user{user_id}",
                            "alias": alias,
                            "evidence_message_ids": [],
                        },
                    )
                    if row.id not in record["evidence_message_ids"]:
                        record["evidence_message_ids"].append(row.id)
        return sorted(aliases.values(), key=lambda item: item["alias"].casefold())
