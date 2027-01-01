from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    cast,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm import Session as SASession
from sqlalchemy.types import UserDefinedType

from .database import Base


def new_id() -> str:
    return str(uuid.uuid4())


def now_utc() -> datetime:
    return datetime.now(UTC)


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Corpus(Base, Timestamped):
    __tablename__ = "corpora"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(240))
    language: Mapped[str] = mapped_column(String(16), default="ru")
    source_type: Mapped[str] = mapped_column(String(32), default="mixed")
    privacy_policy: Mapped[str] = mapped_column(String(64), default="LOCAL_ONLY")
    is_validated_language: Mapped[bool] = mapped_column(Boolean, default=True)


class CorpusSnapshot(Base, Timestamped):
    __tablename__ = "corpus_snapshots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    source_hash: Mapped[str] = mapped_column(String(64), index=True)
    parent_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_snapshots.id"), index=True
    )
    manifest_hash: Mapped[str] = mapped_column(String(64), index=True)
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    label: Mapped[str] = mapped_column(String(240), default="initial")


class SourceArtifact(Base, Timestamped):
    __tablename__ = "source_artifacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    original_name: Mapped[str] = mapped_column(String(500))
    media_type: Mapped[str] = mapped_column(String(160), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer)
    object_path: Mapped[str] = mapped_column(Text)


class ImportRun(Base, Timestamped):
    __tablename__ = "import_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id"), index=True)
    source_hash: Mapped[str] = mapped_column(String(64), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    source_namespace: Mapped[str] = mapped_column(String(240))
    original_name: Mapped[str] = mapped_column(String(500))
    media_type: Mapped[str] = mapped_column(String(160))
    object_path: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(Integer)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), index=True)
    parent_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_snapshots.id"), index=True
    )
    snapshot_id: Mapped[str | None] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="running", index=True)
    processed_messages: Mapped[int] = mapped_column(Integer, default=0)
    imported_messages: Mapped[int] = mapped_column(Integer, default=0)
    imported_participants: Mapped[int] = mapped_column(Integer, default=0)
    reused_messages: Mapped[int] = mapped_column(Integer, default=0)
    appended_revisions: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class Participant(Base, Timestamped):
    __tablename__ = "participants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    display_name: Mapped[str] = mapped_column(String(240))
    pseudonym: Mapped[str] = mapped_column(String(80))


class ParticipantIdentity(Base, Timestamped):
    __tablename__ = "participant_identities"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    participant_id: Mapped[str] = mapped_column(
        ForeignKey("participants.id", ondelete="CASCADE"), index=True
    )
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    source_namespace: Mapped[str] = mapped_column(String(240))
    external_id: Mapped[str] = mapped_column(String(240))
    display_name: Mapped[str] = mapped_column(String(240))
    __table_args__ = (
        Index(
            "uq_identity_corpus_namespace_external",
            "corpus_id",
            "platform",
            "source_namespace",
            "external_id",
            unique=True,
        ),
    )


class ParticipantAccountLink(Base, Timestamped):
    """Auditable, reversible non-destructive link marking two accounts as related to one person."""

    __tablename__ = "participant_account_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    participant_a_id: Mapped[str] = mapped_column(
        ForeignKey("participants.id", ondelete="CASCADE"), index=True
    )
    participant_b_id: Mapped[str] = mapped_column(
        ForeignKey("participants.id", ondelete="CASCADE"), index=True
    )
    relation_kind: Mapped[str] = mapped_column(String(32), default="same_person_confirmed")
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    reason: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(120), default="operator")
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    revoked_by: Mapped[str | None] = mapped_column(String(120))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(
            "ix_account_link_corpus_pair",
            "corpus_id",
            "participant_a_id",
            "participant_b_id",
        ),
    )


class ExcludedPerson(Base, Timestamped):
    """A person removed from every later import. Not tied to one corpus."""

    __tablename__ = "excluded_people"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    external_id: Mapped[str] = mapped_column(String(240), unique=True)
    checked_corpus_ids: Mapped[list[str]] = mapped_column(JSON, default=list)


class UpdatedAt:
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )


class OwnerProfile(Base, Timestamped, UpdatedAt):
    """Who the owner is in one corpus. Working notes, not evidence."""

    __tablename__ = "owner_profiles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="CASCADE"), unique=True
    )
    participant_id: Mapped[str] = mapped_column(
        ForeignKey("participants.id", ondelete="CASCADE"), index=True
    )
    include_linked_accounts: Mapped[bool] = mapped_column(Boolean, default=True)
    ignored_participant_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")


_ACTIVE_GOAL = text("status = 'active'")


class OwnerGoal(Base, Timestamped, UpdatedAt):
    __tablename__ = "owner_goals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), default="active")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(
            "uq_owner_goals_one_active",
            "corpus_id",
            unique=True,
            postgresql_where=_ACTIVE_GOAL,
            sqlite_where=_ACTIVE_GOAL,
        ),
    )


class OwnerStep(Base, Timestamped, UpdatedAt):
    __tablename__ = "owner_steps"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    goal_id: Mapped[str] = mapped_column(
        ForeignKey("owner_goals.id", ondelete="CASCADE"), index=True
    )
    week_start: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(32))
    snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="SET NULL"), index=True
    )
    if_text: Mapped[str] = mapped_column(Text)
    then_text: Mapped[str] = mapped_column(Text)
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    candidates: Mapped[list[str]] = mapped_column(JSON, default=list)
    chosen_participant_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id", ondelete="SET NULL"), index=True
    )
    state: Mapped[str] = mapped_column(String(16), default="proposed")
    note: Mapped[str | None] = mapped_column(String(500))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("goal_id", "week_start", "kind", name="uq_owner_steps_week_kind"),
    )


class Conversation(Base, Timestamped):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    source_namespace: Mapped[str] = mapped_column(String(240))
    external_id: Mapped[str] = mapped_column(String(240))
    title: Mapped[str] = mapped_column(String(500))
    goal: Mapped[str] = mapped_column(String(64), default="informal_social")
    __table_args__ = (
        Index(
            "uq_conversation_source_identity",
            "corpus_id",
            "platform",
            "source_namespace",
            "external_id",
            unique=True,
        ),
    )


class Message(Base, Timestamped):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(240))
    sender_id: Mapped[str | None] = mapped_column(ForeignKey("participants.id"), index=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source_local_timestamp: Mapped[str] = mapped_column(String(80))
    source_timezone_assumption: Mapped[str | None] = mapped_column(String(120))
    resolved_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    resolution_confidence: Mapped[float] = mapped_column(Float, default=1.0)
    reply_to_external_id: Mapped[str | None] = mapped_column(String(240), index=True)
    message_type: Mapped[str] = mapped_column(String(40), default="message")
    source_tombstone: Mapped[bool] = mapped_column(Boolean, default=False)
    raw_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (
        Index("uq_message_conversation_external", "conversation_id", "external_id", unique=True),
        Index(
            "ix_messages_conversation_resolved_id",
            "conversation_id",
            "resolved_timestamp",
            "id",
        ),
        Index("ix_messages_conv_sent_id", "conversation_id", "sent_at", "id"),
        Index(
            "ix_messages_conv_reply_to_ext",
            "conversation_id",
            "reply_to_external_id",
            postgresql_where=text("reply_to_external_id IS NOT NULL"),
            sqlite_where=text("reply_to_external_id IS NOT NULL"),
        ),
    )


class MessageRevision(Base, Timestamped):
    __tablename__ = "message_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    revision_number: Mapped[int] = mapped_column(Integer, default=1)
    text: Mapped[str] = mapped_column(Text, default="")
    text_hash: Mapped[str] = mapped_column(String(64), index=True)
    language: Mapped[str] = mapped_column(String(16), default="ru")
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision_kind: Mapped[str] = mapped_column(String(24), default="original")
    __table_args__ = (Index("uq_message_revision", "message_id", "revision_number", unique=True),)


class SnapshotMessageRevision(Base, Timestamped):
    __tablename__ = "snapshot_message_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), index=True
    )
    __table_args__ = (
        UniqueConstraint("snapshot_id", "message_id", name="uq_snapshot_message"),
        UniqueConstraint("snapshot_id", "revision_id", name="uq_snapshot_revision"),
        Index("ix_smr_snapshot_msg_rev", "snapshot_id", "message_id", "revision_id"),
    )


class SnapshotMessageObservation(Base, Timestamped):
    """Immutable snapshot observation of message presence, reactions, and merge provenance."""

    __tablename__ = "snapshot_message_observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), index=True
    )
    presence_status: Mapped[str] = mapped_column(String(32), default="observed", index=True)
    reactions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    reactions_hash: Mapped[str] = mapped_column(String(64), index=True)
    observed_sender_name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    merge_provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("snapshot_id", "message_id", name="uq_snapshot_message_observation"),
    )


class AttachmentRef(Base, Timestamped):
    __tablename__ = "attachment_refs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str | None] = mapped_column(String(160))
    caption: Mapped[str | None] = mapped_column(Text)
    source_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class InteractionEvent(Base, Timestamped):
    __tablename__ = "interaction_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"), index=True)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("participants.id"), index=True)
    target_participant_id: Mapped[str | None] = mapped_column(ForeignKey("participants.id"))
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ConversationSession(Base, Timestamped):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    segmentation_version: Mapped[str] = mapped_column(String(64))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    gap_hours: Mapped[int] = mapped_column(Integer, default=8)


class Episode(Base, Timestamped):
    __tablename__ = "episodes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(500), default="Эпизод")
    status: Mapped[str] = mapped_column(String(24), default="provisional")
    confidence: Mapped[float | None] = mapped_column(Float)


class EpisodeMessage(Base, Timestamped):
    __tablename__ = "episode_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    __table_args__ = (Index("uq_episode_message", "episode_id", "message_id", unique=True),)


