"""Pydantic v2 payloads for the default-off experimental laboratory HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


class LabSettingsUpdate(BaseModel):
    """Consent write and eight submodule toggles. Extra keys are rejected."""

    model_config = ConfigDict(extra="forbid")

    lab_enabled: StrictBool | None = None
    consent_box_signals_not_diagnoses: StrictBool | None = None
    consent_box_competing_explanations: StrictBool | None = None
    consent_box_default_off_and_erasable: StrictBool | None = None
    consent_box_isolated_from_portraits: StrictBool | None = None
    consent_boxes: list[StrictBool] | None = Field(default=None, min_length=4, max_length=4)
    consent_text_version: str | None = Field(default=None, max_length=40)
    consented_at: datetime | str | None = None

    @field_validator("consent_text_version")
    @classmethod
    def strip_consent_text_version(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("consent_text_version_blank")
        return stripped
    clinical_signals: StrictBool | None = None
    cognitive_complexity: StrictBool | None = None
    sensitivity_triggers: StrictBool | None = None
    comparative_rankings: StrictBool | None = None
    csd_patterns: StrictBool | None = None
    bradley_terry: StrictBool | None = None
    cutler_breiman: StrictBool | None = None
    signed_balance: StrictBool | None = None

    def resolved_consent_boxes(self) -> list[bool] | None:
        named = (
            self.consent_box_signals_not_diagnoses,
            self.consent_box_competing_explanations,
            self.consent_box_default_off_and_erasable,
            self.consent_box_isolated_from_portraits,
        )
        if any(item is not None for item in named):
            return [bool(item) for item in named]
        if self.consent_boxes is None:
            return None
        return list(self.consent_boxes)


class LabRunRequest(BaseModel):
    """Wave 4 E1–E4 laboratory run. snapshot_id is required by the service."""

    model_config = ConfigDict(extra="forbid")

    snapshot_id: str = Field(min_length=1)


class LabFrontierRunRequest(BaseModel):
    """Wave 6 frontier laboratory run."""

    model_config = ConfigDict(extra="forbid")

    snapshot_id: str = Field(min_length=1)


class LabSettingsRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    lab_enabled: bool
    clinical_signals: bool
    cognitive_complexity: bool
    sensitivity_triggers: bool
    comparative_rankings: bool
    csd_patterns: bool
    bradley_terry: bool
    cutler_breiman: bool
    signed_balance: bool
    consent_text_version: str | None = None
    consented_at: str | None = None


class LabRunRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    status: str
    config_hash: str | None = None
    rules_version: str | None = None
    corpus_id: str | None = None
    snapshot_id: str | None = None
    submodules: list[str] = Field(default_factory=list)
    summary: dict[str, Any] | None = None


class LabEvidenceAnchor(BaseModel):
    model_config = ConfigDict(extra="allow")

    message_id: str
    revision_id: str
    span_start: int
    span_end: int
    text: str | None = None


class LabEvidenceRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    card_id: str
    corpus_id: str
    snapshot_id: str
    submodule: str
    items: list[LabEvidenceAnchor] = Field(default_factory=list)
    split_half_stability: float | None = None
    entropy_norm: float | None = None


class LabClinicalItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    participant_id: str
    signal_key: str
    window_start_day: int | None = None
    window_end_day: int | None = None
    baseline_median: float | None = None
    window_median: float | None = None
    mad: float | None = None
    effect: float | None = None
    boot_low: float | None = None
    boot_high: float | None = None
    days_baseline: int | None = None
    days_window: int | None = None
    state: str
    competing: dict[str, Any] | list[Any] | None = None
    evidence: list[Any] | dict[str, Any] | None = None
    split_half_stability: float | None = None
    entropy_norm: float | None = None


class LabClinicalRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    items: list[LabClinicalItem] = Field(default_factory=list)


class LabCognitiveItem(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, serialize_by_alias=True)

    id: str | None = None
    participant_id: str
    speech_register: str = Field(alias="register", serialization_alias="register")
    indicator_key: str
    value: float | None = None
    boot_low: float | None = None
    boot_high: float | None = None
    days: int | None = None
    turns: int | None = None
    tokens: int | None = None
    coverage: float | None = None
    state: str
    caveats: dict[str, Any] | list[Any] | None = None
    split_half_stability: float | None = None
    entropy_norm: float | None = None


class LabCognitiveRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    items: list[LabCognitiveItem] = Field(default_factory=list)


class LabSensitivityItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    participant_id: str
    condition_kind: str
    condition_key: str
    shift_key: str
    observed_delta: float | None = None
    p_raw: float | None = None
    p_adj: float | None = None
    days_conditioned: int | None = None
    days_unconditioned: int | None = None
    boot_low: float | None = None
    boot_high: float | None = None
    state: str
    competing: dict[str, Any] | list[Any] | None = None
    evidence: list[Any] | dict[str, Any] | None = None


class LabSensitivityRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    items: list[LabSensitivityItem] = Field(default_factory=list)


class LabRankingItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    participant_id: str
    archetype_key: str
    n_days: int | None = None
    raw_rate: float | None = None
    shrunk_theta: float | None = None
    shrink_weight: float | None = None
    sucra: float | None = None
    rank_ci_low: float | None = None
    rank_ci_high: float | None = None
    tier: str | None = None
    p_top3: float | None = None
    rankogram: list[Any] | dict[str, Any] | None = None
    state: str
    evidence: dict[str, Any] | list[Any] | None = None


class LabRankingsRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    archetype_key: str
    items: list[LabRankingItem] = Field(default_factory=list)


class LabCsdItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    participant_id: str
    signal_key: str
    window_start_day: int | None = None
    window_end_day: int | None = None
    var_base: float | None = None
    var_window: float | None = None
    acf_base: float | None = None
    acf_window: float | None = None
    boot_low: float | None = None
    boot_high: float | None = None
    state: str
    competing: dict[str, Any] | list[Any] | None = None
    evidence: dict[str, Any] | list[Any] | None = None


class LabCsdRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    items: list[LabCsdItem] = Field(default_factory=list)


class LabBradleyTerryItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    participant_id: str
    board_key: str
    pi: float | None = None
    pi_note: str | None = None
    rank_low: float | None = None
    rank_high: float | None = None
    n_comparisons: int | None = None
    state: str
    caveat: str | None = None


class LabBradleyTerryRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    board_key: str
    items: list[LabBradleyTerryItem] = Field(default_factory=list)


class LabArchetypeCorner(BaseModel):
    model_config = ConfigDict(extra="allow")

    archetype_index: int
    label_ru: str
    feature_loadings: dict[str, Any] | None = None
    stability: float | None = None
    state: str
    caveat: str | None = None


class LabArchetypePerson(BaseModel):
    model_config = ConfigDict(extra="allow")

    participant_id: str
    weights: list[dict[str, Any]] = Field(default_factory=list)
    weight_sum: float | None = None
    caveat: str | None = None


class LabArchetypesRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    corners: list[LabArchetypeCorner] = Field(default_factory=list)
    people: list[LabArchetypePerson] = Field(default_factory=list)
    caveat: str | None = None


class LabSignedBalanceRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    id: str | None = None
    state: str
    t_ppp: int | None = None
    t_ppm: int | None = None
    t_pmm: int | None = None
    t_mmm: int | None = None
    balance_rate: float | None = None
    low: float | None = None
    high: float | None = None
    null_p: float | None = None
    directed_status_share: float | None = None
    manski_low: float | None = None
    manski_high: float | None = None
    frustration_index: float | None = None
    caveat: str | None = None
