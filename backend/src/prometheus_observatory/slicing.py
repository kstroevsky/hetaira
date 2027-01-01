from __future__ import annotations

import hashlib
import json
import logging
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from .availability import utc
from .config import get_settings
from .database import Base
from .models import (
    Conversation,
    ConversationSession,
    Corpus,
    CorpusSnapshot,
    Episode,
    EpisodeMessage,
    ImportRun,
    Message,
    MessageRevision,
    Participant,
    ParticipantIdentity,
    ResponseRelation,
    SnapshotMessageObservation,
    SnapshotMessageRevision,
    SourceArtifact,
    new_id,
)
from .selectors import resolve_corpus_snapshot
from .snapshot_facts import populate_snapshot_facts_in_session
from .snapshot_reactors import copy_reactors


def _parse_iso_bound(
    value: str | None,
    *,
    field_name: str,
    end_of_day_if_date: bool = False,
) -> datetime | None:
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            parsed = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=UTC)
            if end_of_day_if_date:
                parsed = parsed + timedelta(days=1)
            return parsed
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise ValueError(f"invalid {field_name} timestamp: {raw}") from error


class CorpusSliceService:
    """Creates immutable, bounded date-window slice corpora for SMALL-N research workbenches."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()

    def preview_date_slice(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        date_from: str | None = None,
        date_to_exclusive: str | None = None,
    ) -> dict[str, Any]:
        corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        start_dt = _parse_iso_bound(date_from, field_name="date_from")
        end_dt = _parse_iso_bound(date_to_exclusive, field_name="date_to_exclusive")
        if start_dt is not None and end_dt is not None and end_dt <= start_dt:
            raise ValueError("date_to_exclusive must be strictly after date_from")

        bounds_row = self.session.execute(
            select(func.min(Message.sent_at), func.max(Message.sent_at), func.count(Message.id))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(
                MessageRevision,
                (MessageRevision.id == SnapshotMessageRevision.revision_id)
                & (MessageRevision.message_id == Message.id),
            )
            .where(
                Conversation.corpus_id == corpus.id,
                SnapshotMessageRevision.snapshot_id == snapshot.id,
            )
        ).one()
        archive_min, archive_max, total_snapshot_messages = (
            utc(bounds_row[0]),
            utc(bounds_row[1]),
            int(bounds_row[2] or 0),
        )

        count_stmt = (
            select(func.count(Message.id))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(
                MessageRevision,
                (MessageRevision.id == SnapshotMessageRevision.revision_id)
                & (MessageRevision.message_id == Message.id),
            )
            .where(
                Conversation.corpus_id == corpus.id,
                SnapshotMessageRevision.snapshot_id == snapshot.id,
            )
        )
        if start_dt is not None:
            count_stmt = count_stmt.where(Message.sent_at >= start_dt)
        if end_dt is not None:
            count_stmt = count_stmt.where(Message.sent_at < end_dt)
        matched = int(self.session.scalar(count_stmt) or 0)
        limit = int(self.settings.analysis_small_n_max_messages)

        return {
            "corpus_id": corpus.id,
            "snapshot_id": snapshot.id,
            "total_snapshot_messages": total_snapshot_messages,
            "archive_min_sent_at": archive_min.isoformat() if archive_min else None,
            "archive_max_sent_at": archive_max.isoformat() if archive_max else None,
            "date_from": start_dt.isoformat() if start_dt else None,
            "date_to_exclusive": end_dt.isoformat() if end_dt else None,
            "matched_messages": matched,
            "small_n_limit": limit,
            "within_small_n_limit": 0 < matched <= limit,
        }

    def create_date_slice(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        date_from: str | None = None,
        date_to_exclusive: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        preview = self.preview_date_slice(
            corpus_id,
            snapshot_id=snapshot_id,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
        )
        matched = preview["matched_messages"]
        limit = preview["small_n_limit"]
        if matched == 0:
            raise ValueError("В выбранном диапазоне дат нет сообщений.")
        if matched > limit:
            raise ValueError(
                f"В выбранном диапазоне {matched:,} сообщений, что превышает безопасный "
                f"лимит SMALL-N ({limit:,}). Сузьте интервал дат."
            )

        source_corpus, source_snapshot = resolve_corpus_snapshot(
            self.session, corpus_id, preview["snapshot_id"]
        )
        start_dt = _parse_iso_bound(date_from, field_name="date_from")
        end_dt = _parse_iso_bound(date_to_exclusive, field_name="date_to_exclusive")

        min_iso = preview["archive_min_sent_at"]
        max_iso = preview["archive_max_sent_at"]
        from_lbl = (
            start_dt.strftime("%Y-%m-%d")
            if start_dt
            else (min_iso[:10] if min_iso else "start")
        )
        to_lbl = (
            (end_dt - timedelta(days=1)).strftime("%Y-%m-%d")
            if end_dt
            else (max_iso[:10] if max_iso else "end")
        )
        clean_name = (name or "").strip()
        slice_name = clean_name or f"{source_corpus.name} · Срез {from_lbl}..{to_lbl}"
        if len(slice_name) > 240:
            slice_name = slice_name[:240].rstrip()

        # Fetch snapshot-scoped messages + revisions + conversations within the bounded range.
        rows_stmt = (
            select(Message, MessageRevision, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(
                MessageRevision,
                (MessageRevision.id == SnapshotMessageRevision.revision_id)
                & (MessageRevision.message_id == Message.id),
            )
            .where(
                Conversation.corpus_id == source_corpus.id,
                SnapshotMessageRevision.snapshot_id == source_snapshot.id,
            )
            .order_by(Conversation.id, Message.resolved_timestamp, Message.id)
        )
        if start_dt is not None:
            rows_stmt = rows_stmt.where(Message.sent_at >= start_dt)
        if end_dt is not None:
            rows_stmt = rows_stmt.where(Message.sent_at < end_dt)
        selected_rows = list(self.session.execute(rows_stmt).all())
        if len(selected_rows) > limit:
            raise ValueError(
                f"Выбранный диапазон ({len(selected_rows):,}) превышает лимит SMALL-N ({limit:,})."
            )

        # Create derived immutable slice corpus
        slice_corpus = Corpus(
            id=new_id(),
            name=slice_name,
            language=source_corpus.language,
            source_type=source_corpus.source_type,
            privacy_policy="LOCAL_ONLY",
            is_validated_language=source_corpus.is_validated_language,
        )
        self.session.add(slice_corpus)
        self.session.flush()

        # Map conversations & participants strictly belonging to source_corpus
        conv_map: dict[str, Conversation] = {}
        orig_sender_ids = {
            msg.sender_id for msg, _rev, _conv in selected_rows if msg.sender_id is not None
        }
        orig_participants = (
            {
                p.id: p
                for p in self.session.scalars(
                    select(Participant).where(
                        Participant.corpus_id == source_corpus.id,
                        Participant.id.in_(orig_sender_ids),
                    )
                )
            }
            if orig_sender_ids
            else {}
        )
        orig_identities = (
            list(
                self.session.scalars(
                    select(ParticipantIdentity).where(
                        ParticipantIdentity.corpus_id == source_corpus.id,
                        ParticipantIdentity.participant_id.in_(orig_participants.keys()),
                    )
                )
            )
            if orig_participants
            else []
        )
        part_map: dict[str, Participant] = {}
        for orig_p in orig_participants.values():
            new_p = Participant(
                id=new_id(),
                corpus_id=slice_corpus.id,
                display_name=orig_p.display_name,
                pseudonym=orig_p.pseudonym,
            )
            self.session.add(new_p)
            part_map[orig_p.id] = new_p
        self.session.flush()
        for ident in orig_identities:
            mapped_p = part_map.get(ident.participant_id)
            if mapped_p is not None:
                self.session.add(
                    ParticipantIdentity(
                        id=new_id(),
                        participant_id=mapped_p.id,
                        corpus_id=slice_corpus.id,
                        platform=ident.platform,
                        source_namespace=ident.source_namespace,
                        external_id=ident.external_id,
                        display_name=ident.display_name,
                    )
                )

        # Copy messages, revisions, and snapshot memberships
        msg_id_map: dict[str, Message] = {}
        new_rev_pairs: list[tuple[Message, MessageRevision]] = []
        manifest_entries: list[str] = []
        by_conv: dict[str, list[Message]] = {}
        ext_to_new_msg: dict[tuple[str, str], Message] = {}

        for orig_msg, orig_rev, orig_conv in selected_rows:
            new_conv = conv_map.get(orig_conv.id)
            if new_conv is None:
                new_conv = Conversation(
                    id=new_id(),
                    corpus_id=slice_corpus.id,
                    external_id=orig_conv.external_id,
                    platform=orig_conv.platform,
                    source_namespace=orig_conv.source_namespace,
                    title=orig_conv.title,
                )
                self.session.add(new_conv)
                self.session.flush()
                conv_map[orig_conv.id] = new_conv

            mapped_sender = part_map.get(orig_msg.sender_id) if orig_msg.sender_id else None
            raw_meta = dict(orig_msg.raw_metadata or {})
            raw_meta["hetaira_slice_provenance"] = {
                "source_corpus_id": source_corpus.id,
                "source_snapshot_id": source_snapshot.id,
                "source_message_id": orig_msg.id,
                "source_revision_id": orig_rev.id,
                "date_from": preview["date_from"],
                "date_to_exclusive": preview["date_to_exclusive"],
            }
            new_msg = Message(
                id=new_id(),
                conversation_id=new_conv.id,
                external_id=orig_msg.external_id,
                sender_id=mapped_sender.id if mapped_sender else None,
                sent_at=orig_msg.sent_at,
                source_local_timestamp=orig_msg.source_local_timestamp,
                source_timezone_assumption=orig_msg.source_timezone_assumption,
                resolution_confidence=orig_msg.resolution_confidence,
                resolved_timestamp=orig_msg.resolved_timestamp,
                reply_to_external_id=orig_msg.reply_to_external_id,
                message_type=orig_msg.message_type,
                source_tombstone=orig_msg.source_tombstone,
                raw_metadata=raw_meta,
            )
            self.session.add(new_msg)
            msg_id_map[orig_msg.id] = new_msg
            ext_to_new_msg[(new_conv.id, new_msg.external_id)] = new_msg
            by_conv.setdefault(new_conv.id, []).append(new_msg)

            new_rev = MessageRevision(
                id=new_id(),
                message_id=new_msg.id,
                revision_number=1,
                text=orig_rev.text,
                text_hash=orig_rev.text_hash,
                language=orig_rev.language,
                edited_at=orig_rev.edited_at,
                revision_kind=orig_rev.revision_kind,
            )
            self.session.add(new_rev)
            new_rev_pairs.append((new_msg, new_rev))
            manifest_entries.append(f"{new_conv.external_id}:{new_msg.external_id}:{new_rev.text_hash}")

        self.session.flush()

        # Re-link explicit ResponseRelations within the slice
        for new_msg, _new_rev in new_rev_pairs:
            if not new_msg.reply_to_external_id:
                continue
            target = ext_to_new_msg.get((new_msg.conversation_id, new_msg.reply_to_external_id))
            if target is not None and target.id != new_msg.id:
                self.session.add(
                    ResponseRelation(
                        id=new_id(),
                        source_message_id=new_msg.id,
                        target_message_id=target.id,
                        relation_type="REPLIES_TO",
                        confidence=1.0,
                        explicit=True,
                    )
                )

        # Build clean sessions & episodes on the slice
        gap_seconds = self.settings.default_session_gap_hours * 3600
        for conv_id, conv_msgs in by_conv.items():
            conv_msgs.sort(key=lambda m: (utc(m.resolved_timestamp) or m.sent_at, m.id))
            current_session: ConversationSession | None = None
            current_episode: Episode | None = None
            prev_ts: datetime | None = None
            ordinal = 0
            for m in conv_msgs:
                ts = utc(m.resolved_timestamp) or utc(m.sent_at) or m.sent_at
                if (
                    current_session is None
                    or prev_ts is None
                    or (ts - prev_ts).total_seconds() > gap_seconds
                ):
                    current_session = ConversationSession(
                        id=new_id(),
                        conversation_id=conv_id,
                        segmentation_version="gap-8h-v1",
                        start_at=ts,
                        end_at=ts,
                        gap_hours=self.settings.default_session_gap_hours,
                    )
                    self.session.add(current_session)
                    self.session.flush()
                    current_episode = Episode(
                        id=new_id(),
                        session_id=current_session.id,
                        title=f"Эпизод {ts.strftime('%Y-%m-%d %H:%M')}",
                        status="provisional",
                        confidence=0.6,
                    )
                    self.session.add(current_episode)
                    self.session.flush()
                    ordinal = 0
                else:
                    current_session.end_at = ts
                ordinal += 1
                assert current_episode is not None
                self.session.add(
                    EpisodeMessage(
                        id=new_id(),
                        episode_id=current_episode.id,
                        message_id=m.id,
                        ordinal=ordinal,
                    )
                )
                prev_ts = ts

        manifest_entries.sort()
        manifest_payload = json.dumps(
            {
                "kind": "date_slice_snapshot_v1",
                "source_corpus_id": source_corpus.id,
                "source_snapshot_id": source_snapshot.id,
                "source_manifest_hash": source_snapshot.manifest_hash,
                "date_from": preview["date_from"],
                "date_to_exclusive": preview["date_to_exclusive"],
                "entries": manifest_entries,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        manifest_hash = hashlib.sha256(manifest_payload).hexdigest()
        slice_snapshot = CorpusSnapshot(
            id=new_id(),
            corpus_id=slice_corpus.id,
            source_hash=source_snapshot.source_hash,
            manifest_hash=manifest_hash,
            message_count=len(new_rev_pairs),
            label=f"Срез {from_lbl}..{to_lbl} (из {source_snapshot.id[:8]})",
        )
        self.session.add(slice_snapshot)
        self.session.flush()
        for new_msg, new_rev in new_rev_pairs:
            self.session.add(
                SnapshotMessageRevision(
                    id=new_id(),
                    snapshot_id=slice_snapshot.id,
                    message_id=new_msg.id,
                    revision_id=new_rev.id,
                )
            )
        self.session.flush()
        populate_snapshot_facts_in_session(self.session, slice_corpus.id, slice_snapshot.id)
        self._copy_slice_observations(
            source_corpus_id=source_corpus.id,
            source_snapshot_id=source_snapshot.id,
            slice_snapshot_id=slice_snapshot.id,
            msg_id_map=msg_id_map,
            new_rev_pairs=new_rev_pairs,
        )
        copy_reactors(
            self.session,
            source_snapshot.id,
            slice_snapshot.id,
            {old_id: new_msg.id for old_id, new_msg in msg_id_map.items()},
            {old_id: new_p.id for old_id, new_p in part_map.items()},
        )
        self.session.commit()

        if self.session.bind is not None and self.session.bind.dialect.name == "postgresql":
            for tbl in (
                "messages",
                "message_revisions",
                "snapshot_message_revisions",
                "snapshot_message_facts",
                "snapshot_message_reactors",
                "response_relations",
                "participants",
            ):
                self.session.execute(text(f"ANALYZE {tbl}"))
            self.session.commit()

        return {
            "corpus_id": slice_corpus.id,
            "corpus_name": slice_corpus.name,
            "snapshot_id": slice_snapshot.id,
            "manifest_hash": slice_snapshot.manifest_hash,
            "message_count": len(new_rev_pairs),
            "participant_count": len(part_map),
            "source_corpus_id": source_corpus.id,
            "source_snapshot_id": source_snapshot.id,
            "date_from": preview["date_from"],
            "date_to_exclusive": preview["date_to_exclusive"],
        }

    def _copy_slice_observations(
        self,
        *,
        source_corpus_id: str,
        source_snapshot_id: str,
        slice_snapshot_id: str,
        msg_id_map: dict[str, Message],
        new_rev_pairs: list[tuple[Message, MessageRevision]],
    ) -> None:
        """Append remapped source observations onto the new slice snapshot."""
        if not msg_id_map:
            return
        new_rev_by_msg = {new_msg.id: new_rev.id for new_msg, new_rev in new_rev_pairs}
        source_ids = list(msg_id_map)
        observations = list(
            self.session.scalars(
                select(SnapshotMessageObservation)
                .join(Message, Message.id == SnapshotMessageObservation.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    SnapshotMessageObservation.snapshot_id == source_snapshot_id,
                    Conversation.corpus_id == source_corpus_id,
                    SnapshotMessageObservation.message_id.in_(source_ids),
                )
                .order_by(SnapshotMessageObservation.message_id)
            )
        )
        for obs in observations:
            new_msg = msg_id_map.get(obs.message_id)
            if new_msg is None:
                continue
            new_rev_id = new_rev_by_msg.get(new_msg.id)
            if new_rev_id is None:
                continue
            self.session.add(
                SnapshotMessageObservation(
                    id=new_id(),
                    snapshot_id=slice_snapshot_id,
                    message_id=new_msg.id,
                    revision_id=new_rev_id,
                    presence_status=obs.presence_status,
                    reactions=list(obs.reactions or []),
                    reactions_hash=obs.reactions_hash,
                    observed_sender_name=obs.observed_sender_name,
                    merge_provenance=dict(obs.merge_provenance or {}),
                )
            )
        self.session.flush()

    # ------------------------------------------------------------------
    # Corpus & date-slice lifecycle metadata, rename, and safe deletion
    # ------------------------------------------------------------------

    @staticmethod
    def _is_slice_corpus(corpus: Corpus, latest_label: str | None) -> bool:
        return corpus.source_type == "date_slice" or bool(
            latest_label and latest_label.startswith(("date-slice", "Срез "))
        )

    def list_corpora_with_stats(self) -> list[dict[str, Any]]:
        corpora = list(self.session.scalars(select(Corpus).order_by(Corpus.created_at)))
        if not corpora:
            return []
        corpus_ids = [c.id for c in corpora]

        snap_rows = self.session.execute(
            select(
                CorpusSnapshot.corpus_id,
                CorpusSnapshot.message_count,
                CorpusSnapshot.label,
                CorpusSnapshot.created_at,
                CorpusSnapshot.id,
            )
            .where(CorpusSnapshot.corpus_id.in_(corpus_ids))
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        ).all()
        latest_snap: dict[str, tuple[int, str | None]] = {}
        for cid, mcount, label, _created, _sid in snap_rows:
            if cid not in latest_snap:
                latest_snap[cid] = (int(mcount or 0), label)

        conv_rows = self.session.execute(
            select(Conversation.id, Conversation.corpus_id).where(
                Conversation.corpus_id.in_(corpus_ids)
            )
        ).all()
        convs_by_corpus: dict[str, list[str]] = {}
        for conv_id, cid in conv_rows:
            convs_by_corpus.setdefault(str(cid), []).append(str(conv_id))

        # Use O(1) B-tree index seeks on ix_messages_conv_sent_id instead of scanning
        # 100k+ messages to compute MIN/MAX(sent_at) and an unused COUNT(*).
        msg_stats: dict[str, tuple[int, datetime | None, datetime | None]] = {}
        fallback_corpora: list[str] = []
        for corpus in corpora:
            cid = corpus.id
            snap_count, _ = latest_snap.get(cid, (0, None))
            c_convs = convs_by_corpus.get(cid, [])
            if not c_convs:
                msg_stats[cid] = (0, None, None)
                continue
            if snap_count == 0 or len(c_convs) > 25:
                fallback_corpora.append(cid)
                continue
            min_dt: datetime | None = None
            max_dt: datetime | None = None
            for conv_id in c_convs:
                lo = self.session.scalar(
                    select(Message.sent_at)
                    .where(Message.conversation_id == conv_id)
                    .order_by(Message.sent_at.asc(), Message.id.asc())
                    .limit(1)
                )
                hi = self.session.scalar(
                    select(Message.sent_at)
                    .where(Message.conversation_id == conv_id)
                    .order_by(Message.sent_at.desc(), Message.id.desc())
                    .limit(1)
                )
                if lo is not None and (min_dt is None or utc(lo) < utc(min_dt)):
                    min_dt = lo
                if hi is not None and (max_dt is None or utc(hi) > utc(max_dt)):
                    max_dt = hi
            msg_stats[cid] = (snap_count, min_dt, max_dt)

        if fallback_corpora:
            msg_stats_rows = self.session.execute(
                select(
                    Conversation.corpus_id,
                    func.count(Message.id),
                    func.min(Message.sent_at),
                    func.max(Message.sent_at),
                )
                .join(Message, Message.conversation_id == Conversation.id)
                .where(Conversation.corpus_id.in_(fallback_corpora))
                .group_by(Conversation.corpus_id)
            ).all()
            for cid, cnt, min_dt, max_dt in msg_stats_rows:
                msg_stats[str(cid)] = (int(cnt or 0), min_dt, max_dt)

        items: list[dict[str, Any]] = []
        for corpus in corpora:
            snap_count, snap_label = latest_snap.get(corpus.id, (0, None))
            m_count, min_dt, max_dt = msg_stats.get(corpus.id, (0, None, None))
            items.append(
                {
                    "id": corpus.id,
                    "name": corpus.name,
                    "language": corpus.language,
                    "source_type": corpus.source_type,
                    "privacy_policy": corpus.privacy_policy,
                    "is_validated_language": corpus.is_validated_language,
                    "created_at": corpus.created_at,
                    "message_count": snap_count if snap_count > 0 else m_count,
                    "min_sent_at": min_dt,
                    "max_sent_at": max_dt,
                    "is_date_slice": self._is_slice_corpus(corpus, snap_label),
                }
            )
        return items

    def rename_corpus(self, corpus_id: str, name: str) -> dict[str, Any]:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        clean_name = unicodedata.normalize("NFC", name).strip()
        if not clean_name or len(clean_name) > 240:
            raise ValueError("Название корпуса должно быть от 1 до 240 символов.")
        corpus.name = clean_name
        self.session.commit()
        for item in self.list_corpora_with_stats():
            if item["id"] == corpus_id:
                return item
        raise LookupError("corpus not found")

    def delete_corpus(self, corpus_id: str, *, confirm: bool = False) -> dict[str, Any]:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")

        latest_label = self.session.scalar(
            select(CorpusSnapshot.label)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            .limit(1)
        )
        is_slice = self._is_slice_corpus(corpus, latest_label)
        if not is_slice and not confirm:
            raise ValueError(
                "Удаление основного корпуса требует явного подтверждения (confirm=true)."
            )

        deleted_name = corpus.name
        # Capture object-store file paths referenced by this corpus BEFORE deleting DB rows.
        corpus_snapshot_ids = list(
            self.session.scalars(
                select(CorpusSnapshot.id).where(CorpusSnapshot.corpus_id == corpus_id)
            )
        )
        candidate_paths: set[str] = set()
        if corpus_snapshot_ids:
            for obj_path in self.session.scalars(
                select(SourceArtifact.object_path).where(
                    SourceArtifact.snapshot_id.in_(corpus_snapshot_ids)
                )
            ):
                if obj_path:
                    candidate_paths.add(str(obj_path))
        for obj_path in self.session.scalars(
            select(ImportRun.object_path).where(ImportRun.corpus_id == corpus_id)
        ):
            if obj_path:
                candidate_paths.add(str(obj_path))

        global_tables = frozenset(
            {
                "codebook_artifacts",
                "codebook_releases",
                "measurement_definitions",
                "execution_environment_manifests",
                "immutable_payload_chunks",
            }
        )

        ids_by_table: dict[str, set[str]] = {"corpora": {corpus_id}}
        sorted_tables = list(Base.metadata.sorted_tables)
        for tbl in sorted_tables:
            if tbl.name == "corpora" or tbl.name in global_tables:
                continue
            if "id" not in tbl.c:
                continue
            matched_ids: set[str] = set()
            for fk in tbl.foreign_keys:
                parent_name = fk.column.table.name
                if parent_name == tbl.name:
                    continue
                parent_ids = ids_by_table.get(parent_name)
                if not parent_ids:
                    continue
                fk_col = fk.parent
                parent_list = list(parent_ids)
                for idx in range(0, len(parent_list), 500):
                    chunk = parent_list[idx : idx + 500]
                    rows = self.session.scalars(
                        select(tbl.c.id).where(fk_col.in_(chunk))
                    ).all()
                    matched_ids.update(str(r) for r in rows if r is not None)
            if matched_ids:
                ids_by_table[tbl.name] = matched_ids

        self.session.info["_hetaira_scoped_dml_corpus_id"] = corpus_id
        try:
            # Explicitly clear Phase 2 read-model tables lacking an `id` column (do not rely
            # solely on ON DELETE CASCADE if foreign keys are disabled or deferred).
            conn_inspector = inspect(self.session.connection())
            snapshot_ids = list(ids_by_table.get("corpus_snapshots", set()))
            for aux_name, col_name, target_ids in (
                ("snapshot_read_cache", "corpus_id", [corpus_id]),
                ("corpus_read_epochs", "corpus_id", [corpus_id]),
                ("snapshot_message_facts", "snapshot_id", snapshot_ids),
                ("snapshot_message_reactors", "snapshot_id", snapshot_ids),
                ("snapshot_reaction_events", "snapshot_id", snapshot_ids),
                ("snapshot_tone_facts", "snapshot_id", snapshot_ids),
                ("snapshot_sign_uses", "snapshot_id", snapshot_ids),
                ("person_message_facts", "snapshot_id", snapshot_ids),
                ("lab_message_facts", "snapshot_id", snapshot_ids),
                ("snapshot_voice_facts", "snapshot_id", snapshot_ids),
                ("snapshot_irony_pairs", "snapshot_id", snapshot_ids),
                ("snapshot_frame_facts", "snapshot_id", snapshot_ids),
                ("snapshot_reply_opportunities", "snapshot_id", snapshot_ids),
                ("snapshot_talk_shapes", "snapshot_id", snapshot_ids),
                ("snapshot_lemma_shift", "snapshot_id", snapshot_ids),
                ("snapshot_reaction_cascades", "snapshot_id", snapshot_ids),
            ):
                aux_tbl = Base.metadata.tables.get(aux_name)
                if aux_tbl is None or not target_ids or not conn_inspector.has_table(aux_name):
                    continue
                for idx in range(0, len(target_ids), 500):
                    chunk = target_ids[idx : idx + 500]
                    self.session.execute(aux_tbl.delete().where(aux_tbl.c[col_name].in_(chunk)))

            for tbl in reversed(sorted_tables):
                row_ids = ids_by_table.get(tbl.name)
                if not row_ids:
                    continue
                self_fk_cols = [
                    fk.parent for fk in tbl.foreign_keys if fk.column.table.name == tbl.name
                ]
                id_list = list(row_ids)
                if self_fk_cols:
                    null_values = {col.name: None for col in self_fk_cols}
                    for idx in range(0, len(id_list), 500):
                        chunk = id_list[idx : idx + 500]
                        self.session.execute(
                            tbl.update().where(tbl.c.id.in_(chunk)).values(**null_values)
                        )
                for idx in range(0, len(id_list), 500):
                    chunk = id_list[idx : idx + 500]
                    self.session.execute(tbl.delete().where(tbl.c.id.in_(chunk)))

            self.session.commit()
        finally:
            self.session.info.pop("_hetaira_scoped_dml_corpus_id", None)

        # Remove unreferenced imported export files strictly inside object_store.
        deleted_artifact_files = 0
        retained_shared_artifacts = 0
        if candidate_paths:
            still_referenced: set[str] = set()
            path_list = list(candidate_paths)
            for idx in range(0, len(path_list), 500):
                chunk = path_list[idx : idx + 500]
                for ref_path in self.session.scalars(
                    select(SourceArtifact.object_path).where(
                        SourceArtifact.object_path.in_(chunk)
                    )
                ):
                    if ref_path:
                        still_referenced.add(str(ref_path))
                for ref_path in self.session.scalars(
                    select(ImportRun.object_path).where(ImportRun.object_path.in_(chunk))
                ):
                    if ref_path:
                        still_referenced.add(str(ref_path))

            store_root = self.settings.object_store.resolve()
            logger = logging.getLogger(__name__)
            for raw_path in sorted(candidate_paths):
                if raw_path in still_referenced:
                    retained_shared_artifacts += 1
                    continue
                try:
                    resolved = Path(raw_path).resolve()
                    if not resolved.is_relative_to(store_root):
                        continue
                    if resolved.is_file():
                        resolved.unlink()
                        deleted_artifact_files += 1
                except OSError:
                    logger.warning(
                        "Failed to remove unreferenced artifact file during corpus delete."
                    )

        return {
            "deleted_corpus_id": corpus_id,
            "deleted_name": deleted_name,
            "is_date_slice": is_slice,
            "deleted_artifact_files": deleted_artifact_files,
            "retained_shared_artifacts": retained_shared_artifacts,
        }