class SegmentationRun(Base, Timestamped):
    __tablename__ = "segmentation_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    algorithm: Mapped[str] = mapped_column(String(120), index=True)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="completed", index=True)
    legacy_provenance: Mapped[str] = mapped_column(String(80), default="rebuilt_from_snapshot")


class SegmentationSession(Base, Timestamped):
    __tablename__ = "segmentation_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    segmentation_run_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_runs.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint(
            "segmentation_run_id",
            "conversation_id",
            "ordinal",
            name="uq_segmentation_session_ordinal",
        ),
    )


class SegmentationEpisode(Base, Timestamped):
    __tablename__ = "segmentation_episodes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    segmentation_run_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_runs.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_sessions.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint(
            "segmentation_run_id", "session_id", "ordinal", name="uq_segmentation_episode_ordinal"
        ),
    )


class SegmentationMembership(Base, Timestamped):
    __tablename__ = "segmentation_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    segmentation_run_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_runs.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_sessions.id", ondelete="CASCADE"), index=True
    )
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_episodes.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("message_revisions.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint(
            "segmentation_run_id", "revision_id", name="uq_segmentation_membership_revision"
        ),
        UniqueConstraint(
            "episode_id", "ordinal", name="uq_segmentation_membership_episode_ordinal"
        ),
    )


class Utterance(Base, Timestamped):
    __tablename__ = "utterances"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), index=True
    )
    start_codepoint: Mapped[int] = mapped_column(Integer)
    end_codepoint: Mapped[int] = mapped_column(Integer)
    exact_text: Mapped[str] = mapped_column(Text)
    exact_text_hash: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(16), default="ru")


class Span(Base, Timestamped):
    __tablename__ = "spans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), index=True
    )
    start_codepoint: Mapped[int] = mapped_column(Integer)
    end_codepoint: Mapped[int] = mapped_column(Integer)
    exact_text: Mapped[str] = mapped_column(Text)
    exact_text_hash: Mapped[str] = mapped_column(String(64))


class CodebookVersion(Base, Timestamped):
    __tablename__ = "codebook_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    codebook_key: Mapped[str] = mapped_column(String(120), index=True)
    version: Mapped[str] = mapped_column(String(40))
    language: Mapped[str] = mapped_column(String(16))
    content_hash: Mapped[str] = mapped_column(String(64))
    source_path: Mapped[str] = mapped_column(Text)
    validated: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (Index("uq_codebook_version", "codebook_key", "version", unique=True),)


class CodebookArtifact(Base, Timestamped):
    __tablename__ = "codebook_artifacts"
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[str] = mapped_column(Text)


class CodebookRelease(Base, Timestamped):
    __tablename__ = "codebook_releases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    codebook_key: Mapped[str] = mapped_column(String(120), index=True)
    semantic_version: Mapped[str] = mapped_column(String(40))
    language: Mapped[str] = mapped_column(String(16))
    artifact_hash: Mapped[str] = mapped_column(
        ForeignKey("codebook_artifacts.content_hash"), index=True
    )
    validated: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (
        UniqueConstraint("codebook_key", "semantic_version", name="uq_codebook_release"),
    )


class AnalysisRun(Base, Timestamped):
    __tablename__ = "analysis_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    run_type: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        Index(
            "ix_analysis_runs_snap_type_status_created",
            "snapshot_id",
            "run_type",
            "status",
            "created_at",
            "id",
        ),
    )


class AnalysisTask(Base, Timestamped):
    __tablename__ = "analysis_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    task_key: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(24), default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)


class DependencyFingerprint(Base, Timestamped):
    __tablename__ = "dependency_fingerprints"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_tasks.id", ondelete="CASCADE"), index=True
    )
    dependency_type: Mapped[str] = mapped_column(String(80))
    dependency_key: Mapped[str] = mapped_column(String(240))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)


class ExecutionEnvironmentManifest(Base, Timestamped):
    __tablename__ = "execution_environment_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    git_commit: Mapped[str | None] = mapped_column(String(64), index=True)
    uncommitted_changes_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    dependency_lock_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    dependency_inventory_hash: Mapped[str] = mapped_column(String(64), index=True)
    dependency_inventory: Mapped[dict[str, str]] = mapped_column(JSON)
    python_version: Mapped[str] = mapped_column(String(160))
    os: Mapped[dict[str, Any]] = mapped_column(JSON)
    architecture: Mapped[str] = mapped_column(String(120))
    numeric_backend: Mapped[dict[str, Any]] = mapped_column(JSON)
    thread_configuration: Mapped[dict[str, Any]] = mapped_column(JSON)
    hardware: Mapped[dict[str, Any]] = mapped_column(JSON)
    model_runtime_versions: Mapped[dict[str, str]] = mapped_column(JSON)
    deterministic_expected: Mapped[bool] = mapped_column(Boolean, default=False)
    determinism_notes: Mapped[str] = mapped_column(Text)
    missing_provenance: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class AnalysisExecutionAttempt(Base, Timestamped):
    __tablename__ = "analysis_execution_attempts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer)
    environment_manifest_id: Mapped[str] = mapped_column(
        ForeignKey("execution_environment_manifests.id", ondelete="RESTRICT"),
        index=True,
    )
    status: Mapped[str] = mapped_column(String(24), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    environment_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    logical_specification_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    output_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    output_object_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    replay_comparison: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    run: Mapped[AnalysisRun] = relationship()
    environment_manifest: Mapped[ExecutionEnvironmentManifest] = relationship()
    __table_args__ = (
        UniqueConstraint("run_id", "attempt_number", name="uq_analysis_execution_attempt"),
    )


class ImmutablePayloadChunk(Base, Timestamped):
    __tablename__ = "immutable_payload_chunks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    payload_kind: Mapped[str] = mapped_column(String(120), index=True)
    storage_format: Mapped[str] = mapped_column(String(80), index=True)
    object_hash: Mapped[str] = mapped_column(String(64), index=True)
    object_size_bytes: Mapped[int] = mapped_column(Integer)
    row_count: Mapped[int] = mapped_column(Integer)
    revision_ids: Mapped[list[str]] = mapped_column(JSON)
    row_map_hash: Mapped[str] = mapped_column(String(64), index=True)
    dimensions: Mapped[int | None] = mapped_column(Integer)
    dtype: Mapped[str | None] = mapped_column(String(40))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "run_id",
            "payload_kind",
            "object_hash",
            "row_map_hash",
            name="uq_payload_chunk_run_object",
        ),
    )


class Annotation(Base, Timestamped):
    __tablename__ = "annotations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    object_type: Mapped[str] = mapped_column(String(40), index=True)
    object_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(80), index=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(24), default="provisional")
    raw_confidence: Mapped[float | None] = mapped_column(Float)
    calibrated_confidence: Mapped[float | None] = mapped_column(Float)
    alternatives: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    superseded_by: Mapped[str | None] = mapped_column(ForeignKey("annotations.id"), index=True)
    payload_chunk_id: Mapped[str | None] = mapped_column(
        ForeignKey("immutable_payload_chunks.id", ondelete="RESTRICT"), index=True
    )
    payload_row_index: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (
        Index(
            "ix_annotations_active_kind_conf",
            "snapshot_id",
            "kind",
            "raw_confidence",
            "id",
            postgresql_where=text("superseded_by IS NULL"),
            sqlite_where=text("superseded_by IS NULL"),
        ),
        Index(
            "ix_annotations_comparison_keyset",
            "snapshot_id",
            text("raw_confidence DESC"),
            "id",
            postgresql_where=text(
                "superseded_by IS NULL AND kind IN ('dialogue_act', 'epistemic_state')"
            ),
            sqlite_where=text(
                "superseded_by IS NULL AND kind IN ('dialogue_act', 'epistemic_state')"
            ),
        ),
    )


class AnnotationSet(Base, Timestamped):
    __tablename__ = "annotation_sets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    name: Mapped[str] = mapped_column(String(240))
    language: Mapped[str] = mapped_column(String(16), default="ru")
    codebook_key: Mapped[str] = mapped_column(String(120))
    codebook_version: Mapped[str] = mapped_column(String(40))
    codebook_artifact_hash: Mapped[str] = mapped_column(
        ForeignKey("codebook_artifacts.content_hash"), index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    target_size: Mapped[int] = mapped_column(Integer)
    sampling_spec: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    manifest_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("snapshot_id", "name", name="uq_annotation_set_snapshot_name"),
    )


class AnnotationUnit(Base, Timestamped):
    __tablename__ = "annotation_units"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="CASCADE"), index=True
    )
    object_type: Mapped[str] = mapped_column(String(40), default="message")
    object_id: Mapped[str] = mapped_column(String(36), index=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("message_revisions.id"), index=True)
    group_id: Mapped[str] = mapped_column(String(36), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    split: Mapped[str] = mapped_column(String(16), index=True)
    strata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    __table_args__ = (
        UniqueConstraint(
            "annotation_set_id",
            "object_type",
            "object_id",
            "revision_id",
            name="uq_annotation_unit_object",
        ),
    )


class AnnotationSetAnnotation(Base, Timestamped):
    __tablename__ = "annotation_set_annotations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_units.id", ondelete="CASCADE"), index=True
    )
    annotation_id: Mapped[str] = mapped_column(
        ForeignKey("annotations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(24), default="human")
    __table_args__ = (
        UniqueConstraint(
            "annotation_set_id", "unit_id", "annotation_id", name="uq_set_unit_annotation"
        ),
    )


class GoldTaskJudgment(Base, Timestamped):
    __tablename__ = "gold_task_judgments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_units.id", ondelete="CASCADE"), index=True
    )
    task: Mapped[str] = mapped_column(String(80), index=True)
    slot: Mapped[str] = mapped_column(String(16), index=True)
    stage: Mapped[str] = mapped_column(String(24), index=True)
    status: Mapped[str] = mapped_column(String(24), default="NOT_ANNOTATED", index=True)
    annotator: Mapped[str | None] = mapped_column(String(240), index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("unit_id", "task", "slot", name="uq_gold_judgment_unit_task_slot"),
    )


