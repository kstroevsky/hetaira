"""Tone-derived ORM tables. Registered on Base through models.py."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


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
    __table_args__ = (
        Index("ix_snapshot_reaction_events_corpus_snap", "corpus_id", "snapshot_id"),
    )
