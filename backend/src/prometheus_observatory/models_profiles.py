"""Profile, psych, CPIE, multiplex, and lab ORM tables."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def new_id() -> str:
    return str(uuid4())


class PersonMessageFact(Base):
    """Derived table `person_message_facts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_message_facts"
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
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    own_words: Mapped[int] = mapped_column(Integer, nullable=False)
    forwarded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    kinds: Mapped[int] = mapped_column(Integer, nullable=False)
    talk_id: Mapped[str] = mapped_column(String(36), nullable=False)
    __table_args__ = (Index("ix_pmf_corpus_snap", "corpus_id", "snapshot_id"),)


class PersonProfileRun(Base):
    """Derived table `person_profile_runs`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_profile_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (Index("ix_ppr_corpus_snap", "corpus_id", "snapshot_id"),)


class PersonMeasure(Base):
    """Derived table `person_measures`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_measures"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    measure: Mapped[str] = mapped_column(String(40), nullable=False)
    period: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    cases: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reliability: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    word: Mapped[str | None] = mapped_column(String(8), nullable=True)
    group_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    group_q1: Mapped[float | None] = mapped_column(Float, nullable=True)
    group_q3: Mapped[float | None] = mapped_column(Float, nullable=True)
    group_people: Mapped[int | None] = mapped_column(Integer, nullable=True)
    differs: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    counter: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "participant_id",
            "measure",
            "period",
            name="uq_person_measures_run_person_measure_period",
        ),
        Index("ix_pm_corpus_snap_person", "corpus_id", "snapshot_id", "participant_id"),
    )


class PersonFinding(Base):
    """Derived table `person_findings`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_findings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    about_participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    subject_key: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    counter: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        Index(
            "ix_person_findings_corpus_snap_run_person",
            "corpus_id",
            "snapshot_id",
            "run_id",
            "participant_id",
        ),
    )


class PersonProfileSettings(Base):
    """Derived table `person_profile_settings`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_profile_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    profile_off: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    local_portrait_llm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id", "participant_id", name="uq_person_profile_settings_corpus_person"
        ),
    )


class PersonCorrection(Base):
    """Derived table `person_corrections`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_corrections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    subject_key: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    made_by: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PortraitTrial(Base):
    """Derived table `portrait_trials`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "portrait_trials"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    with_topics: Mapped[bool] = mapped_column(Boolean, nullable=False)
    candidates: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    chosen_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class ProfileFactRun(Base):
    """Derived table `profile_fact_runs`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_fact_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProfileSelfFactClaim(Base):
    """Derived table `profile_self_fact_claims`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_self_fact_claims"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    speaker_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    domain: Mapped[str] = mapped_column(String(24), nullable=False)
    slot: Mapped[str] = mapped_column(String(40), nullable=False)
    thing_norm: Mapped[str] = mapped_column(String(240), nullable=False)
    modality: Mapped[str] = mapped_column(String(32), nullable=False)
    polarity: Mapped[str] = mapped_column(String(16), nullable=False)
    speech_act: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supersedes_claim_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    rule: Mapped[str] = mapped_column(String(40), nullable=False)
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "message_id",
            "revision_id",
            "span_start",
            "span_end",
            "domain",
            "slot",
            name="uq_self_claim_span",
        ),
        CheckConstraint("speaker_id = target_id", name="ck_self_speaker_eq_target"),
        Index("ix_self_corpus_snap_target", "corpus_id", "snapshot_id", "target_id"),
        Index("ix_self_corpus_run_state", "corpus_id", "run_id", "state"),
    )


class ProfilePeerFactClaim(Base):
    """Derived table `profile_peer_fact_claims`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_peer_fact_claims"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    speaker_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    address_span_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    address_span_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resolution_method: Mapped[str] = mapped_column(String(24), nullable=False)
    resolution_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    audience: Mapped[str | None] = mapped_column(String(24), nullable=True)
    domain: Mapped[str] = mapped_column(String(24), nullable=False)
    slot: Mapped[str] = mapped_column(String(40), nullable=False)
    thing_norm: Mapped[str] = mapped_column(String(240), nullable=False)
    modality: Mapped[str] = mapped_column(String(32), nullable=False)
    polarity: Mapped[str] = mapped_column(String(16), nullable=False)
    speech_act: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supersedes_claim_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    rule: Mapped[str] = mapped_column(String(40), nullable=False)
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "message_id",
            "revision_id",
            "span_start",
            "span_end",
            "domain",
            "slot",
            "target_id",
            name="uq_peer_claim_span",
        ),
        CheckConstraint("speaker_id <> target_id", name="ck_peer_speaker_ne_target"),
        Index("ix_peer_corpus_snap_target", "corpus_id", "snapshot_id", "target_id"),
        Index("ix_peer_corpus_run_state", "corpus_id", "run_id", "state"),
    )


class ProfileFactReconciliationLink(Base):
    """Derived table `profile_fact_reconciliation_links`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_fact_reconciliation_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    domain: Mapped[str] = mapped_column(String(24), nullable=False)
    slot: Mapped[str] = mapped_column(String(40), nullable=False)
    thing_norm: Mapped[str] = mapped_column(String(240), nullable=False)
    state: Mapped[str] = mapped_column(String(40), nullable=False)
    self_claim_ids: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    peer_claim_ids: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    independent_peer_sources: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "target_id",
            "domain",
            "slot",
            "thing_norm",
            "state",
            name="uq_recon_target_slot_state",
        ),
    )


class ProfileAliasBinding(Base):
    """Derived table `profile_alias_bindings`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_alias_bindings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    surface_nfc: Mapped[str] = mapped_column(String(240), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence_message_ids: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        Index("ix_alias_corpus_snap_surface", "corpus_id", "snapshot_id", "surface_nfc"),
    )


class CorpusVisibilityPolicy(Base):
    """Derived table `corpus_visibility_policy`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "corpus_visibility_policy"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    domains_visible: Mapped[Any] = mapped_column(JSON, nullable=False)
    public_safe_view: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    hours_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    local_schema_extract: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (UniqueConstraint("corpus_id", name="uq_corpus_visibility_policy_corpus"),)


class ProfileCommunityAttribute(Base):
    """Derived table `profile_community_attributes`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_community_attributes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    measure: Mapped[str] = mapped_column(String(40), nullable=False)
    period: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    cases: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    counter: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    about_participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "participant_id",
            "measure",
            "period",
            "about_participant_id",
            name="uq_attr_run_person_measure_period_about",
        ),
        Index("ix_attr_corpus_snap_person", "corpus_id", "snapshot_id", "participant_id"),
    )


class ProfileFactReview(Base):
    """Derived table `profile_fact_reviews`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_fact_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    claim_table: Mapped[str] = mapped_column(String(8), nullable=False)
    claim_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PersonConsent(Base):
    """Derived table `person_consents`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "person_consents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(60), nullable=False)
    text_version: Mapped[str] = mapped_column(String(40), nullable=False)
    given_via: Mapped[str] = mapped_column(String(40), nullable=False)
    given_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TraitResult(Base):
    """Derived table `trait_results`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "trait_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    consent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_consents.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    instrument: Mapped[str] = mapped_column(String(40), nullable=False)
    answers: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    scores: Mapped[Any | None] = mapped_column(JSON, nullable=True)


class PsychRun(Base):
    """Derived table `psych_runs`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    profile_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    lexicon_version: Mapped[str] = mapped_column(String(40), nullable=False)
    llm_model_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (Index("ix_psych_runs_corpus_snap", "corpus_id", "snapshot_id"),)


class PsychDayObservable(Base):
    """Derived table `psych_day_observables`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_day_observables"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    family_id: Mapped[str] = mapped_column(String(40), nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    k: Mapped[int] = mapped_column(Integer, nullable=False)
    n: Mapped[int] = mapped_column(Integer, nullable=False)
    n_unresolved: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "family_id", "day", name="uq_psych_day_obs"),
        Index("ix_psych_day_obs_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychDensityParam(Base):
    """Derived table `psych_density_params`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_density_params"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    family_id: Mapped[str] = mapped_column(String(40), nullable=False)
    tier: Mapped[int] = mapped_column(Integer, nullable=False)
    mu_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    mu_eb: Mapped[float | None] = mapped_column(Float, nullable=True)
    mu_mean: Mapped[float | None] = mapped_column(Float, nullable=True)
    sigma: Mapped[float | None] = mapped_column(Float, nullable=True)
    iqr: Mapped[float | None] = mapped_column(Float, nullable=True)
    skew: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_hi: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_lo: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cases: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reliability: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrink_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    counter: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "family_id", name="uq_psych_density"),
    )


class PsychCapsSignature(Base):
    """Derived table `psych_caps_signatures`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_caps_signatures"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    act_id: Mapped[str] = mapped_column(String(40), nullable=False)
    situation_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    situation_key: Mapped[str] = mapped_column(String(120), nullable=False)
    p1: Mapped[float | None] = mapped_column(Float, nullable=True)
    p0: Mapped[float | None] = mapped_column(Float, nullable=True)
    e: Mapped[float | None] = mapped_column(Float, nullable=True)
    T: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    days_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    half_agree: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    counter: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "participant_id",
            "act_id",
            "situation_kind",
            "situation_key",
            name="uq_psych_caps",
        ),
    )


class PsychIpcPerson(Base):
    """Derived table `psych_ipc_person`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_ipc_person"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    agency: Mapped[float | None] = mapped_column(Float, nullable=True)
    communion: Mapped[float | None] = mapped_column(Float, nullable=True)
    agency_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    agency_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    communion_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    communion_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    theta: Mapped[float | None] = mapped_column(Float, nullable=True)
    theta_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    theta_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    octant: Mapped[str | None] = mapped_column(String(16), nullable=True)
    wedge_octants: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    partners: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (UniqueConstraint("run_id", "participant_id", name="uq_psych_ipc_person"),)


class PsychIpcPair(Base):
    """Derived table `psych_ipc_pair`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_ipc_pair"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    partner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    agency: Mapped[float | None] = mapped_column(Float, nullable=True)
    communion: Mapped[float | None] = mapped_column(Float, nullable=True)
    complementarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "partner_id", name="uq_psych_ipc_pair"),
    )


class PsychDiscourseHit(Base):
    """Derived table `psych_discourse_hits`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_discourse_hits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    scheme: Mapped[str] = mapped_column(String(24), nullable=False)
    label: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "message_id",
            "revision_id",
            "span_start",
            "span_end",
            "scheme",
            "label",
            name="uq_psych_discourse_hit",
        ),
    )


class PsychDiscourseCount(Base):
    """Derived table `psych_discourse_counts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_discourse_counts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    scheme: Mapped[str] = mapped_column(String(24), nullable=False)
    label: Mapped[str] = mapped_column(String(40), nullable=False)
    messages: Mapped[int] = mapped_column(Integer, nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "participant_id", "scheme", "label", name="uq_psych_discourse_count"
        ),
    )