class GoldJudgmentAnnotation(Base, Timestamped):
    __tablename__ = "gold_judgment_annotations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    judgment_id: Mapped[str] = mapped_column(
        ForeignKey("gold_task_judgments.id", ondelete="CASCADE"), index=True
    )
    annotation_id: Mapped[str] = mapped_column(
        ForeignKey("annotations.id", ondelete="CASCADE"), index=True
    )
    __table_args__ = (
        UniqueConstraint("judgment_id", "annotation_id", name="uq_gold_judgment_annotation"),
    )


class SplitUnitPolicy(Base, Timestamped):
    __tablename__ = "split_unit_policies"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="RESTRICT"), index=True
    )
    task: Mapped[str] = mapped_column(String(80), index=True)
    policy_version: Mapped[str] = mapped_column(String(40), default="split-unit-policy@0.1.0")
    generalization_target: Mapped[str] = mapped_column(Text)
    independence_unit: Mapped[str] = mapped_column(String(80))
    grouping_keys: Mapped[list[str]] = mapped_column(JSON)
    connected_groups: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    group_to_split: Mapped[dict[str, str]] = mapped_column(JSON)
    source_versions: Mapped[dict[str, Any]] = mapped_column(JSON)
    identity_versions: Mapped[dict[str, Any]] = mapped_column(JSON)
    claim_scope: Mapped[str] = mapped_column(String(120))
    limitation: Mapped[str | None] = mapped_column(Text)
    manifest_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint(
            "annotation_set_id", "task", name="uq_split_unit_policy_annotation_set_task"
        ),
    )


class ReferenceDriftProtocol(Base, Timestamped):
    __tablename__ = "reference_drift_protocols"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="RESTRICT"), index=True
    )
    repeat_annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="RESTRICT"), unique=True, index=True
    )
    seed: Mapped[str] = mapped_column(String(240))
    original_codebook_key: Mapped[str] = mapped_column(String(120))
    original_codebook_version: Mapped[str] = mapped_column(String(40))
    original_codebook_artifact_hash: Mapped[str] = mapped_column(String(64))
    repeated_codebook_key: Mapped[str] = mapped_column(String(120))
    repeated_codebook_version: Mapped[str] = mapped_column(String(40))
    repeated_codebook_artifact_hash: Mapped[str] = mapped_column(String(64))
    washout_period_seconds: Mapped[int] = mapped_column(Integer)
    cadence_seconds: Mapped[int] = mapped_column(Integer)
    first_repeat_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    sentinel_manifest: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    manifest_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReferenceDriftAssignment(Base, Timestamped):
    __tablename__ = "reference_drift_assignments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    protocol_id: Mapped[str] = mapped_column(
        ForeignKey("reference_drift_protocols.id", ondelete="RESTRICT"), index=True
    )
    cycle_index: Mapped[int] = mapped_column(Integer, index=True)
    original_judgment_id: Mapped[str] = mapped_column(
        ForeignKey("gold_task_judgments.id", ondelete="RESTRICT"), index=True
    )
    repeat_annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="RESTRICT"), index=True
    )
    repeat_unit_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_units.id", ondelete="RESTRICT"), index=True
    )
    repeated_judgment_id: Mapped[str] = mapped_column(
        ForeignKey("gold_task_judgments.id", ondelete="RESTRICT"), unique=True, index=True
    )
    original_annotator_identity: Mapped[str] = mapped_column(String(240), index=True)
    scheduled_repeat_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    scheduled_repeat_before: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "protocol_id",
            "cycle_index",
            "original_judgment_id",
            name="uq_reference_drift_assignment_cycle_original",
        ),
    )


class ReferenceDriftCheck(Base, Timestamped):
    __tablename__ = "reference_drift_checks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    protocol_id: Mapped[str] = mapped_column(
        ForeignKey("reference_drift_protocols.id", ondelete="RESTRICT"), index=True
    )
    original_judgment_id: Mapped[str] = mapped_column(
        ForeignKey("gold_task_judgments.id", ondelete="RESTRICT"), index=True
    )
    repeated_judgment_id: Mapped[str | None] = mapped_column(
        ForeignKey("gold_task_judgments.id", ondelete="RESTRICT"), index=True
    )
    cycle_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scheduled_repeat_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scheduled_repeat_before: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    washout_period_seconds: Mapped[int] = mapped_column(Integer)
    original_codebook_version: Mapped[str] = mapped_column(String(160))
    repeated_codebook_version: Mapped[str | None] = mapped_column(String(160))
    original_annotator_identity: Mapped[str] = mapped_column(String(240))
    repeated_annotator_identity: Mapped[str | None] = mapped_column(String(240))
    eligibility_status: Mapped[str] = mapped_column(String(24), index=True)
    exact_match: Mapped[bool | None] = mapped_column(Boolean)
    endpoint_match: Mapped[bool | None] = mapped_column(Boolean)
    eligibility_reasons: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    disagreement_reason: Mapped[str | None] = mapped_column(Text)
    repeated_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class ChronologicalEvaluationManifest(Base, Timestamped):
    __tablename__ = "chronological_evaluation_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="RESTRICT"), index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    evaluation_version: Mapped[str] = mapped_column(
        String(40), default="chronological-evaluation@0.2.0"
    )
    split_policy_ids: Mapped[list[str]] = mapped_column(JSON)
    producer_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    producer_hash: Mapped[str] = mapped_column(String(64), index=True)
    codebook_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    slice_spec: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    minimum_support: Mapped[dict[str, Any]] = mapped_column(JSON)
    operating_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    manifest_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ChronologicalEvaluationResult(Base, Timestamped):
    __tablename__ = "chronological_evaluation_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    manifest_id: Mapped[str] = mapped_column(
        ForeignKey("chronological_evaluation_manifests.id", ondelete="RESTRICT"),
        unique=True,
        index=True,
    )
    report: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class ReferencePromotionManifest(Base, Timestamped):
    __tablename__ = "reference_promotion_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_set_id: Mapped[str] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="RESTRICT"), index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    evaluation_version: Mapped[str] = mapped_column(String(40), default="reference-promotion@0.1.0")
    split_policy_ids: Mapped[list[str]] = mapped_column(JSON)
    development_population_hash: Mapped[str] = mapped_column(String(64), index=True)
    heldout_population_hash: Mapped[str] = mapped_column(String(64), index=True)
    producer_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    producer_hash: Mapped[str] = mapped_column(String(64), index=True)
    codebook_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    comparison_protocol: Mapped[dict[str, Any]] = mapped_column(JSON)
    uncertainty_procedure: Mapped[dict[str, Any]] = mapped_column(JSON)
    trained_annotator_baseline: Mapped[dict[str, Any]] = mapped_column(JSON)
    reference_independence: Mapped[dict[str, Any]] = mapped_column(JSON)
    operating_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    retrieval_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    manifest_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReferencePromotionResult(Base, Timestamped):
    __tablename__ = "reference_promotion_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    manifest_id: Mapped[str] = mapped_column(
        ForeignKey("reference_promotion_manifests.id", ondelete="RESTRICT"),
        unique=True,
        index=True,
    )
    report: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class AnnotationReview(Base, Timestamped):
    __tablename__ = "annotation_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_id: Mapped[str] = mapped_column(ForeignKey("annotations.id"), index=True)
    decision: Mapped[str] = mapped_column(String(24))
    reviewer: Mapped[str] = mapped_column(String(240))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class PropositionMention(Base, Timestamped):
    __tablename__ = "proposition_mentions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_id: Mapped[str] = mapped_column(ForeignKey("annotations.id"), unique=True)
    utterance_id: Mapped[str] = mapped_column(ForeignKey("utterances.id"), index=True)
    span_id: Mapped[str] = mapped_column(ForeignKey("spans.id"), index=True)
    normalized_text: Mapped[str] = mapped_column(Text)
    proposition_type: Mapped[str] = mapped_column(String(40), default="claim")
    language: Mapped[str] = mapped_column(String(16), default="ru")


class ConceptMention(Base, Timestamped):
    __tablename__ = "concept_mentions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    source_annotation_id: Mapped[str | None] = mapped_column(
        ForeignKey("annotations.id", ondelete="RESTRICT"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    start_codepoint: Mapped[int] = mapped_column(Integer)
    end_codepoint: Mapped[int] = mapped_column(Integer)
    exact_text: Mapped[str] = mapped_column(Text)
    exact_text_hash: Mapped[str] = mapped_column(String(64), index=True)
    normalized_text: Mapped[str] = mapped_column(Text)
    mention_kind: Mapped[str] = mapped_column(String(40), index=True)
    language: Mapped[str] = mapped_column(String(16), default="ru")
    producer: Mapped[str] = mapped_column(String(160))
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class SemanticIdentityCandidate(Base, Timestamped):
    __tablename__ = "semantic_identity_candidates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    source_scope: Mapped[str] = mapped_column(String(32), index=True)
    source_id: Mapped[str] = mapped_column(String(36), index=True)
    target_scope: Mapped[str] = mapped_column(String(32), index=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    lexical_signal: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    lemma_signal: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    entity_signal: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    srl_signal: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    encoder_signal: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    raw_similarity: Mapped[float | None] = mapped_column(Float)
    calibrated_probability: Mapped[float | None] = mapped_column(Float)
    score_semantics: Mapped[str] = mapped_column(String(120))
    candidate_state: Mapped[str] = mapped_column(String(48), default="PROVISIONAL")
    alternatives: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "source_scope",
            "source_id",
            "target_scope",
            "target_id",
            name="uq_semantic_identity_candidate_pair",
        ),
    )


