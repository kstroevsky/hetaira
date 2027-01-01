"""Pydantic v2 contracts for psych HTTP routes."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt


class PsychModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PsychReadModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class PsychSettingsRead(PsychReadModel):
    corpus_id: str
    tier2_on: bool
    llm_act_coding_on: bool
    moral_discourse_others_on: bool


class PsychSettingsUpdate(PsychModel):
    tier2_on: StrictBool | None = None
    llm_act_coding_on: StrictBool | None = None
    moral_discourse_others_on: StrictBool | None = None


class PsychRunCreate(PsychModel):
    snapshot_id: str = Field(min_length=1, max_length=36)


class PsychRunRead(PsychReadModel):
    id: str
    corpus_id: str
    snapshot_id: str
    profile_run_id: str | None = None
    rules_version: str | None = None
    lexicon_version: str | None = None
    status: str
    summary: dict[str, Any] | None = None
    config_hash: str | None = None


class PsychDensityRow(PsychReadModel):
    family_id: str
    tier: int | None = None
    mu_raw: float | None = None
    mu_eb: float | None = None
    mu_mean: float | None = None
    sigma: float | None = None
    iqr: float | None = None
    skew: float | None = None
    peak_hi: float | None = None
    peak_lo: float | None = None
    low: float | None = None
    high: float | None = None
    days: int | None = None
    cases: int | None = None
    reliability: float | None = None
    shrink_weight: float | None = None
    state: str | None = None
    evidence: list[Any] = Field(default_factory=list)
    counter: list[Any] = Field(default_factory=list)


class PsychCapsRow(PsychReadModel):
    act_id: str
    situation_kind: str | None = None
    situation_key: str | None = None
    p1: float | None = None
    p0: float | None = None
    e: float | None = None
    T: float | None = None
    p_value: float | None = None
    days_in: int | None = None
    days_out: int | None = None
    half_agree: bool | None = None
    state: str | None = None


class PsychIpcPersonRead(PsychReadModel):
    agency: float | None = None
    communion: float | None = None
    agency_low: float | None = None
    agency_high: float | None = None
    communion_low: float | None = None
    communion_high: float | None = None
    theta: float | None = None
    theta_low: float | None = None
    theta_high: float | None = None
    octant: str | None = None
    wedge_octants: list[str] | None = None
    days: int | None = None
    partners: int | None = None
    state: str | None = None


class PsychDiscourseCount(PsychReadModel):
    scheme: str
    label: str
    messages: int | None = None
    days: int | None = None
    low: float | None = None
    high: float | None = None
    state: str | None = None


class PsychDiscourseHit(PsychReadModel):
    message_id: str
    revision_id: str
    span_start: int
    span_end: int
    scheme: str
    label: str
    source: str | None = None
    day: int | None = None


class PsychPairMeasureRead(PsychReadModel):
    partner_id: str
    measure: str
    value: float | None = None
    low: float | None = None
    high: float | None = None
    days: int | None = None
    state: str | None = None
    caveat: str | None = None


class PsychLexiconManifestRead(PsychReadModel):
    scheme: str
    sha256: str
    item_count: int
    lexicon_version: str | None = None


class PsychTier1Read(PsychReadModel):
    corpus_id: str
    snapshot_id: str
    participant_id: str
    run_id: str | None = None
    profile_off: bool | None = None
    reason: str | None = None
    state: str | None = None
    density: list[PsychDensityRow] = Field(default_factory=list)
    caps: list[PsychCapsRow] = Field(default_factory=list)
    ipc: PsychIpcPersonRead | None = None
    ipc_pairs: list[PsychReadModel] = Field(default_factory=list)
    discourse: list[PsychDiscourseCount] = Field(default_factory=list)
    discourse_hits: list[PsychDiscourseHit] = Field(default_factory=list)
    pairs: list[PsychPairMeasureRead] = Field(default_factory=list)
    lexicon_manifests: list[PsychLexiconManifestRead] = Field(default_factory=list)
    day_observables: int | None = None
    settings: PsychSettingsRead | None = None


class PsychTier2LensRead(PsychReadModel):
    lens: str
    payload: dict[str, Any] = Field(default_factory=dict)
    entropy: float | None = None
    entropy_norm: float | None = None
    state: str | None = None
    badge: str | None = None


class PsychTier2Read(PsychReadModel):
    corpus_id: str
    snapshot_id: str
    participant_id: str
    run_id: str | None = None
    tier2_on: bool
    state: str
    reason: str | None = None
    lenses: list[PsychTier2LensRead] = Field(default_factory=list)
    caveat: str | None = None


class PsychLoreTagRead(PsychReadModel):
    message_id: str
    revision_id: str
    span_start: int
    span_end: int
    system: str
    tag: str
    attribution: str
    said_at: str | None = None
    state: str | None = None


class PsychLoreRead(PsychReadModel):
    corpus_id: str
    snapshot_id: str
    participant_id: str
    run_id: str | None = None
    reason: str | None = None
    items: list[PsychLoreTagRead] = Field(default_factory=list)


class PsychConsentCreate(PsychModel):
    purpose: str = Field(default="questionnaire", min_length=1, max_length=60)
    text_version: str = Field(default="v1", min_length=1, max_length=40)
    given_via: str = Field(default="local_html", min_length=1, max_length=40)


class PsychConsentRead(PsychReadModel):
    id: str
    corpus_id: str
    participant_id: str
    purpose: str
    text_version: str
    given_via: str
    withdrawn_at: str | None = None


class PsychConsentWithdrawRead(PsychReadModel):
    id: str
    withdrawn_at: str | None = None
    suppressed: bool = True


class PsychConsentListItem(PsychReadModel):
    id: str
    instrument: str
    granted_at: str | None = None
    withdrawn_at: str | None = None
    active: bool


class PsychConsentListRead(PsychReadModel):
    corpus_id: str
    participant_id: str
    items: list[PsychConsentListItem] = Field(default_factory=list)
    active_consent_id: str | None = None
    reason: str | None = None


PsychInstrument = Literal["bfi2_ru", "hexaco_ru", "pvq_ru", "pvqrr_ru", "ipip50_ru"]


class PsychQuestionnaireCreate(PsychModel):
    consent_id: str = Field(min_length=1, max_length=36)
    instrument: PsychInstrument
    answers: list[StrictInt] | dict[str, StrictInt]


class PsychBandRead(PsychReadModel):
    score: float
    low: float
    high: float
    sem: float | None = None


class PsychQuestionnaireRead(PsychReadModel):
    id: str
    consent_id: str | None = None
    participant_id: str | None = None
    instrument: str
    scores: dict[str, float]
    bands: dict[str, Any]
    alpha_used: float | None = None


class PsychQuestionnaireListRead(PsychReadModel):
    corpus_id: str
    participant_id: str
    reason: str | None = None
    items: list[PsychQuestionnaireRead] = Field(default_factory=list)


class PsychFrontierRunCreate(PsychModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    n_boot: int = Field(default=80, ge=1, le=1000)
    enforce_floors: bool = True


class PsychFrontierRunRead(PsychReadModel):
    run_id: str
    corpus_id: str
    snapshot_id: str
    rules_version: str
    coding_source: str | None = None
    counts: dict[str, Any] = Field(default_factory=dict)
    people: list[str] = Field(default_factory=list)
    caveat_loops: str | None = None
    caveat_johari: str | None = None


class PsychIdioDayStateRead(PsychReadModel):
    node_id: str
    day: int
    value: float | None = None
    n: int | None = None
    missing: bool = False


class PsychIdioEdgeRead(PsychReadModel):
    network_kind: str
    from_node: str
    to_node: str
    weight: float | None = None
    boot_inclusion: float | None = None
    state: str | None = None


class PsychIdioLoopRead(PsychReadModel):
    loop_hash: str
    node_cycle: list[str] | str | None = None
    strength: float | None = None
    state: str | None = None


class PsychIdiographicRead(PsychReadModel):
    participant_id: str | None = None
    run_id: str | None = None
    reason: str | None = None
    day_states: list[PsychIdioDayStateRead] = Field(default_factory=list)
    edges: list[PsychIdioEdgeRead] = Field(default_factory=list)
    loops: list[PsychIdioLoopRead] = Field(default_factory=list)
    items: list[Any] = Field(default_factory=list)
    floor: str | None = None
    missing_zero_imputed: bool | None = None
    caveat: str | None = None
    causal: bool | None = None
    diagnosis: bool | None = None


class PsychNarrativeItemRead(PsychReadModel):
    message_id: str
    revision_id: str
    span_start: int
    span_end: int
    redemption: bool | None = None
    contamination: bool | None = None
    agency: bool | None = None
    communion: bool | None = None
    exploratory: bool | None = None
    defensive_closure: bool | None = None
    state: str | None = None


class PsychNarrativeRead(PsychReadModel):
    participant_id: str
    reason: str | None = None
    items: list[PsychNarrativeItemRead] = Field(default_factory=list)
    trait_label: None = None


class PsychCopeItemRead(PsychReadModel):
    message_id: str
    revision_id: str
    span_start: int
    span_end: int
    trigger_kind: str | None = None
    family: str | None = None
    window_id: str | None = None
    state: str | None = None
    competing: list[str] = Field(default_factory=list)


class PsychCopingRead(PsychReadModel):
    participant_id: str
    reason: str | None = None
    coding_source: str | None = None
    competing: list[str] = Field(default_factory=list)
    items: list[PsychCopeItemRead] = Field(default_factory=list)


class PsychFrameItemRead(PsychReadModel):
    message_id: str
    revision_id: str
    span_start: int
    span_end: int
    act_id: str | None = None
    family: str | None = None
    state: str | None = None


class PsychFramingRead(PsychReadModel):
    participant_id: str
    reason: str | None = None
    items: list[PsychFrameItemRead] = Field(default_factory=list)


class PsychJohariItemRead(PsychReadModel):
    construct_key: str
    stream_a: str | None = None
    stream_b: str | None = None
    stream_c: str | None = None
    quadrant: str | None = None
    competing: list[Any] | None = None
    evidence: dict[str, Any] | list[Any] | None = None
    state: str | None = None


class PsychJohariRead(PsychReadModel):
    participant_id: str
    reason: str | None = None
    caveat: str | None = None
    instrument: bool | None = None
    items: list[PsychJohariItemRead] = Field(default_factory=list)


class PsychIpcTurnRead(PsychReadModel):
    message_id: str
    revision_id: str | None = None
    next_message_id: str
    next_revision_id: str | None = None
    agency: float | None = None
    communion: float | None = None
    next_agency: float | None = None
    next_communion: float | None = None
    comp: float | None = None
    anti_agency: bool | None = None
    damp: bool | None = None
    state: str | None = None


class PsychIpcTurnsRead(PsychReadModel):
    participant_id: str
    partner_id: str | None = None
    reason: str | None = None
    items: list[PsychIpcTurnRead] = Field(default_factory=list)
    summary: dict[str, Any] | None = None
    matrix: dict[str, Any] | None = None
