"""Shared watermarks, LLM queue, culture, and challenge ORM tables."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def new_id() -> str:
    return str(uuid4())


class ComputeWatermark(Base):
    """Derived table `compute_watermarks`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "compute_watermarks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    lane: Mapped[str] = mapped_column(String(32), nullable=False)
    rules_version: Mapped[str] = mapped_column(String(64), nullable=False)
    last_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    checkpoint: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    hardware_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id", "snapshot_id", "lane", "rules_version", name="uq_compute_watermarks_lane"
        ),
        Index("ix_cw_corpus_snap", "corpus_id", "snapshot_id", "lane"),
    )


class LlmJobQueue(Base):
    """Derived table `llm_job_queue`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "llm_job_queue"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    lane: Mapped[str] = mapped_column(String(32), nullable=False)
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    checkpoint: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "lane",
            "snapshot_id",
            "message_id",
            "revision_id",
            name="uq_llm_job_queue_isolation",
        ),
        Index("ix_ljq_corpus_snap", "corpus_id", "snapshot_id", "lane", "status"),
    )


class CulturePhraseLineage(Base):
    """Derived table `culture_phrase_lineages`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "culture_phrase_lineages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    phrase_key: Mapped[str] = mapped_column(String(160), nullable=False)
    variant_keys: Mapped[Any] = mapped_column(JSON, nullable=False)
    origin_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    origin_revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    origin_span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    origin_span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    origin_participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    state_lifecycle: Mapped[str] = mapped_column(String(24), nullable=False)
    peak_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence: Mapped[Any] = mapped_column(JSON, nullable=False)
    __table_args__ = (
        UniqueConstraint("snapshot_id", "phrase_key", name="uq_cpl_snap_phrase"),
        Index("ix_cpl_corpus_snap", "corpus_id", "snapshot_id", "phrase_key"),
    )


class CultureLoreMoment(Base):
    """Derived table `culture_lore_moments`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "culture_lore_moments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    talk_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lore_score: Mapped[float] = mapped_column(Float, nullable=False)
    backref_count: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any] = mapped_column(JSON, nullable=False)
    __table_args__ = (
        UniqueConstraint("snapshot_id", "message_id", name="uq_clm_snap_msg"),
        Index("ix_clm_corpus_snap", "corpus_id", "snapshot_id", "message_id"),
    )


class CultureNormEvent(Base):
    """Derived table `culture_norm_events`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "culture_norm_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    talk_id: Mapped[str] = mapped_column(String(36), nullable=False)
    t0_day: Mapped[int] = mapped_column(Integer, nullable=False)
    pattern_hits: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_count: Mapped[int] = mapped_column(Integer, nullable=False)
    behaviour_key: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("snapshot_id", "talk_id", "behaviour_key", name="uq_cne"),
        Index("ix_cne_corpus_snap", "corpus_id", "snapshot_id", "talk_id"),
    )


class CultureItsResult(Base):
    """Derived table `culture_its_results`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "culture_its_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    event_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("culture_norm_events.id", ondelete="CASCADE"), nullable=False
    )
    beta_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    beta_slope: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    placebo_p: Mapped[float | None] = mapped_column(Float, nullable=True)
    kitagawa_within: Mapped[float | None] = mapped_column(Float, nullable=True)
    kitagawa_mix: Mapped[float | None] = mapped_column(Float, nullable=True)
    manski_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    manski_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_cohort_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_cir_event"),
        Index("ix_cir_corpus_snap", "corpus_id", "snapshot_id", "event_id"),
    )


class ClaimChallengePacket(Base):
    """Derived table `claim_challenge_packets`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "claim_challenge_packets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    claim_table: Mapped[str] = mapped_column(String(64), nullable=False)
    claim_id: Mapped[str] = mapped_column(String(36), nullable=False)
    participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    support: Mapped[Any] = mapped_column(JSON, nullable=False)
    contradict: Mapped[Any] = mapped_column(JSON, nullable=False)
    competing: Mapped[Any] = mapped_column(JSON, nullable=False)
    barnum_specificity: Mapped[float | None] = mapped_column(Float, nullable=True)
    split_half: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    base_rate: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    forcing_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("claim_table", "claim_id", name="uq_ccp_claim"),
        Index("ix_ccp_corpus_snap", "corpus_id", "snapshot_id", "claim_table", "claim_id"),
    )


class ClaimChallengeReview(Base):
    """Derived table `claim_challenge_reviews`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "claim_challenge_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    packet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("claim_challenge_packets.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (Index("ix_ccr_corpus_snap", "corpus_id", "snapshot_id", "packet_id"),)