class PsychPairMeasure(Base):
    """Derived table `psych_pair_measures`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_pair_measures"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    partner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    measure: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "participant_id", "partner_id", "measure", name="uq_psych_pair_measure"
        ),
    )


class PsychSettings(Base):
    """Derived table `psych_settings`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    tier2_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    llm_act_coding_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    moral_discourse_others_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (UniqueConstraint("corpus_id", name="uq_psych_settings_corpus"),)


class PsychLexiconManifest(Base):
    """Derived table `psych_lexicon_manifests`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_lexicon_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lexicon_version: Mapped[str] = mapped_column(String(40), nullable=False)
    scheme: Mapped[str] = mapped_column(String(24), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("corpus_id", "lexicon_version", "scheme", name="uq_psych_lexicon"),
    )


class PsychLlmActCode(Base):
    """Derived table `psych_llm_act_codes`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_llm_act_codes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    act_id: Mapped[str] = mapped_column(String(40), nullable=False)
    pass_index: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(40), nullable=True)
    abstain: Mapped[bool] = mapped_column(Boolean, nullable=False)
    model_id: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "message_id",
            "span_start",
            "span_end",
            "act_id",
            "pass_index",
            name="uq_psych_llm_act",
        ),
    )


class PsychTier2Lens(Base):
    """Derived table `psych_tier2_lenses`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_tier2_lenses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    lens: Mapped[str] = mapped_column(String(24), nullable=False)
    payload: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    entropy: Mapped[float | None] = mapped_column(Float, nullable=True)
    entropy_norm: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    badge: Mapped[str | None] = mapped_column(String(24), nullable=True)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "lens", name="uq_psych_tier2_lens"),
    )


class PsychLoreTag(Base):
    """Derived table `psych_lore_tags`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_lore_tags"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    system: Mapped[str] = mapped_column(String(24), nullable=False)
    tag: Mapped[str] = mapped_column(String(40), nullable=False)
    attribution: Mapped[str] = mapped_column(String(24), nullable=False)
    said_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "message_id",
            "span_start",
            "span_end",
            "system",
            "tag",
            name="uq_psych_lore_tag",
        ),
    )