class SemanticIdentityReview(Base, Timestamped):
    __tablename__ = "semantic_identity_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("semantic_identity_candidates.id", ondelete="RESTRICT"), index=True
    )
    review_sequence: Mapped[int] = mapped_column(Integer)
    reviewer: Mapped[str] = mapped_column(String(240))
    decision: Mapped[str] = mapped_column(String(24), index=True)
    relation_type: Mapped[str | None] = mapped_column(String(40), index=True)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "candidate_id", "review_sequence", name="uq_semantic_identity_review_sequence"
        ),
    )


class ConceptCluster(Base, Timestamped):
    __tablename__ = "concept_clusters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    cluster_key: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    predecessor_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    decision_type: Mapped[str] = mapped_column(String(24), default="CREATE")
    identity_level: Mapped[str] = mapped_column(String(48), index=True)
    identity_key_version: Mapped[str] = mapped_column(String(64))
    validation_status: Mapped[str] = mapped_column(String(32), default="UNEVALUATED")
    validation_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint("cluster_key", "version", name="uq_concept_cluster_version"),
    )


class ConceptClusterMembership(Base, Timestamped):
    __tablename__ = "concept_cluster_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cluster_id: Mapped[str] = mapped_column(
        ForeignKey("concept_clusters.id", ondelete="RESTRICT"), index=True
    )
    mention_id: Mapped[str] = mapped_column(
        ForeignKey("concept_mentions.id", ondelete="RESTRICT"), index=True
    )
    membership_basis: Mapped[str] = mapped_column(String(48))
    exact_identity_key: Mapped[str | None] = mapped_column(String(64), index=True)
    review_id: Mapped[str | None] = mapped_column(
        ForeignKey("semantic_identity_reviews.id", ondelete="RESTRICT"), index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint("cluster_id", "mention_id", name="uq_concept_cluster_membership"),
    )


class PropositionCluster(Base, Timestamped):
    __tablename__ = "proposition_clusters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    cluster_key: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    predecessor_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    decision_type: Mapped[str] = mapped_column(String(24), default="CREATE")
    identity_level: Mapped[str] = mapped_column(String(48), index=True)
    identity_key_version: Mapped[str] = mapped_column(String(64))
    validation_status: Mapped[str] = mapped_column(String(32), default="UNEVALUATED")
    validation_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint("cluster_key", "version", name="uq_proposition_cluster_version"),
    )


class PropositionClusterMembership(Base, Timestamped):
    __tablename__ = "proposition_cluster_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cluster_id: Mapped[str] = mapped_column(
        ForeignKey("proposition_clusters.id", ondelete="RESTRICT"), index=True
    )
    proposition_id: Mapped[str] = mapped_column(
        ForeignKey("proposition_mentions.id", ondelete="RESTRICT"), index=True
    )
    membership_basis: Mapped[str] = mapped_column(String(48))
    exact_identity_key: Mapped[str | None] = mapped_column(String(64), index=True)
    review_id: Mapped[str | None] = mapped_column(
        ForeignKey("semantic_identity_reviews.id", ondelete="RESTRICT"), index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint("cluster_id", "proposition_id", name="uq_proposition_cluster_membership"),
    )


class SemanticIdentityRelation(Base, Timestamped):
    __tablename__ = "semantic_identity_relations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    source_scope: Mapped[str] = mapped_column(String(32), index=True)
    source_id: Mapped[str] = mapped_column(String(36), index=True)
    target_scope: Mapped[str] = mapped_column(String(32), index=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    relation_type: Mapped[str] = mapped_column(String(40), index=True)
    identity_level: Mapped[str] = mapped_column(String(48))
    review_id: Mapped[str | None] = mapped_column(
        ForeignKey("semantic_identity_reviews.id", ondelete="RESTRICT"), index=True
    )
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class OutcomeObject(Base, Timestamped):
    __tablename__ = "outcome_objects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    discovery_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    semantic_identity_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    segmentation_run_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_runs.id", ondelete="RESTRICT"), index=True
    )
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_episodes.id", ondelete="RESTRICT"), index=True
    )
    object_type: Mapped[str] = mapped_column(String(32), index=True)
    source_message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    source_revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    source_annotation_id: Mapped[str | None] = mapped_column(
        ForeignKey("annotations.id", ondelete="RESTRICT"), index=True
    )
    source_start_codepoint: Mapped[int] = mapped_column(Integer)
    source_end_codepoint: Mapped[int] = mapped_column(Integer)
    exact_text: Mapped[str] = mapped_column(Text)
    exact_text_hash: Mapped[str] = mapped_column(String(64), index=True)
    endpoint: Mapped[dict[str, Any]] = mapped_column(JSON)
    producer: Mapped[str] = mapped_column(String(160))
    discovery_basis: Mapped[str] = mapped_column(String(48), index=True)
    record_status: Mapped[str] = mapped_column(String(32), index=True)
    review: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    alternatives: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class OutcomeParticipant(Base, Timestamped):
    __tablename__ = "outcome_participants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    outcome_object_id: Mapped[str] = mapped_column(
        ForeignKey("outcome_objects.id", ondelete="RESTRICT"), index=True
    )
    participant_id: Mapped[str] = mapped_column(
        ForeignKey("participants.id", ondelete="RESTRICT"), index=True
    )
    role: Mapped[str] = mapped_column(String(48), index=True)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "outcome_object_id",
            "participant_id",
            "role",
            name="uq_outcome_participant_role",
        ),
    )


class OutcomeEvent(Base, Timestamped):
    __tablename__ = "outcome_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    outcome_object_id: Mapped[str] = mapped_column(
        ForeignKey("outcome_objects.id", ondelete="RESTRICT"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_episodes.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(40), index=True)
    observation_state: Mapped[str] = mapped_column(String(24), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source_message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    source_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    actor_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id", ondelete="RESTRICT"), index=True
    )
    endpoint: Mapped[dict[str, Any]] = mapped_column(JSON)
    producer: Mapped[str] = mapped_column(String(160))
    review: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    alternatives: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint("outcome_object_id", "sequence", name="uq_outcome_event_sequence"),
    )


class EpisodeGoal(Base, Timestamped):
    __tablename__ = "episode_goals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    segmentation_run_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_runs.id", ondelete="RESTRICT"), index=True
    )
    episode_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_episodes.id", ondelete="RESTRICT"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    goal: Mapped[str] = mapped_column(String(48), index=True)
    action: Mapped[str] = mapped_column(String(16), index=True)
    basis: Mapped[str] = mapped_column(String(32), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    producer: Mapped[str] = mapped_column(String(160))
    review: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    alternatives: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (UniqueConstraint("episode_id", "sequence", name="uq_episode_goal_sequence"),)


class KnowledgeEvent(Base, Timestamped):
    __tablename__ = "knowledge_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    semantic_identity_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    segmentation_run_id: Mapped[str] = mapped_column(
        ForeignKey("segmentation_runs.id", ondelete="RESTRICT"), index=True
    )
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    subject_scope: Mapped[str] = mapped_column(String(24), index=True)
    subject_id: Mapped[str] = mapped_column(String(36), index=True)
    identity_reference: Mapped[dict[str, Any]] = mapped_column(JSON)
    actor_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id", ondelete="RESTRICT"), index=True
    )
    source_participant_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id", ondelete="RESTRICT"), index=True
    )
    recipient_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id", ondelete="RESTRICT"), index=True
    )
    source_message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    source_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    source_start_codepoint: Mapped[int | None] = mapped_column(Integer)
    source_end_codepoint: Mapped[int | None] = mapped_column(Integer)
    decision_outcome_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("outcome_objects.id", ondelete="RESTRICT"), index=True
    )
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    exposure_level: Mapped[str] = mapped_column(String(24), index=True)
    exposure_basis: Mapped[dict[str, Any]] = mapped_column(JSON)
    uncertainty: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    producer: Mapped[str] = mapped_column(String(160))
    review: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    alternatives: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class PropositionRelation(Base, Timestamped):
    __tablename__ = "proposition_relations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str | None] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    source_proposition_id: Mapped[str] = mapped_column(
        ForeignKey("proposition_mentions.id"), index=True
    )
    target_proposition_id: Mapped[str] = mapped_column(
        ForeignKey("proposition_mentions.id"), index=True
    )
    relation_type: Mapped[str] = mapped_column(String(40), index=True)
    annotation_id: Mapped[str] = mapped_column(ForeignKey("annotations.id"), unique=True)
    confidence: Mapped[float | None] = mapped_column(Float)
    scoring_method: Mapped[str] = mapped_column(String(80), default="legacy")
    status: Mapped[str] = mapped_column(String(24), default="provisional")


class StanceObservation(Base, Timestamped):
    __tablename__ = "stance_observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_id: Mapped[str] = mapped_column(ForeignKey("annotations.id"), unique=True)
    holder_id: Mapped[str] = mapped_column(ForeignKey("participants.id"), index=True)
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    position: Mapped[str] = mapped_column(String(24))
    strength: Mapped[float] = mapped_column(Float)
    certainty: Mapped[float] = mapped_column(Float)
    target_weight: Mapped[float] = mapped_column(Float, default=1.0)
    resolution_status: Mapped[str] = mapped_column(String(24), default="RESOLVED")


class EpistemicObservation(Base, Timestamped):
    __tablename__ = "epistemic_observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    annotation_id: Mapped[str] = mapped_column(ForeignKey("annotations.id"), unique=True)
    holder_id: Mapped[str] = mapped_column(ForeignKey("participants.id"), index=True)
    proposition_id: Mapped[str] = mapped_column(ForeignKey("proposition_mentions.id"), index=True)
    polarity: Mapped[str] = mapped_column(String(24))
    commitment: Mapped[float] = mapped_column(Float)
    certainty: Mapped[float] = mapped_column(Float)
    evidential_basis: Mapped[str] = mapped_column(String(80))
    attributed_source_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id"), index=True
    )


