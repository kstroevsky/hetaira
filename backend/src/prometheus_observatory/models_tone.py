"""Tone-derived ORM tables. Registered on Base through models.py."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def new_id() -> str:
    return str(uuid4())


class SnapshotReactionEvent(Base):
    """One reaction kind on one snapshot message, including unnamed counts.

    Derived and replaceable. Not in IMMUTABLE_MODELS. ``grounding_bits`` stays 0
    until the tone FORM-19 writer lands. ``time_slice`` stays ``all`` until
    half-year slices exist.
    """

    __tablename__ = "snapshot_reaction_events"
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    reaction_key: Mapped[str] = mapped_column(String(240), primary_key=True)
    corpus_id: Mapped[str] = mapped_column(
        ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    names_listed: Mapped[int] = mapped_column(Integer, nullable=False)
    names_total: Mapped[int] = mapped_column(Integer, nullable=False)
    grounding_bits: Mapped[int] = mapped_column(BigInteger, nullable=False)
    time_slice: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_snapshot_reaction_events_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotToneFact(Base):
    """Derived table `snapshot_tone_facts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_tone_facts"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    cue_version: Mapped[str] = mapped_column(String(40), nullable=False)
    codebook_version: Mapped[str] = mapped_column(String(40), nullable=False)
    cues: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cue_class: Mapped[str] = mapped_column(String(12), nullable=False)
    talk_id: Mapped[str] = mapped_column(String(36), nullable=False)
    activity_day: Mapped[int] = mapped_column(Integer, nullable=False)
    answers_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    answers_basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    next_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    next_gap_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_turn_missing: Mapped[bool] = mapped_column(Boolean, nullable=False)
    before_class: Mapped[str] = mapped_column(String(16), nullable=False)
    after_class: Mapped[str] = mapped_column(String(16), nullable=False)
    feeling: Mapped[str | None] = mapped_column(String(32), nullable=True)
    feeling_whose: Mapped[str | None] = mapped_column(String(16), nullable=True)
    feeling_negated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ellipsis: Mapped[bool] = mapped_column(Boolean, nullable=False)
    elong: Mapped[bool] = mapped_column(Boolean, nullable=False)
    dimin: Mapped[bool] = mapped_column(Boolean, nullable=False)
    codeswitch: Mapped[bool] = mapped_column(Boolean, nullable=False)
    deadpan_candidate: Mapped[bool] = mapped_column(Boolean, nullable=False)
    target_present: Mapped[bool] = mapped_column(Boolean, nullable=False)
    __table_args__ = (
        Index("ix_tone_facts_snap_class_msg", "snapshot_id", "cue_class", "message_id"),
        Index("ix_tone_facts_snap_talk", "snapshot_id", "talk_id"),
        Index("ix_tone_facts_corpus_snap", "corpus_id", "snapshot_id"),
    )


class SnapshotSignUse(Base):
    """Derived table `snapshot_sign_uses`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_sign_uses"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    sign_key: Mapped[str] = mapped_column(String(120), primary_key=True, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True, nullable=False)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    sign_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    place: Mapped[str] = mapped_column(String(12), nullable=False)
    run_length: Mapped[int] = mapped_column(Integer, nullable=False)
    start_codepoint: Mapped[int] = mapped_column(Integer, nullable=False)
    end_codepoint: Mapped[int] = mapped_column(Integer, nullable=False)
    sign_version: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (
        Index("ix_sign_uses_corpus_snap", "corpus_id", "snapshot_id"),
        Index("ix_sign_uses_corpus_snap_key", "corpus_id", "snapshot_id", "sign_key"),
    )


class ChatDictionaryEntry(Base):
    """Derived table `chat_dictionary_entries`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "chat_dictionary_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    sign_key: Mapped[str] = mapped_column(String(120), nullable=False)
    gloss: Mapped[str] = mapped_column(Text, nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    evidence: Mapped[Any] = mapped_column(JSON, nullable=False)
    supersedes_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        Index("ix_chat_dictionary_corpus", "corpus_id", "sign_key", "status"),
        Index(
            "uq_chat_dictionary_active_community",
            "corpus_id",
            "sign_key",
            unique=True,
            sqlite_where=text("status = 'active' AND participant_id IS NULL"),
            postgresql_where=text("status = 'active' AND participant_id IS NULL"),
        ),
        Index(
            "uq_chat_dictionary_active_personal",
            "corpus_id",
            "sign_key",
            "participant_id",
            unique=True,
            sqlite_where=text("status = 'active' AND participant_id IS NOT NULL"),
            postgresql_where=text("status = 'active' AND participant_id IS NOT NULL"),
        ),
    )


class ReactionGlossEntry(Base):
    """Derived table `reaction_gloss_entries`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "reaction_gloss_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    sign_key: Mapped[str] = mapped_column(String(120), nullable=False)
    gloss: Mapped[str] = mapped_column(Text, nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    ironic_flag: Mapped[bool] = mapped_column(Boolean, nullable=False)
    evidence: Mapped[Any] = mapped_column(JSON, nullable=False)
    supersedes_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        Index("ix_reaction_gloss_corpus", "corpus_id", "sign_key", "status"),
        Index(
            "uq_reaction_gloss_active_community",
            "corpus_id",
            "sign_key",
            unique=True,
            sqlite_where=text("status = 'active' AND participant_id IS NULL"),
            postgresql_where=text("status = 'active' AND participant_id IS NULL"),
        ),
        Index(
            "uq_reaction_gloss_active_personal",
            "corpus_id",
            "sign_key",
            "participant_id",
            unique=True,
            sqlite_where=text("status = 'active' AND participant_id IS NOT NULL"),
            postgresql_where=text("status = 'active' AND participant_id IS NOT NULL"),
        ),
    )


class SnapshotVoiceFact(Base):
    """Derived table `snapshot_voice_facts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_voice_facts"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    voice_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    voice_basis: Mapped[str] = mapped_column(String(16), nullable=False)
    quote_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_voice_facts_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotIronyPair(Base):
    """Derived table `snapshot_irony_pairs`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_irony_pairs"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    next_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    candidate: Mapped[bool] = mapped_column(Boolean, nullable=False)
    owner_collision: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    repair_outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_irony_pairs_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotFrameFact(Base):
    """Derived table `snapshot_frame_facts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_frame_facts"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    topic_key: Mapped[str] = mapped_column(String(120), primary_key=True, nullable=False)
    frame_code: Mapped[str] = mapped_column(String(16), nullable=False)
    frame_basis: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_frame_facts_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotReplyOpportunity(Base):
    """Derived table `snapshot_reply_opportunities`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_reply_opportunities"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    gap_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    censored: Mapped[bool] = mapped_column(Boolean, nullable=False)
    hour_bin: Mapped[int] = mapped_column(Integer, nullable=False)
    audience: Mapped[int] = mapped_column(Integer, nullable=False)
    hazard_h: Mapped[float | None] = mapped_column(Float, nullable=True)
    chill_candidate: Mapped[bool] = mapped_column(Boolean, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_reply_opp_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotTalkShape(Base):
    """Derived table `snapshot_talk_shapes`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_talk_shapes"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    talk_id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    first_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    archetype: Mapped[str] = mapped_column(String(24), nullable=False)
    n_messages: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_talk_shapes_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotLemmaShift(Base):
    """Derived table `snapshot_lemma_shift`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_lemma_shift"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    lemma: Mapped[str] = mapped_column(String(120), primary_key=True, nullable=False)
    period_a: Mapped[str] = mapped_column(String(16), primary_key=True, nullable=False)
    period_b: Mapped[str] = mapped_column(String(16), primary_key=True, nullable=False)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    n_a: Mapped[int] = mapped_column(Integer, nullable=False)
    n_b: Mapped[int] = mapped_column(Integer, nullable=False)
    apd: Mapped[float | None] = mapped_column(Float, nullable=True)
    prt: Mapped[float | None] = mapped_column(Float, nullable=True)
    shuffle_p: Mapped[float | None] = mapped_column(Float, nullable=True)
    freq_residual: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (Index("ix_lemma_shift_corpus_snap", "corpus_id", "snapshot_id"),)


class SnapshotReactionCascade(Base):
    """Derived table `snapshot_reaction_cascades`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "snapshot_reaction_cascades"
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    named_reactions: Mapped[int] = mapped_column(Integer, nullable=False)
    cascade: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reaction_then_text: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reaction_then_edit: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reaction_then_self_reply: Mapped[bool] = mapped_column(Boolean, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (Index("ix_reaction_cascades_corpus_snap", "corpus_id", "snapshot_id"),)