class PsychQuestionnaire(Base):
    """Derived table `psych_questionnaires`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_questionnaires"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_consents.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    instrument: Mapped[str] = mapped_column(String(40), nullable=False)
    answers: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    scores: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    alpha_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    bands: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (UniqueConstraint("consent_id", "instrument", name="uq_psych_questionnaire"),)


class ExperimentalLabSettings(Base):
    """Derived table `experimental_lab_settings`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "experimental_lab_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    lab_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    clinical_signals: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cognitive_complexity: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sensitivity_triggers: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    comparative_rankings: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    csd_patterns: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bradley_terry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cutler_breiman: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signed_balance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_text_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (UniqueConstraint("corpus_id", name="uq_experimental_lab_settings_corpus"),)


class ExperimentalLabRun(Base):
    """Derived table `experimental_lab_runs`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "experimental_lab_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    submodules: Mapped[Any] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[Any | None] = mapped_column(JSON, nullable=True)


class LabMessageFact(Base):
    """Derived table `lab_message_facts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_message_facts"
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
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    activity_day: Mapped[int] = mapped_column(Integer, nullable=False)
    own_words: Mapped[int] = mapped_column(Integer, nullable=False)
    absolutist_hits: Mapped[int] = mapped_column(Integer, nullable=False)
    i_talk_hits: Mapped[int] = mapped_column(Integer, nullable=False)
    emotion_lemma_count: Mapped[int] = mapped_column(Integer, nullable=False)
    hour_local: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (Index("ix_lmf_corpus_snap", "corpus_id", "snapshot_id"),)


class LabClinicalWindow(Base):
    """Derived table `lab_clinical_windows`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_clinical_windows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    signal_key: Mapped[str] = mapped_column(String(40), nullable=False)
    window_start_day: Mapped[int] = mapped_column(Integer, nullable=False)
    window_end_day: Mapped[int] = mapped_column(Integer, nullable=False)
    baseline_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    window_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    mad: Mapped[float | None] = mapped_column(Float, nullable=True)
    effect: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    days_baseline: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    competing: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "participant_id",
            "signal_key",
            "window_start_day",
            name="uq_lab_clinical_window",
        ),
        Index("ix_lcw_corpus_snap_person", "corpus_id", "snapshot_id", "participant_id"),
    )


class LabCognitiveIndicator(Base):
    """Derived table `lab_cognitive_indicators`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_cognitive_indicators"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    register: Mapped[str] = mapped_column(String(16), nullable=False)
    indicator_key: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    turns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    coverage: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "participant_id", "register", "indicator_key", name="uq_lab_cognitive"
        ),
    )


class LabSensitivityRow(Base):
    """Derived table `lab_sensitivity_rows`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_sensitivity_rows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    condition_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    condition_key: Mapped[str] = mapped_column(String(120), nullable=False)
    shift_key: Mapped[str] = mapped_column(String(40), nullable=False)
    observed_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_adj: Mapped[float | None] = mapped_column(Float, nullable=True)
    days_conditioned: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days_unconditioned: Mapped[int | None] = mapped_column(Integer, nullable=True)
    boot_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    competing: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "participant_id",
            "condition_kind",
            "condition_key",
            "shift_key",
            name="uq_lab_sensitivity",
        ),
    )


class LabRankEstimate(Base):
    """Derived table `lab_rank_estimates`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_rank_estimates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    archetype_key: Mapped[str] = mapped_column(String(40), nullable=False)
    n_days: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrunk_theta: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrink_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    sucra: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_ci_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_ci_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    p_top3: Mapped[float | None] = mapped_column(Float, nullable=True)
    rankogram: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "archetype_key", name="uq_lab_rank"),
    )


class ProfileMentionResolution(Base):
    """Derived table `profile_mention_resolutions`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_mention_resolutions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    surface_nfc: Mapped[str] = mapped_column(String(240), nullable=False)
    mention_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    speaker_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    target_participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    nil_cluster_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    posterior_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    entropy: Mapped[float] = mapped_column(Float, nullable=False)
    method: Mapped[str] = mapped_column(String(32), nullable=False)
    is_reply_to_target: Mapped[bool] = mapped_column(Boolean, nullable=False)
    hard_filter_trace: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "message_id", "revision_id", "span_start", "span_end", name="uq_pmr_span"
        ),
        Index("ix_pmr_snap_surface", "corpus_id", "snapshot_id", "surface_nfc"),
        Index("ix_pmr_target", "corpus_id", "snapshot_id", "target_participant_id"),
        Index("ix_pmr_l4", "corpus_id", "snapshot_id", "decision", "is_reply_to_target"),
    )


class ProfileAliasPosterior(Base):
    """Derived table `profile_alias_posteriors`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_alias_posteriors"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    surface_nfc: Mapped[str] = mapped_column(String(240), nullable=False)
    speaker_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False)
    candidate_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    n_hard: Mapped[int] = mapped_column(Integer, nullable=False)
    n_human: Mapped[int] = mapped_column(Integer, nullable=False)
    probability: Mapped[float] = mapped_column(Float, nullable=False)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        Index(
            "uq_pap_speaker",
            "corpus_id",
            "snapshot_id",
            "surface_nfc",
            "speaker_id",
            "candidate_id",
            unique=True,
            sqlite_where=text("speaker_id IS NOT NULL"),
            postgresql_where=text("speaker_id IS NOT NULL"),
        ),
        Index(
            "uq_pap_community",
            "corpus_id",
            "snapshot_id",
            "surface_nfc",
            "candidate_id",
            unique=True,
            sqlite_where=text("speaker_id IS NULL"),
            postgresql_where=text("speaker_id IS NULL"),
        ),
        Index("ix_pap_corpus_snap", "corpus_id", "snapshot_id", "surface_nfc"),
    )


class ProfileAliasDiscovery(Base):
    """Derived table `profile_alias_discoveries`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_alias_discoveries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    surface_nfc: Mapped[str] = mapped_column(String(240), nullable=False)
    proposed_participant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    miner: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_message_ids: Mapped[Any] = mapped_column(JSON, nullable=False)
    speaker_ids: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    day_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        Index("ix_pad_corpus_snap", "corpus_id", "snapshot_id", "status"),
        Index("ix_pad_snap_surface", "corpus_id", "snapshot_id", "surface_nfc"),
    )


class ProfileNilCluster(Base):
    """Derived table `profile_nil_clusters`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_nil_clusters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    nil_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    label_nfc: Mapped[str] = mapped_column(String(240), nullable=False)
    speaker_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    evidence_message_ids: Mapped[Any] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        Index("ix_pnc_corpus_snap", "corpus_id", "snapshot_id", "speaker_id"),
        Index("ix_pnc_snap_label", "corpus_id", "snapshot_id", "label_nfc"),
    )


class IdentityMergeCandidate(Base):
    """Derived table `identity_merge_candidates`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "identity_merge_candidates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_a_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    participant_b_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    score: Mapped[float] = mapped_column(Float, nullable=False)
    channels_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "snapshot_id",
            "participant_a_id",
            "participant_b_id",
            "status",
            name="uq_imc_pair_status",
        ),
        Index("ix_imc_corpus_snap", "corpus_id", "snapshot_id", "status"),
    )


class ProfileDisambiguationQueue(Base):
    """Derived table `profile_disambiguation_queue`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "profile_disambiguation_queue"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    surface_nfc: Mapped[str] = mapped_column(String(240), nullable=False)
    speaker_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    mention_count: Mapped[int] = mapped_column(Integer, nullable=False)
    entropy: Mapped[float] = mapped_column(Float, nullable=False)
    leverage: Mapped[float] = mapped_column(Float, nullable=False)
    sample_resolution_ids: Mapped[Any] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    decided_target_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=True
    )
    decided_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        Index("ix_pdq_corpus_snap", "corpus_id", "snapshot_id", "status"),
        Index("ix_pdq_open_leverage", "corpus_id", "snapshot_id", "status", "leverage"),
    )


class PsychIdioDayState(Base):
    """Derived table `psych_idio_day_states`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_idio_day_states"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    node_id: Mapped[str] = mapped_column(String(40), nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    n: Mapped[int] = mapped_column(Integer, nullable=False)
    missing: Mapped[bool] = mapped_column(Boolean, nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "node_id", "day", name="uq_pids"),
        Index("ix_pids_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychIdioEdge(Base):
    """Derived table `psych_idio_edges`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_idio_edges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    network_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    from_node: Mapped[str] = mapped_column(String(40), nullable=False)
    to_node: Mapped[str] = mapped_column(String(40), nullable=False)
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_inclusion: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "participant_id", "network_kind", "from_node", "to_node", name="uq_pie"
        ),
        Index("ix_pie_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychIdioLoop(Base):
    """Derived table `psych_idio_loops`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_idio_loops"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    loop_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    node_cycle: Mapped[Any] = mapped_column(JSON, nullable=False)
    strength: Mapped[float] = mapped_column(Float, nullable=False)
    evidence_days: Mapped[Any] = mapped_column(JSON, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "loop_hash", name="uq_pil"),
        Index("ix_pil_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychNarrativeEpisode(Base):
    """Derived table `psych_narrative_episodes`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_narrative_episodes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    redemption: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    contamination: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    agency: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    communion: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    exploratory: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    defensive_closure: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "message_id", "revision_id", "span_start", "span_end", name="uq_pne"
        ),
        Index("ix_pne_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychCopeAct(Base):
    """Derived table `psych_cope_acts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_cope_acts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    family: Mapped[str] = mapped_column(String(24), nullable=False)
    window_id: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "message_id", "span_start", "span_end", "family", name="uq_pca"),
        Index("ix_pca_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychFrameAct(Base):
    """Derived table `psych_frame_acts`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_frame_acts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("message_revisions.id", ondelete="CASCADE"), nullable=False
    )
    span_start: Mapped[int] = mapped_column(Integer, nullable=False)
    span_end: Mapped[int] = mapped_column(Integer, nullable=False)
    act_id: Mapped[str] = mapped_column(String(32), nullable=False)
    family: Mapped[str] = mapped_column(String(24), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "message_id", "span_start", "span_end", "act_id", name="uq_pfa"),
        Index("ix_pfa_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychJohariCell(Base):
    """Derived table `psych_johari_cells`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_johari_cells"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    construct_key: Mapped[str] = mapped_column(String(40), nullable=False)
    stream_a: Mapped[str] = mapped_column(String(16), nullable=False)
    stream_b: Mapped[str] = mapped_column(String(16), nullable=False)
    stream_c: Mapped[str] = mapped_column(String(16), nullable=False)
    quadrant: Mapped[str] = mapped_column(String(32), nullable=False)
    competing: Mapped[Any] = mapped_column(JSON, nullable=False)
    evidence: Mapped[Any] = mapped_column(JSON, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "construct_key", name="uq_pjc"),
        Index("ix_pjc_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class PsychIpcTurn(Base):
    """Derived table `psych_ipc_turns`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "psych_ipc_turns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    partner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    next_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    agency: Mapped[float] = mapped_column(Float, nullable=False)
    communion: Mapped[float] = mapped_column(Float, nullable=False)
    next_agency: Mapped[float] = mapped_column(Float, nullable=False)
    next_communion: Mapped[float] = mapped_column(Float, nullable=False)
    comp: Mapped[float] = mapped_column(Float, nullable=False)
    anti_agency: Mapped[bool] = mapped_column(Boolean, nullable=False)
    damp: Mapped[bool] = mapped_column(Boolean, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "participant_id", "partner_id", "message_id", "next_message_id", name="uq_pit"
        ),
        Index("ix_pit_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class MultiplexPairEdge(Base):
    """Derived table `multiplex_pair_edges`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "multiplex_pair_edges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    src_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    dst_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    layer: Mapped[str] = mapped_column(String(16), nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)
    n_events: Mapped[int] = mapped_column(Integer, nullable=False)
    n_days: Mapped[int] = mapped_column(Integer, nullable=False)
    unresolved_mass: Mapped[float] = mapped_column(Float, nullable=False)
    sign: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sign_basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "src_id", "dst_id", "layer", name="uq_mpe"),
        Index("ix_mpe_corpus_snap", "corpus_id", "snapshot_id", "src_id", "dst_id"),
        Index("ix_mpe_layer", "corpus_id", "snapshot_id", "layer"),
    )


