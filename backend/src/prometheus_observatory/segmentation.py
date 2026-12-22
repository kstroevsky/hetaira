from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SegmentationEpisode,
    SegmentationMembership,
    SegmentationRun,
    SegmentationSession,
    SnapshotMessageRevision,
    new_id,
)

ALGORITHM = "resolved-time-gap-v1"


class SnapshotSegmentationService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def build(self, snapshot_id: str, *, gap_hours: int = 8) -> SegmentationRun:
        if not 1 <= gap_hours <= 72:
            raise ValueError("gap_hours must be between 1 and 72")
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        configuration = {
            "gap_hours": gap_hours,
            "timestamp_field": "resolved_timestamp",
            "tie_breaker": "message_id",
            "episode_policy": "one_episode_per_gap_session",
        }
        fingerprint = self._hash(
            {
                "snapshot_id": snapshot.id,
                "snapshot_manifest_hash": snapshot.manifest_hash,
                "algorithm": ALGORITHM,
                "configuration": configuration,
            }
        )
        existing = self.session.scalar(
            select(SegmentationRun).where(SegmentationRun.fingerprint == fingerprint)
        )
        if existing is not None:
            return existing
        run = SegmentationRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            algorithm=ALGORITHM,
            configuration=configuration,
            fingerprint=fingerprint,
            status="completed",
            legacy_provenance="rebuilt_from_snapshot",
        )
        self.session.add(run)
        self.session.flush()
        rows = list(
            self.session.execute(
                select(Message, MessageRevision)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
                .order_by(Message.conversation_id, Message.resolved_timestamp, Message.id)
            )
        )
        groups: list[list[tuple[Message, MessageRevision]]] = []
        current_group: list[tuple[Message, MessageRevision]] = []
        current_conversation: str | None = None
        previous_at = None
        boundary = timedelta(hours=gap_hours)
        for message, revision in rows:
            starts_session = (
                message.conversation_id != current_conversation
                or previous_at is None
                or message.resolved_timestamp - previous_at > boundary
            )
            if starts_session:
                if current_group:
                    groups.append(current_group)
                current_group = []
                current_conversation = message.conversation_id
            current_group.append((message, revision))
            previous_at = message.resolved_timestamp
        if current_group:
            groups.append(current_group)

        session_ordinals: dict[str, int] = defaultdict(int)
        for group in groups:
            first_message = group[0][0]
            last_message = group[-1][0]
            session_ordinal = session_ordinals[first_message.conversation_id]
            session_ordinals[first_message.conversation_id] += 1
            segment_session = SegmentationSession(
                id=new_id(),
                segmentation_run_id=run.id,
                conversation_id=first_message.conversation_id,
                ordinal=session_ordinal,
                start_at=first_message.resolved_timestamp,
                end_at=last_message.resolved_timestamp,
            )
            self.session.add(segment_session)
            self.session.flush()
            episode = SegmentationEpisode(
                id=new_id(),
                segmentation_run_id=run.id,
                session_id=segment_session.id,
                ordinal=0,
            )
            self.session.add(episode)
            self.session.flush()
            self.session.add_all(
                SegmentationMembership(
                    id=new_id(),
                    segmentation_run_id=run.id,
                    session_id=segment_session.id,
                    episode_id=episode.id,
                    message_id=message.id,
                    revision_id=revision.id,
                    ordinal=member_ordinal,
                )
                for member_ordinal, (message, revision) in enumerate(group)
            )
        self.session.flush()
        return run

    def build_for_corpus(
        self, corpus_id: str, *, snapshot_id: str | None = None, gap_hours: int = 8
    ) -> SegmentationRun:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError("corpus not found")
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus_id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("selected snapshot does not belong to the corpus")
        return self.build(snapshot.id, gap_hours=gap_hours)

    def resolve(
        self,
        corpus_id: str,
        snapshot_id: str,
        *,
        run_id: str | None = None,
        gap_hours: int = 8,
    ) -> SegmentationRun:
        """Resolve one completed immutable segmentation for a frozen snapshot."""
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("selected snapshot does not belong to the corpus")
        if run_id is None:
            return self.build(snapshot.id, gap_hours=gap_hours)
        run = self.session.get(SegmentationRun, run_id)
        if run is None:
            raise LookupError("segmentation run not found")
        if run.snapshot_id != snapshot.id:
            raise ValueError("selected segmentation run belongs to a different snapshot")
        if run.status != "completed":
            raise ValueError("selected segmentation run is not completed")
        return run

    def latest(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        run_id: str | None = None,
    ) -> SegmentationRun | None:
        statement = (
            select(SegmentationRun)
            .join(CorpusSnapshot, CorpusSnapshot.id == SegmentationRun.snapshot_id)
            .where(CorpusSnapshot.corpus_id == corpus_id)
        )
        if snapshot_id:
            statement = statement.where(SegmentationRun.snapshot_id == snapshot_id)
        if run_id:
            statement = statement.where(SegmentationRun.id == run_id)
        return self.session.scalar(
            statement.order_by(SegmentationRun.created_at.desc(), SegmentationRun.id.desc())
        )

    def payload(self, run_id: str) -> dict[str, Any]:
        run = self.session.get(SegmentationRun, run_id)
        if run is None:
            raise LookupError("segmentation run not found")
        return {
            "id": run.id,
            "snapshot_id": run.snapshot_id,
            "algorithm": run.algorithm,
            "configuration": run.configuration,
            "fingerprint": run.fingerprint,
            "status": run.status,
            "legacy_provenance": run.legacy_provenance,
            "session_count": self.session.scalar(
                select(func.count())
                .select_from(SegmentationSession)
                .where(SegmentationSession.segmentation_run_id == run.id)
            )
            or 0,
            "episode_count": self.session.scalar(
                select(func.count())
                .select_from(SegmentationEpisode)
                .where(SegmentationEpisode.segmentation_run_id == run.id)
            )
            or 0,
            "membership_count": self.session.scalar(
                select(func.count())
                .select_from(SegmentationMembership)
                .where(SegmentationMembership.segmentation_run_id == run.id)
            )
            or 0,
        }

    @staticmethod
    def _hash(value: object) -> str:
        return hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
