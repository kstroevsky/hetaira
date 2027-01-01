"""Pydantic v2 contracts for participant-profile HTTP routes.

Default routes refuse ranking query parameters. Request bodies reject unknown
fields. Response models allow extra keys so service payloads stay intact.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from .person_profiles.fact_extract import DOMAINS

FORBIDDEN_RANKING_QUERY = frozenset({"sort", "rank_by", "ranking", "order_by", "rank"})
PROVENANCE_SELF = "self_disclosed"
PROVENANCE_PEER = "peer_attributed"
ALLOWED_PROVENANCE = frozenset({PROVENANCE_SELF, PROVENANCE_PEER})


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FlexibleResponse(BaseModel):
    model_config = ConfigDict(extra="allow")


class ProfileRunCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)
    owner_participant_id: str | None = Field(default=None, min_length=1, max_length=36)


class ProfileSettingsUpdate(StrictRequest):
    profile_off: StrictBool | None = None
    local_portrait_llm: bool | None = None

    @model_validator(mode="after")
    def _at_least_one_flag(self) -> ProfileSettingsUpdate:
        if self.profile_off is None and self.local_portrait_llm is None:
            raise ValueError("profile_settings_flag_required")
        return self


class ProfileCorrectionCreate(StrictRequest):
    kind: str = Field(min_length=1, max_length=40)
    subject_key: str = Field(min_length=1, max_length=120)
    action: str = Field(min_length=1, max_length=16)
    made_by: str = Field(min_length=1, max_length=40)
    note: str | None = Field(default=None, max_length=500)


class ProfileF2Create(StrictRequest):
    generate_trials: bool = True
    with_topics: bool = False


class RecognitionSubmit(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)
    chosen_id: str = Field(min_length=1, max_length=36)


class ProfileFactRunCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)


class FactReviewCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)
    claim_table: Literal["self", "peer"]
    claim_id: str = Field(min_length=1, max_length=36)
    action: Literal["confirm", "reject", "expire", "supersede", "note"]
    note: str | None = Field(default=None, max_length=500)


class VisibilityPolicyUpdate(StrictRequest):
    domains_visible: dict[str, bool] | None = None
    public_safe_view: StrictBool | None = None
    hours_visible: StrictBool | None = None
    local_schema_extract: StrictBool | None = None

    @field_validator("domains_visible")
    @classmethod
    def _nine_domains(cls, value: dict[str, bool] | None) -> dict[str, bool] | None:
        if value is None:
            return value
        missing = [key for key in DOMAINS if key not in value]
        extra = [key for key in value if key not in DOMAINS]
        if missing or extra:
            raise ValueError("domains_visible_requires_nine_keys")
        if any(not isinstance(value[key], bool) for key in DOMAINS):
            raise ValueError("domains_visible_must_be_bool")
        return {key: bool(value[key]) for key in DOMAINS}

    @model_validator(mode="after")
    def _at_least_one_field(self) -> VisibilityPolicyUpdate:
        if (
            self.domains_visible is None
            and self.public_safe_view is None
            and self.hours_visible is None
            and self.local_schema_extract is None
        ):
            raise ValueError("visibility_policy_field_required")
        return self


class CpieRunCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)


class CpieDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "reject"]


class CpieResolveCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)
    kind: Literal["member", "nil", "ambiguous", "reject"]
    target_id: str | None = Field(default=None, min_length=1, max_length=36)
    actor: str = Field(default="owner", min_length=1, max_length=120)
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _member_needs_target(self) -> CpieResolveCreate:
        if self.kind == "member" and not self.target_id:
            raise ValueError("target_required")
        return self


class MultiplexRunCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)


class CultureRunCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)
    declared_events: list[dict[str, Any]] | None = None


class CultureNormEventCreate(StrictRequest):
    snapshot_id: str = Field(min_length=1, max_length=36)
    talk_id: str = Field(min_length=1, max_length=120)
    behaviour_key: str = Field(default="owner_declared", min_length=1, max_length=40)
    t0_day: int | None = Field(default=None, ge=0)
    pattern_hits: int | None = Field(default=None, ge=0)


class ProfileRunRead(FlexibleResponse):
    id: str
    corpus_id: str
    snapshot_id: str
    status: str


class ProfileSettingsRead(FlexibleResponse):
    corpus_id: str
    participant_id: str
    profile_off: bool
    local_portrait_llm: bool


class PersonProfileRead(FlexibleResponse):
    corpus_id: str
    snapshot_id: str
    participant_id: str
    profile_off: bool


class FactsRead(FlexibleResponse):
    participant_id: str
    snapshot_id: str
    track_a: dict[str, Any]
    track_b: dict[str, Any]
    reconciliation: dict[str, Any]


class VisibilityPolicyRead(FlexibleResponse):
    corpus_id: str
    domains_visible: dict[str, bool]
    public_safe_view: bool
    hours_visible: bool
    local_schema_extract: bool


class NarrativePortraitRead(FlexibleResponse):
    participant_id: str
    mode: str
    sentences: list[dict[str, Any]]
    suppressed_barnum_count: int | None = None


class RecognitionAccuracyRead(FlexibleResponse):
    n_correct: int | None = None
    n_total: int | None = None
    accuracy: float | None = None
    point_estimate: float | None = None
    meets_threshold: bool | None = None
    rounds_finished: bool
    wilson_95: dict[str, float | None] | None = None
    clopper_pearson_95: dict[str, float | None] | None = None