class ResponseRelation(Base, Timestamped):
    __tablename__ = "response_relations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    source_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    target_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    source_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("message_revisions.id"), index=True
    )
    target_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("message_revisions.id"), index=True
    )
    relation_type: Mapped[str] = mapped_column(String(40), default="RESPONDS_TO")
    annotation_id: Mapped[str | None] = mapped_column(ForeignKey("annotations.id"))
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    explicit: Mapped[bool] = mapped_column(Boolean, default=False)
    scoring_method: Mapped[str] = mapped_column(String(80), default="legacy")
    rank: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="provisional")
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "source_message_id",
            "target_message_id",
            "scoring_method",
            name="uq_response_candidate_run_source_target_method",
        ),
        Index("ix_response_relations_snapshot_annotation", "snapshot_id", "annotation_id"),
        Index(
            "ix_response_relations_explicit_endpoints",
            "source_message_id",
            "target_message_id",
            postgresql_where=text("explicit IS TRUE"),
            sqlite_where=text("explicit IS 1"),
        ),
    )


class DiscourseRelation(Base, Timestamped):
    __tablename__ = "discourse_relations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    source_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    target_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    source_revision_id: Mapped[str] = mapped_column(ForeignKey("message_revisions.id"), index=True)
    target_revision_id: Mapped[str] = mapped_column(ForeignKey("message_revisions.id"), index=True)
    relation_type: Mapped[str] = mapped_column(String(40), index=True)
    annotation_id: Mapped[str] = mapped_column(ForeignKey("annotations.id"), index=True)
    scoring_method: Mapped[str] = mapped_column(String(80))
    raw_score: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(24), default="provisional")
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "source_message_id",
            "target_message_id",
            "relation_type",
            "scoring_method",
            name="uq_discourse_relation_run_endpoints_type_method",
        ),
        Index("ix_discourse_relations_snap_run_status", "snapshot_id", "run_id", "status"),
    )


class MessageFeature(Base, Timestamped):
    __tablename__ = "message_features"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("message_revisions.id"), index=True)
    feature_type: Mapped[str] = mapped_column(String(80), index=True)
    producer_hash: Mapped[str] = mapped_column(String(64), index=True)
    dimensions: Mapped[int] = mapped_column(Integer)
    values: Mapped[list[float]] = mapped_column(JSON)
    payload_chunk_id: Mapped[str | None] = mapped_column(
        ForeignKey("immutable_payload_chunks.id", ondelete="RESTRICT"), index=True
    )
    payload_row_index: Mapped[int | None] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    input_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    input_availability_status: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", index=True
    )
    fit_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    fit_availability_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN", index=True)
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    availability_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN", index=True)
    support_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    support_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    availability_provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "revision_id",
            "feature_type",
            "producer_hash",
            name="uq_message_feature_snapshot_revision_producer",
        ),
    )


class FeatureSetManifest(Base, Timestamped):
    __tablename__ = "feature_set_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    feature_type: Mapped[str] = mapped_column(String(80), index=True)
    producer: Mapped[str] = mapped_column(String(240), index=True)
    model_revision: Mapped[str | None] = mapped_column(String(240), index=True)
    producer_hash: Mapped[str] = mapped_column(String(64), index=True)
    producer_run_ids: Mapped[list[str]] = mapped_column(JSON)
    configuration_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(24), default="completed", index=True)
    revision_ids: Mapped[list[str]] = mapped_column(JSON)
    missing_revision_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    membership_hash: Mapped[str] = mapped_column(String(64), index=True)
    coverage_count: Mapped[int] = mapped_column(Integer)
    missing_count: Mapped[int] = mapped_column(Integer)
    dimensions: Mapped[int] = mapped_column(Integer)
    dtype: Mapped[str] = mapped_column(String(40), default="float64")
    normalization: Mapped[str] = mapped_column(String(80), default="unspecified")
    truncation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    language_routing: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    fit_population: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    max_input_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_availability_status: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", index=True
    )
    max_fit_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fit_availability_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN", index=True)
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    availability_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN", index=True)
    support_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    support_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    availability_provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class PopulationManifest(Base, Timestamped):
    __tablename__ = "population_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    selector: Mapped[str] = mapped_column(String(120), index=True)
    selector_version: Mapped[str] = mapped_column(String(80), index=True)
    resolved_dependency_runs: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    membership_object_hash: Mapped[str] = mapped_column(String(64), index=True)
    exclusion_object_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    population_hash: Mapped[str] = mapped_column(String(64), index=True)
    population_count: Mapped[int] = mapped_column(Integer)
    exclusion_count: Mapped[int] = mapped_column(Integer, default=0)
    source_lineage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="completed", index=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class ObservationWindow(Base, Timestamped):
    __tablename__ = "observation_windows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="RESTRICT"), index=True
    )
    profile_version: Mapped[str] = mapped_column(String(80), index=True)
    source_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    source_import_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("import_runs.id", ondelete="RESTRICT"), index=True
    )
    source_artifact_id: Mapped[str | None] = mapped_column(
        ForeignKey("source_artifacts.id", ondelete="RESTRICT"), index=True
    )
    observed_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    export_cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    export_cutoff_status: Mapped[str] = mapped_column(String(24))
    starts_mid_conversation: Mapped[bool | None] = mapped_column(Boolean)
    starts_mid_conversation_status: Mapped[str] = mapped_column(String(24))
    end_at_cutoff: Mapped[bool | None] = mapped_column(Boolean)
    end_at_cutoff_status: Mapped[str] = mapped_column(String(24))
    censor_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    censor_basis: Mapped[str] = mapped_column(String(64))
    prior_history_status: Mapped[str] = mapped_column(String(32))
    source_lineage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "conversation_id",
            "profile_version",
            name="uq_observation_window_snapshot_conversation_version",
        ),
    )


class SourceCompletenessProfile(Base, Timestamped):
    __tablename__ = "source_completeness_profiles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    observation_window_id: Mapped[str] = mapped_column(
        ForeignKey("observation_windows.id", ondelete="RESTRICT"), unique=True, index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="RESTRICT"), index=True
    )
    profile_version: Mapped[str] = mapped_column(String(80), index=True)
    missing_reply_targets: Mapped[dict[str, Any]] = mapped_column(JSON)
    tombstone_evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    unknown_senders: Mapped[dict[str, Any]] = mapped_column(JSON)
    join_leave_event_coverage: Mapped[dict[str, Any]] = mapped_column(JSON)
    reaction_coverage: Mapped[dict[str, Any]] = mapped_column(JSON)
    edit_coverage: Mapped[dict[str, Any]] = mapped_column(JSON)
    timestamp_confidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "conversation_id",
            "profile_version",
            name="uq_source_completeness_snapshot_conversation_version",
        ),
    )


class OpportunitySet(Base, Timestamped):
    __tablename__ = "opportunity_sets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    estimand: Mapped[str] = mapped_column(String(80), index=True)
    policy: Mapped[str] = mapped_column(String(120), index=True)
    policy_version: Mapped[str] = mapped_column(String(80), index=True)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON)
    observation_profile_ids: Mapped[dict[str, str]] = mapped_column(JSON)
    observation_profile_hashes: Mapped[dict[str, str]] = mapped_column(JSON)
    risk_set_count: Mapped[int] = mapped_column(Integer)
    resolved_sender_event_count: Mapped[int] = mapped_column(Integer)
    response_opportunity_count: Mapped[int] = mapped_column(Integer)
    choice_informative_count: Mapped[int] = mapped_column(Integer)
    observed_receiver_mismatch_count: Mapped[int] = mapped_column(Integer)
    excluded_observed_event_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="completed", index=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class RiskSet(Base, Timestamped):
    __tablename__ = "risk_sets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    opportunity_set_id: Mapped[str] = mapped_column(
        ForeignKey("opportunity_sets.id", ondelete="RESTRICT"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    event_message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="RESTRICT"), index=True
    )
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    sender_id: Mapped[str | None] = mapped_column(ForeignKey("participants.id"), index=True)
    observed_relation_id: Mapped[str | None] = mapped_column(
        ForeignKey("response_relations.id", ondelete="RESTRICT"), index=True
    )
    observed_target_message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    observed_receiver_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id"), index=True
    )
    eligible_receiver_ids: Mapped[list[str]] = mapped_column(JSON)
    eligible_receiver_count: Mapped[int] = mapped_column(Integer)
    eligibility_basis: Mapped[str] = mapped_column(String(120), index=True)
    event_status: Mapped[str] = mapped_column(String(64), index=True)
    exclusion_reason: Mapped[str | None] = mapped_column(String(120), index=True)
    observed_receiver_mismatch: Mapped[bool] = mapped_column(Boolean, default=False)
    response_opportunity: Mapped[bool] = mapped_column(Boolean, default=False)
    choice_informative: Mapped[bool] = mapped_column(Boolean, default=False)
    stable_order_key: Mapped[dict[str, Any]] = mapped_column(JSON)
    uncertainty: Mapped[dict[str, Any]] = mapped_column(JSON)
    __table_args__ = (
        UniqueConstraint(
            "opportunity_set_id",
            "ordinal",
            name="uq_risk_set_opportunity_ordinal",
        ),
        UniqueConstraint(
            "opportunity_set_id",
            "event_message_id",
            name="uq_risk_set_opportunity_event",
        ),
    )


class ModelInvocation(Base, Timestamped):
    __tablename__ = "model_invocations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    provider: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(160))
    task: Mapped[str] = mapped_column(String(120))
    privacy_policy: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    estimated_cost: Mapped[float | None] = mapped_column(Float)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(Text)


