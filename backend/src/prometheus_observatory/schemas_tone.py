"""Pydantic v2 request and response schemas for Chat-Tone and epistemic HTTP routes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator


class ToneModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToneLooseRead(BaseModel):
    model_config = ConfigDict(extra="allow")


class SnapshotQuery(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)


class CodepointSpan(ToneModel):
    message_id: str = Field(min_length=1, max_length=36)
    revision_id: str = Field(min_length=1, max_length=36)
    start_codepoint: int = Field(ge=0)
    end_codepoint: int = Field(ge=1)
    text: str | None = None

    @model_validator(mode="after")
    def _half_open(self) -> CodepointSpan:
        if self.end_codepoint <= self.start_codepoint:
            raise ValueError("span needs a half-open codepoint range")
        return self


class ChallengeSpan(ToneLooseRead):
    message_id: str | None = None
    revision_id: str | None = None
    span_start: int | None = None
    span_end: int | None = None
    start_codepoint: int | None = None
    end_codepoint: int | None = None
    text: str | None = None


class ToneFactsBuildRequest(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    hardware_tier: str | None = Field(default=None, max_length=32)


class ToneCensusSetRequest(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=240)
    target_size: int = Field(ge=1, le=1200)
    seed: str = Field(default="tone-census", min_length=1, max_length=120)
    required_tasks: list[str] = Field(default_factory=lambda: ["tone_key"])


class ToneCensusCarryRequest(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    old_corpus_id: str = Field(min_length=1, max_length=36)
    confirm_cross_corpus: StrictBool = False


class ToneVal02ScheduleRequest(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    source_set_id: str | None = Field(default=None, min_length=1, max_length=36)
    sample_size: int = Field(default=150, ge=1, le=150)
    min_delay_days: int = Field(default=14, ge=0, le=365)
    seed: str = Field(default="val02", min_length=1, max_length=120)


class ToneDictionaryWrite(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    sign_key: str = Field(min_length=1, max_length=120)
    gloss: str = Field(min_length=1, max_length=4000)
    evidence: list[CodepointSpan] = Field(default_factory=list, max_length=10)
    participant_id: str | None = Field(default=None, min_length=1, max_length=36)


class ToneReactionGlossWrite(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    sign_key: str = Field(min_length=1, max_length=120)
    gloss: str = Field(min_length=1, max_length=4000)
    evidence: list[CodepointSpan] = Field(min_length=1, max_length=10)
    participant_id: str | None = Field(default=None, min_length=1, max_length=36)
    ironic_flag: bool = False


class TonePlayCuesRequest(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    message_ids: list[str] = Field(min_length=1, max_length=500)

    @field_validator("message_ids")
    @classmethod
    def _nonempty_ids(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("message_ids must be non-empty")
        return cleaned


class ToneModelLaneRequest(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    own_07_enabled: bool = False
    endpoint: str = Field(default="http://127.0.0.1:11434", min_length=1, max_length=200)
    model_id: str = Field(default="offline-mock", min_length=1, max_length=120)
    seed: str = Field(default="tone-mock", min_length=1, max_length=120)


class EpistemicPacketCreate(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    claim_id: str = Field(min_length=1, max_length=36)
    claim_table: str | None = Field(default=None, min_length=1, max_length=64)


class EpistemicReviewWrite(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    action: Literal[
        "accept",
        "keep",
        "downgrade",
        "narrow",
        "reject",
        "needs_more_evidence",
        "needs_more_reading",
        "defer",
    ]
    contradictions_viewed: bool = False
    competing_considered: bool = False
    rationale: str | None = Field(default=None, max_length=4000)
    actor: str | None = Field(default=None, min_length=1, max_length=120)


class ToneEnvelope(ToneLooseRead):
    corpus_id: str
    snapshot_id: str
    payload: dict[str, Any] = Field(default_factory=dict)


class ToneChangeQuery(ToneModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    cue_name: str = Field(min_length=1, max_length=40)
    before_start: datetime
    before_end: datetime
    after_start: datetime
    after_end: datetime
    stratum: Literal["person", "topic"] = "person"
    event_at: datetime | None = None
    label: str = Field(default="шутка", min_length=1, max_length=80)
    task: str = Field(default="tone_key", min_length=1, max_length=40)

    @model_validator(mode="after")
    def _windows(self) -> ToneChangeQuery:
        if self.before_end <= self.before_start or self.after_end <= self.after_start:
            raise ValueError("period windows must be half-open and non-empty")
        return self


class ToneChangeRequest(ToneChangeQuery):
    """POST alias body for `/tone/change`."""