class MultiplexRoleSignature(Base):
    """Derived table `multiplex_role_signatures`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "multiplex_role_signatures"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    signature_key: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    counter: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "signature_key", name="uq_mrs"),
        Index("ix_mrs_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class SignedTriadDiagnostic(Base):
    """Derived table `signed_triad_diagnostics`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "signed_triad_diagnostics"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    t_ppp: Mapped[int] = mapped_column(Integer, nullable=False)
    t_ppm: Mapped[int] = mapped_column(Integer, nullable=False)
    t_pmm: Mapped[int] = mapped_column(Integer, nullable=False)
    t_mmm: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    null_p: Mapped[float | None] = mapped_column(Float, nullable=True)
    directed_status_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    manski_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    manski_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_std_run"),
        Index("ix_std_corpus_snap", "corpus_id", "snapshot_id", "run_id"),
    )


class LabCsdWindow(Base):
    """Derived table `lab_csd_windows`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_csd_windows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    signal_key: Mapped[str] = mapped_column(String(40), nullable=False)
    window_start_day: Mapped[int] = mapped_column(Integer, nullable=False)
    window_end_day: Mapped[int] = mapped_column(Integer, nullable=False)
    var_base: Mapped[float | None] = mapped_column(Float, nullable=True)
    var_window: Mapped[float | None] = mapped_column(Float, nullable=True)
    acf_base: Mapped[float | None] = mapped_column(Float, nullable=True)
    acf_window: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    boot_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    competing: Mapped[Any] = mapped_column(JSON, nullable=False)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        UniqueConstraint(
            "run_id", "participant_id", "signal_key", "window_start_day", name="uq_lcsw"
        ),
        Index("ix_lcsw_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class LabBtScore(Base):
    """Derived table `lab_bt_scores`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_bt_scores"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    board_key: Mapped[str] = mapped_column(String(32), nullable=False)
    pi: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_comparisons: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "board_key", name="uq_lbts"),
        Index("ix_lbts_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )


class LabArchetype(Base):
    """Derived table `lab_archetypes`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_archetypes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    archetype_index: Mapped[int] = mapped_column(Integer, nullable=False)
    label_ru: Mapped[str] = mapped_column(String(120), nullable=False)
    feature_loadings: Mapped[Any] = mapped_column(JSON, nullable=False)
    stability: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "archetype_index", name="uq_la"),
        Index("ix_la_corpus_snap", "corpus_id", "snapshot_id", "run_id"),
    )


class LabArchetypeWeight(Base):
    """Derived table `lab_archetype_weights`. Not in IMMUTABLE_MODELS."""

    __tablename__ = "lab_archetype_weights"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, nullable=False, default=new_id)
    corpus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpora.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("corpus_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    archetype_index: Mapped[int] = mapped_column(Integer, nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "participant_id", "archetype_index", name="uq_law"),
        Index("ix_law_corpus_snap", "corpus_id", "snapshot_id", "participant_id"),
    )