class RetrievalTrace(Base, Timestamped):
    __tablename__ = "retrieval_traces"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    snapshot_identity_status: Mapped[str] = mapped_column(String(24), index=True)
    snapshot_identity_provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    query: Mapped[str] = mapped_column(Text)
    strategy: Mapped[str] = mapped_column(String(80))
    language: Mapped[str] = mapped_column(String(16), default="ru")
    filters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0)
    returned_count: Mapped[int] = mapped_column(Integer, default=0)
    coverage: Mapped[float] = mapped_column(Float, default=0)
    result_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class MeasurementDefinition(Base, Timestamped):
    __tablename__ = "measurement_definitions"
    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    version: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text)
    unit_of_analysis: Mapped[str] = mapped_column(String(80))
    epistemic_level: Mapped[str] = mapped_column(String(40), default="L2_MEASUREMENT")
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class MeasurementResult(Base, Timestamped):
    __tablename__ = "measurement_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    definition_id: Mapped[str] = mapped_column(ForeignKey("measurement_definitions.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    subject_type: Mapped[str] = mapped_column(String(40), index=True)
    subject_id: Mapped[str] = mapped_column(String(36), index=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validity_report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    superseded_by: Mapped[str | None] = mapped_column(
        ForeignKey("measurement_results.id"), index=True
    )


class Hypothesis(Base, Timestamped):
    __tablename__ = "hypotheses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id"), index=True)
    claim: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="candidate")
    causal_status: Mapped[str] = mapped_column(String(24), default="associational")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Finding(Base, Timestamped):
    __tablename__ = "findings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    hypothesis_id: Mapped[str | None] = mapped_column(ForeignKey("hypotheses.id"), index=True)
    claim: Mapped[str] = mapped_column(Text)
    epistemic_level: Mapped[str] = mapped_column(String(40))
    causal_status: Mapped[str] = mapped_column(String(24))
    supporting_evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    counterevidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    alternative_explanations: Mapped[list[str]] = mapped_column(JSON, default=list)
    sensitivity_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    dependency_dag_root: Mapped[str] = mapped_column(String(240))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    superseded_by: Mapped[str | None] = mapped_column(ForeignKey("findings.id"), index=True)


class DerivationEdge(Base, Timestamped):
    __tablename__ = "derivation_edges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_type: Mapped[str] = mapped_column(String(40), index=True)
    source_id: Mapped[str] = mapped_column(String(36), index=True)
    target_type: Mapped[str] = mapped_column(String(40), index=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    relation: Mapped[str] = mapped_column(String(40), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    __table_args__ = (
        UniqueConstraint(
            "source_type",
            "source_id",
            "target_type",
            "target_id",
            "relation",
            "run_id",
            name="uq_derivation_edge",
        ),
        Index("ix_derivation_edges_run_src", "run_id", "source_type", "source_id"),
    )


class AnalyticalArtifact(Base, Timestamped):
    __tablename__ = "analytical_artifacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("corpus_snapshots.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    artifact_type: Mapped[str] = mapped_column(String(120), index=True)
    analysis_version: Mapped[str] = mapped_column(String(40))
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    validity_report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class SimulationScenario(Base, Timestamped):
    __tablename__ = "simulation_scenarios"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    scenario_key: Mapped[str] = mapped_column(String(160), index=True)
    scenario_version: Mapped[str] = mapped_column(String(40))
    engine: Mapped[str] = mapped_column(String(80), index=True)
    manifest_role: Mapped[str] = mapped_column(String(32), index=True)
    dgp_parameters: Mapped[dict[str, Any]] = mapped_column(JSON)
    observation_process: Mapped[dict[str, Any]] = mapped_column(JSON)
    seed_schedule: Mapped[list[int]] = mapped_column(JSON)
    repetitions: Mapped[int] = mapped_column(Integer)
    estimator_configuration: Mapped[dict[str, Any]] = mapped_column(JSON)
    truth: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "scenario_key",
            "scenario_version",
            "manifest_role",
            name="uq_simulation_scenario_manifest",
        ),
    )


class SimulationRun(Base, Timestamped):
    __tablename__ = "simulation_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    scenario_id: Mapped[str] = mapped_column(
        ForeignKey("simulation_scenarios.id", ondelete="RESTRICT"), index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), unique=True, index=True
    )
    laboratory_version: Mapped[str] = mapped_column(String(40))
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    results: Mapped[dict[str, Any]] = mapped_column(JSON)
    computational_cost: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "scenario_id",
            "laboratory_version",
            name="uq_simulation_run_scenario_laboratory",
        ),
    )


class RecoveryReport(Base, Timestamped):
    __tablename__ = "recovery_reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), index=True
    )
    report_kind: Mapped[str] = mapped_column(String(40), index=True)
    report_version: Mapped[str] = mapped_column(String(40))
    engine: Mapped[str] = mapped_column(String(80), index=True)
    manifest_role: Mapped[str] = mapped_column(String(32), index=True)
    simulation_run_ids: Mapped[list[str]] = mapped_column(JSON)
    source_report_ids: Mapped[list[str]] = mapped_column(JSON)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    eligibility_observations: Mapped[dict[str, Any]] = mapped_column(JSON)
    recovery_tolerances: Mapped[dict[str, Any]] = mapped_column(JSON)
    sample_eligibility_rules: Mapped[dict[str, Any]] = mapped_column(JSON)
    contract_evaluation: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence_status: Mapped[str] = mapped_column(String(64), index=True)
    interpretation_scope: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class SpecificationFamily(Base, Timestamped):
    __tablename__ = "specification_families"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    population_manifest_id: Mapped[str] = mapped_column(
        ForeignKey("population_manifests.id", ondelete="RESTRICT"), index=True
    )
    source_family_id: Mapped[str | None] = mapped_column(
        ForeignKey("specification_families.id", ondelete="RESTRICT"), index=True
    )
    family_key: Mapped[str] = mapped_column(String(160), index=True)
    family_version: Mapped[str] = mapped_column(String(40))
    manifest_role: Mapped[str] = mapped_column(String(32), index=True)
    estimand: Mapped[str] = mapped_column(Text)
    budget: Mapped[int] = mapped_column(Integer)
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSON)
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    selection_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    dependence_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    negative_control_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    population_hash: Mapped[str] = mapped_column(String(64), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class SpecificationEvaluation(Base, Timestamped):
    __tablename__ = "specification_evaluations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    family_id: Mapped[str] = mapped_column(
        ForeignKey("specification_families.id", ondelete="RESTRICT"), index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="RESTRICT"), unique=True, index=True
    )
    evaluation_version: Mapped[str] = mapped_column(String(40))
    member_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    __table_args__ = (
        UniqueConstraint(
            "family_id",
            "evaluation_version",
            name="uq_specification_evaluation_family_version",
        ),
    )


class EvidenceSet(Base, Timestamped):
    __tablename__ = "evidence_sets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    snapshot_manifest_hash: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(240))
    selection_provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    consumed_dependencies: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)


class ComparisonArtifact(Base, Timestamped):
    __tablename__ = "comparison_artifacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    evidence_set_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_sets.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    question: Mapped[str] = mapped_column(String(500))
    comparison_kind: Mapped[str] = mapped_column(String(32), index=True)
    unit: Mapped[str] = mapped_column(String(80))
    slices: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    limitations: Mapped[list[str]] = mapped_column(JSON, default=list)
    consumed_dependencies: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)


class InterpretationRevision(Base, Timestamped):
    __tablename__ = "interpretation_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    interpretation_key: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    predecessor_id: Mapped[str | None] = mapped_column(
        ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    evidence_set_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_sets.id", ondelete="RESTRICT"), index=True
    )
    comparison_id: Mapped[str | None] = mapped_column(
        ForeignKey("comparison_artifacts.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    lens: Mapped[str] = mapped_column(String(32), index=True)
    subject_type: Mapped[str] = mapped_column(String(32), index=True)
    subject_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    claim: Mapped[str] = mapped_column(Text)
    scope_statement: Mapped[str] = mapped_column(Text)
    alternative_explanation: Mapped[str] = mapped_column(Text, default="")
    next_question: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="accepted", index=True)
    producer_kind: Mapped[str] = mapped_column(String(32), default="human")
    reviewer: Mapped[str] = mapped_column(String(120), default="operator")
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    consumed_dependencies: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "interpretation_key",
            "version",
            name="uq_interp_rev_corpus_key_version",
        ),
        UniqueConstraint(
            "corpus_id",
            "predecessor_id",
            name="uq_interp_rev_single_successor",
        ),
        UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_interp_rev_corpus_idempotency",
        ),
    )


class InterpretationPlacement(Base, Timestamped):
    """Mutable live view pointer for shared interpretations (NOT in IMMUTABLE_MODELS)."""

    __tablename__ = "interpretation_placements"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    interpretation_key: Mapped[str] = mapped_column(String(80), index=True)
    view_type: Mapped[str] = mapped_column(String(32), index=True)
    subject_key: Mapped[str] = mapped_column(String(80), default="", index=True)
    subject_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    lens: Mapped[str] = mapped_column(String(32), index=True)
    active_revision_id: Mapped[str] = mapped_column(
        ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"), index=True
    )
    live_status: Mapped[str] = mapped_column(String(32), default="current", index=True)
    invalidation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    invalidated_by_event_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "interpretation_key",
            "view_type",
            "subject_key",
            "lens",
            name="uq_interp_placement_slot",
        ),
        Index(
            "ix_interp_placements_corpus_view_subj_lens",
            "corpus_id",
            "view_type",
            "subject_key",
            "lens",
        ),
    )


class InterpretationChallenge(Base, Timestamped):
    __tablename__ = "interpretation_challenges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    interpretation_revision_id: Mapped[str] = mapped_column(
        ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"), index=True
    )
    outcome: Mapped[str] = mapped_column(String(32), index=True)
    contrary_evidence_set_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_sets.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    rationale: Mapped[str] = mapped_column(Text)
    next_question: Mapped[str] = mapped_column(Text, default="")
    reviewer: Mapped[str] = mapped_column(String(120), default="operator")
    resulting_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_interp_challenge_corpus_idempotency",
        ),
    )


class DependencyInvalidation(Base, Timestamped):
    __tablename__ = "dependency_invalidations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    dependency_type: Mapped[str] = mapped_column(String(40), index=True)
    dependency_key: Mapped[str] = mapped_column(String(160), index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    previous_version_hash: Mapped[str] = mapped_column(String(64))
    new_version_hash: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    affected_placement_count: Mapped[int] = mapped_column(Integer, default=0)
    actor: Mapped[str] = mapped_column(String(120), default="operator")
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "dependency_type",
            "dependency_key",
            "sequence",
            name="uq_dep_invalidation_key_sequence",
        ),
        UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_dep_invalidation_corpus_idempotency",
        ),
        Index("ix_dep_invalidations_corpus_created", "corpus_id", "created_at"),
    )


class SavedInvestigation(Base, Timestamped):
    __tablename__ = "saved_investigations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(240))
    question: Mapped[str] = mapped_column(Text)
    scope: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pinned_snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    pinned_interpretation_revision_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    pinned_evidence_set_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    pinned_comparison_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_saved_inv_corpus_idempotency",
        ),
    )


class ContinuingThread(Base, Timestamped):
    """Immutable versioned continuing-thread / debate history projection (P0.4 & P1.4)."""

    __tablename__ = "continuing_threads"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"), index=True
    )
    thread_key: Mapped[str] = mapped_column(String(160), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    predecessor_id: Mapped[str | None] = mapped_column(
        ForeignKey("continuing_threads.id", ondelete="RESTRICT"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(240))
    topic_summary: Mapped[str] = mapped_column(Text, default="")
    debate_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active")
    reviewer: Mapped[str] = mapped_column(String(120), default="operator")
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    membership_hash: Mapped[str] = mapped_column(String(64), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "thread_key",
            "version",
            name="uq_continuing_thread_key_version",
        ),
        UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_continuing_thread_corpus_idempotency",
        ),
        Index(
            "ix_continuing_threads_corpus_snap_key_ver",
            "corpus_id",
            "snapshot_id",
            "thread_key",
            "version",
        ),
    )


class ContinuingThreadMembership(Base, Timestamped):
    """Immutable ordered turn membership inside a ContinuingThread version.

    The same (message_id, revision_id) may belong to multiple plausible threads
    simultaneously (interleaved threads) while remaining unique per thread version.
    """

    __tablename__ = "continuing_thread_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    thread_id: Mapped[str] = mapped_column(
        ForeignKey("continuing_threads.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    episode_index: Mapped[int] = mapped_column(Integer, default=1)
    position_in_thread: Mapped[int] = mapped_column(Integer, default=0)
    transition_kind: Mapped[str] = mapped_column(String(40), default="context")
    branch_label: Mapped[str] = mapped_column(String(120), default="main")
    membership_status: Mapped[str] = mapped_column(String(32), default="primary")
    attribution_note: Mapped[str] = mapped_column(Text, default="")
    __table_args__ = (
        UniqueConstraint(
            "thread_id",
            "message_id",
            name="uq_continuing_thread_member_msg",
        ),
    )


class ContinuingThreadLink(Base, Timestamped):
    """Immutable versioned link connecting turns/episodes within a ContinuingThread."""

    __tablename__ = "continuing_thread_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    thread_id: Mapped[str] = mapped_column(
        ForeignKey("continuing_threads.id", ondelete="CASCADE"), index=True
    )
    source_message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    source_revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    target_message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="RESTRICT"), index=True
    )
    target_revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="RESTRICT"), index=True
    )
    link_kind: Mapped[str] = mapped_column(String(40), default="cross_episode_continuation")
    evidence_rationale: Mapped[str] = mapped_column(Text, default="")
    time_gap_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    review_status: Mapped[str] = mapped_column(String(32), default="provisional")
    reviewer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, default="")
    __table_args__ = (
        UniqueConstraint(
            "thread_id",
            "source_message_id",
            "target_message_id",
            "link_kind",
            name="uq_continuing_thread_link_edge",
        ),
    )


class CorpusReadEpoch(Base):
    """Monotonic per-corpus read-model epoch counters (NOT in IMMUTABLE_MODELS).

    Atomically incremented inside write transactions so cache freshness and HTTP 304
    revalidation require a single primary-key lookup instead of multi-table epoch scans.
    """

    __tablename__ = "corpus_read_epochs"
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="CASCADE"), primary_key=True
    )
    base_seq: Mapped[int] = mapped_column(BigInteger, default=1, nullable=False)
    discourse_seq: Mapped[int] = mapped_column(BigInteger, default=1, nullable=False)
    claims_seq: Mapped[int] = mapped_column(BigInteger, default=1, nullable=False)
    facets_seq: Mapped[int] = mapped_column(BigInteger, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, nullable=False
    )


class SnapshotMessageFact(Base):
    """Immutable text-derived scalar message facts per (snapshot_id, message_id).

    Eliminates scanning full `MessageRevision.text` blobs on 100k+ analytical projections.
    Does not duplicate `sender_id` so audited unresolved-sender links on `Message.sender_id`
    are always reflected immediately via primary-key join.
    """

    __tablename__ = "snapshot_message_facts"
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    day_utc: Mapped[str] = mapped_column(String(10), nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    length_stratum: Mapped[str] = mapped_column(String(16), nullable=False)
    is_question: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_forwarded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    own_char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    message_type: Mapped[str] = mapped_column(String(40), default="message", nullable=False)
    external_id: Mapped[str] = mapped_column(String(240), nullable=False)
    reply_to_external_id: Mapped[str | None] = mapped_column(String(240), nullable=True)
    __table_args__ = (
        Index(
            "ix_snapshot_message_facts_snap_sent_msg",
            "snapshot_id",
            "sent_at",
            "message_id",
        ),
    )


class SnapshotMessageReactor(Base):
    """One named person and one reaction on one message (NOT in IMMUTABLE_MODELS).

    Telegram names at most the last three people of each kind, so rows never show who reacts most.
    A person leaves this table at once when the owner excludes them (`person_removal`).
    """

    __tablename__ = "snapshot_message_reactors"
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # The same text as `emoji` in `SnapshotMessageObservation.reactions`.
    reaction_key: Mapped[str] = mapped_column(String(240), primary_key=True)
    reactor_external_id: Mapped[str] = mapped_column(String(240), primary_key=True, index=True)
    participant_id: Mapped[str | None] = mapped_column(
        ForeignKey("participants.id", ondelete="SET NULL"), index=True
    )
    reacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    export_index: Mapped[int | None] = mapped_column(Integer)
    # A later export counts fewer people and does not name this one.
    may_be_withdrawn: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    names_listed: Mapped[int] = mapped_column(Integer, nullable=False)
    names_total: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        Index("ix_snapshot_message_reactors_corpus_snap", "corpus_id", "snapshot_id"),
    )


class SnapshotReadCache(Base):
    """Persistent epoch-keyed L2 gzip-compressed JSON read-model cache (NOT in IMMUTABLE_MODELS)."""

    __tablename__ = "snapshot_read_cache"
    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    namespace: Mapped[str] = mapped_column(String(48), index=True)
    etag: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_gzip: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    payload_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, index=True
    )
    __table_args__ = (
        Index("ix_snapshot_read_cache_corpus_created", "corpus_id", "created_at"),
        Index(
            "ix_snapshot_read_cache_corpus_prune",
            "corpus_id",
            text("created_at DESC"),
            text("cache_key DESC"),
        ),
    )


class _PgVectorType(UserDefinedType):
    """Unconstrained pgvector column on PostgreSQL; paired with Text variant on SQLite."""

    cache_ok = True

    def get_col_spec(self, **_kw: Any) -> str:
        return "vector"

    def bind_expression(self, bindvalue: Any) -> Any:
        return cast(bindvalue, self)


class SnapshotTurnEmbedding(Base, Timestamped):
    """Append-only, snapshot/revision/model-pinned contextual turn embedding vector."""

    __tablename__ = "snapshot_turn_embeddings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(160))
    model_revision: Mapped[str] = mapped_column(String(120))
    context_version: Mapped[str] = mapped_column(String(32))
    context_hash: Mapped[str] = mapped_column(String(64))
    dimensions: Mapped[int] = mapped_column(Integer)
    embedding_blob: Mapped[bytes] = mapped_column(LargeBinary)
    embedding_vec: Mapped[str | None] = mapped_column(
        _PgVectorType().with_variant(Text(), "sqlite"), nullable=True
    )
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "message_id",
            "revision_id",
            "model",
            "model_revision",
            "context_version",
            name="uq_snap_turn_emb_identity",
        ),
        Index(
            "ix_snap_turn_emb_scope",
            "corpus_id",
            "snapshot_id",
            "model",
            "model_revision",
            "context_version",
        ),
    )


class EmbeddingIndexJob(Base, Timestamped):
    """Resumable/background indexing job tracking snapshot_turn_embeddings progress."""

    __tablename__ = "embedding_index_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(160))
    model_revision: Mapped[str] = mapped_column(String(120))
    context_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    backend: Mapped[str] = mapped_column(String(32), default="sqlite_float32")
    total_turns: Mapped[int] = mapped_column(Integer, default=0)
    processed_turns: Mapped[int] = mapped_column(Integer, default=0)
    indexed_new: Mapped[int] = mapped_column(Integer, default=0)
    already_present: Mapped[int] = mapped_column(Integer, default=0)
    dimensions: Mapped[int] = mapped_column(Integer, default=0)
    last_message_id: Mapped[str | None] = mapped_column(String(36))
    error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(
            "ix_emb_job_scope",
            "corpus_id",
            "snapshot_id",
            "model",
            "model_revision",
            "status",
        ),
        # At most one live job per snapshot and model, even when two requests race.
        Index(
            "uq_emb_job_active",
            "corpus_id",
            "snapshot_id",
            "model",
            "model_revision",
            "context_version",
            unique=True,
            sqlite_where=text("status IN ('queued', 'running')"),
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )


@event.listens_for(MessageRevision.__table__, "after_create")
def _create_sqlite_message_revisions_fts5(_target: Any, connection: Any, **_kw: Any) -> None:
    """Install synchronized SQLite FTS5 external-content index on Base.metadata.create_all."""
    if connection.dialect.name != "sqlite":
        return
    try:
        connection.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS message_revisions_fts "
                "USING fts5(text, content='message_revisions', content_rowid='rowid', "
                "tokenize='unicode61')"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS message_revisions_fts_ai "
                "AFTER INSERT ON message_revisions BEGIN "
                "INSERT INTO message_revisions_fts(rowid, text) VALUES (new.rowid, new.text); "
                "END"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS message_revisions_fts_ad "
                "AFTER DELETE ON message_revisions BEGIN "
                "INSERT INTO message_revisions_fts(message_revisions_fts, rowid, text) "
                "VALUES ('delete', old.rowid, old.text); "
                "END"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS message_revisions_fts_au "
                "AFTER UPDATE ON message_revisions BEGIN "
                "INSERT INTO message_revisions_fts(message_revisions_fts, rowid, text) "
                "VALUES ('delete', old.rowid, old.text); "
                "INSERT INTO message_revisions_fts(rowid, text) VALUES (new.rowid, new.text); "
                "END"
            )
        )
    except Exception:
        # Gracefully skip on minimal SQLite builds compiled without FTS5.
        return


IMMUTABLE_MODELS = (
    SourceArtifact,
    Message,
    MessageRevision,
    MessageFeature,
    ImmutablePayloadChunk,
    FeatureSetManifest,
    PopulationManifest,
    ObservationWindow,
    SourceCompletenessProfile,
    OpportunitySet,
    RiskSet,
    ExecutionEnvironmentManifest,
    SegmentationRun,
    SegmentationSession,
    SegmentationEpisode,
    SegmentationMembership,
    SimulationScenario,
    SimulationRun,
    RecoveryReport,
    SpecificationFamily,
    SpecificationEvaluation,
    PropositionMention,
    ConceptMention,
    SemanticIdentityCandidate,
    SemanticIdentityReview,
    ConceptCluster,
    ConceptClusterMembership,
    PropositionCluster,
    PropositionClusterMembership,
    SemanticIdentityRelation,
    OutcomeObject,
    OutcomeParticipant,
    OutcomeEvent,
    EpisodeGoal,
    KnowledgeEvent,
    SplitUnitPolicy,
    ReferenceDriftProtocol,
    ReferenceDriftAssignment,
    ReferenceDriftCheck,
    ChronologicalEvaluationManifest,
    ChronologicalEvaluationResult,
    ReferencePromotionManifest,
    ReferencePromotionResult,
    EvidenceSet,
    ComparisonArtifact,
    InterpretationRevision,
    InterpretationChallenge,
    DependencyInvalidation,
    SavedInvestigation,
    SnapshotMessageObservation,
    ContinuingThread,
    ContinuingThreadMembership,
    ContinuingThreadLink,
    SnapshotTurnEmbedding,
)


_MESSAGE_IMMUTABLE_FIELDS = (
    "id",
    "conversation_id",
    "external_id",
    "sent_at",
    "source_local_timestamp",
    "source_timezone_assumption",
    "resolved_timestamp",
    "resolution_confidence",
    "reply_to_external_id",
    "message_type",
    "source_tombstone",
    "created_at",
)


def _is_audited_unresolved_sender_link(session: SASession, item: Message) -> bool:
    """Allow ONLY one-way None -> Participant linking paired with an atomic audit event."""
    state = inspect(item)
    if any(state.attrs[field].history.has_changes() for field in _MESSAGE_IMMUTABLE_FIELDS):
        return False

    sender_hist = state.attrs["sender_id"].history
    if not sender_hist.has_changes():
        return False
    old_sender = sender_hist.deleted[0] if sender_hist.deleted else None
    new_sender = sender_hist.added[0] if sender_hist.added else None
    if old_sender is not None or not isinstance(new_sender, str) or not new_sender:
        return False

    meta_hist = state.attrs["raw_metadata"].history
    if not meta_hist.has_changes():
        return False
    old_meta = meta_hist.deleted[0] if meta_hist.deleted else {}
    new_meta = meta_hist.added[0] if meta_hist.added else {}
    if not isinstance(old_meta, dict) or not isinstance(new_meta, dict):
        return False

    # Preserve every original source metadata field intact.
    for key, val in old_meta.items():
        if key == "sender_identity_basis":
            continue
        if key not in new_meta or new_meta[key] != val:
            return False
    extra_keys = set(new_meta.keys()) - set(old_meta.keys())
    if not extra_keys.issubset({"sender_identity_basis", "human_identity_link"}):
        return False
    if new_meta.get("sender_identity_basis") != "human_reviewed_link":
        return False

    link_meta = new_meta.get("human_identity_link")
    if not isinstance(link_meta, dict):
        return False
    if link_meta.get("linked_to_participant_id") != new_sender:
        return False
    event_id = link_meta.get("invalidation_event_id")
    if not isinstance(event_id, str) or not event_id:
        return False

    return any(
        isinstance(obj, DependencyInvalidation)
        and obj.id == event_id
        and obj.dependency_type == "participant_identity"
        and obj.dependency_key == f"participant:{new_sender}"
        for obj in session.new
    )


@event.listens_for(SASession, "before_flush")
def prevent_source_mutation(session: SASession, _flush_context: object, _instances: object) -> None:
    for item in session.dirty:
        if isinstance(item, AnalysisExecutionAttempt):
            state = inspect(item)
            immutable_attempt_fields = (
                "run_id",
                "attempt_number",
                "environment_manifest_id",
                "started_at",
                "environment_policy",
            )
            if any(state.attrs[field].history.has_changes() for field in immutable_attempt_fields):
                raise ValueError(
                    "AnalysisExecutionAttempt execution identity is immutable; "
                    "create a new attempt instead"
                )
        if isinstance(item, Message) and _is_audited_unresolved_sender_link(session, item):
            continue
        if isinstance(item, IMMUTABLE_MODELS) and session.is_modified(
            item, include_collections=False
        ):
            raise ValueError(
                f"{type(item).__name__} is immutable; create a derived revision instead"
            )
    for item in session.deleted:
        if isinstance(item, AnalysisExecutionAttempt):
            raise ValueError("AnalysisExecutionAttempt history cannot be deleted")
        if isinstance(item, IMMUTABLE_MODELS):
            raise ValueError(f"{type(item).__name__} is immutable and cannot be deleted")
    from .execution_provenance import synchronize_execution_provenance

    synchronize_execution_provenance(session)


# Register automatic monotonic corpus_read_epochs session listeners whenever ORM models load.
from . import read_epochs as _read_epochs  # noqa: E402,F401
from .models_profiles import (  # noqa: E402,F401
    CorpusVisibilityPolicy,
    ExperimentalLabRun,
    ExperimentalLabSettings,
    IdentityMergeCandidate,
    LabArchetype,
    LabArchetypeWeight,
    LabBtScore,
    LabClinicalWindow,
    LabCognitiveIndicator,
    LabCsdWindow,
    LabMessageFact,
    LabRankEstimate,
    LabSensitivityRow,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    PersonConsent,
    PersonCorrection,
    PersonFinding,
    PersonMeasure,
    PersonMessageFact,
    PersonProfileRun,
    PersonProfileSettings,
    PortraitTrial,
    ProfileAliasBinding,
    ProfileAliasDiscovery,
    ProfileAliasPosterior,
    ProfileCommunityAttribute,
    ProfileDisambiguationQueue,
    ProfileFactReconciliationLink,
    ProfileFactReview,
    ProfileFactRun,
    ProfileMentionResolution,
    ProfileNilCluster,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    PsychCapsSignature,
    PsychCopeAct,
    PsychDayObservable,
    PsychDensityParam,
    PsychDiscourseCount,
    PsychDiscourseHit,
    PsychFrameAct,
    PsychIdioDayState,
    PsychIdioEdge,
    PsychIdioLoop,
    PsychIpcPair,
    PsychIpcPerson,
    PsychIpcTurn,
    PsychJohariCell,
    PsychLexiconManifest,
    PsychLlmActCode,
    PsychLoreTag,
    PsychNarrativeEpisode,
    PsychPairMeasure,
    PsychQuestionnaire,
    PsychRun,
    PsychSettings,
    PsychTier2Lens,
    SignedTriadDiagnostic,
    TraitResult,
)
from .models_shared import (  # noqa: E402,F401
    ClaimChallengePacket,
    ClaimChallengeReview,
    ComputeWatermark,
    CultureItsResult,
    CultureLoreMoment,
    CultureNormEvent,
    CulturePhraseLineage,
    LlmJobQueue,
)
from .models_tone import (  # noqa: E402,F401
    ChatDictionaryEntry,
    ReactionGlossEntry,
    SnapshotFrameFact,
    SnapshotIronyPair,
    SnapshotLemmaShift,
    SnapshotReactionCascade,
    SnapshotReactionEvent,
    SnapshotReplyOpportunity,
    SnapshotSignUse,
    SnapshotTalkShape,
    SnapshotToneFact,
    SnapshotVoiceFact,
)
