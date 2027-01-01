export type Corpus = {
  id: string
  name: string
  language: string
  source_type: string
  privacy_policy: string
  is_validated_language: boolean
  created_at: string
  message_count?: number
  min_sent_at?: string | null
  max_sent_at?: string | null
  is_date_slice?: boolean
}

export type CorpusSnapshotSummary = {
  id: string
  corpus_id: string
  parent_snapshot_id: string | null
  manifest_hash: string
  message_count: number
  label: string
  is_latest: boolean
  created_at: string
}

export type MessageAttachmentSummary = {
  media_type?: string | null
  label: string
  included: boolean
  caption?: string | null
}

export type MessageItem = {
  id: string
  external_id: string
  sender_id: string | null
  sender_name: string
  sender_initials: string
  sent_at: string
  text: string
  reply_count: number
  selected: boolean
  attachments?: MessageAttachmentSummary[]
}

export type Annotation = {
  id: string
  kind: string
  value: Record<string, unknown>
  evidence: Array<{
    object_type: string
    object_id: string
    revision_id?: string
    start_codepoint?: number
    end_codepoint?: number
    exact_text_hash?: string
  }>
  status: string
  raw_confidence: number | null
  calibrated_confidence: number | null
}

export type MicroscopeSection = {
  key: string
  title: string
  annotations: Annotation[]
}

export type EvidenceStage = {
  level: string
  title: string
  items: Array<Record<string, unknown>>
}

export type Microscope = {
  message: MessageItem
  snapshot_id?: string | null
  revision_id: string
  text_hash: string
  sections: MicroscopeSection[]
  evidence_chain: EvidenceStage[]
  supporting_cases: Array<Record<string, unknown>>
  counterexamples: Array<Record<string, unknown>>
}

export type Run = {
  id: string
  snapshot_id?: string | null
  run_type: string
  status: string
  progress: number
  configuration: Record<string, unknown>
  started_at: string | null
  completed_at: string | null
  error: string | null
}

export type ValidityCheck = {
  name: string
  state: 'passed' | 'failed' | 'unavailable' | 'unassessed' | 'not_applicable'
  reason: string | null
  evidence_refs: Array<Record<string, unknown>>
  run_refs: string[]
}

export type ValidityReport = {
  schema: 'hetaira.validity-report.v1'
  execution_status: string
  source_review_status: string
  scientific_validity: 'unassessed' | 'provisional' | 'validated'
  input_provenance_checks: ValidityCheck[]
  statistical_eligibility: ValidityCheck
  temporal_eligibility: ValidityCheck
  generalization_domains: string[]
  effective_sample_size: number | null
  effective_cluster_count: number | null
  missing_controls: string[]
  uncertainty: ValidityCheck
  multiplicity: ValidityCheck
  stability: ValidityCheck
  sensitivity: ValidityCheck
  promotion_disposition: string
  evidence_refs: Array<Record<string, unknown>>
  run_refs: string[]
  unavailable_reasons: string[]
}

export type FitEligibilityCheck = {
  name: string
  status: 'passed' | 'failed' | 'unavailable'
  observed: unknown
  requirement: unknown
  reason: string | null
}

export type FitEligibility = {
  schema: 'hetaira.fit-eligibility.v1' | 'hetaira.fit-eligibility.v2'
  computational_guard: {
    policy: string
    policy_version: string
    status: 'passed' | 'failed'
    requirements: Record<string, unknown>
    observed: Record<string, unknown>
    reason: string | null
    scientific_adequacy: 'not_established'
  }
  parameter_count: { count: number; basis: string }
  effective_information: Record<string, unknown>
  variation: FitEligibilityCheck[]
  identifiability: FitEligibilityCheck[]
  optimization: {
    method: string
    attempted: boolean
    converged: boolean | null
    status: string
    message: string | null
    iterations: number | null
  }
  recovery_eligibility: {
    status: 'unavailable' | 'failed' | 'passed'
    required_contract: 'LAB-01'
    reason: string | null
    engine?: string
    sample_eligibility_checks?: Record<string, {
      status: 'passed' | 'failed' | 'unavailable'
      observed: number | null
      operator: string | null
      requirement: number | null
      reason: string | null
    }>
    recovery_report_id?: string
    recovery_report_hash?: string
    recovery_contract_report_id?: string
    recovery_contract_hash?: string
    held_out_manifest_hash?: string
    development_grid_hash?: string
    interpretation_scope?: string
  }
  scientific_eligibility: {
    status: 'eligible' | 'diagnostic_only' | 'unavailable'
    reason: string | null
    blocking_checks?: Array<{
      category: 'variation' | 'identifiability'
      name: string
      reason: string | null
    }>
  }
}

export type ConversationGraphTask = {
  id: string
  task_key: string
  status: string
  progress: number
  checkpoint: Record<string, unknown>
  error: string | null
}

export type ConversationGraphRun = Run & {
  snapshot_id: string
  tasks: ConversationGraphTask[]
}

export type ConversationGraphMessage = {
  id: string
  conversation_id: string
  external_id: string
  revision_id: string
  sender_id: string | null
  sender_name: string
  sent_at: string
  text: string
  text_hash: string
}

export type AnnotationReview = {
  id: string
  decision: 'confirmed' | 'disputed' | 'rejected'
  reviewer: string
  rationale?: string | null
}

export type ReplyCandidateFeatureEvidence = {
  value: unknown
  availability: {
    status: 'AVAILABLE' | 'UNAVAILABLE'
    reason: string | null
  }
  provenance: Record<string, unknown>
}

export type ReplyCandidateFeatureBundle = {
  schema: 'hetaira.reply-candidate-features.v1'
  policy_version: string
  candidate_policy_version: string
  role: 'challenger_features_only'
  ranking_effect: 'none'
  historical_cutoff: 'strictly_before_source_timestamp'
  features: Record<string, ReplyCandidateFeatureEvidence>
}

export type ResponseCandidate = {
  id: string
  annotation_id: string
  source_message_id: string
  target_message_id: string
  source_revision_id: string
  target_revision_id: string
  method: string
  rank: number
  raw_score: number
  score_semantics: 'uncalibrated_similarity'
  candidate_features: ReplyCandidateFeatureBundle | null
  proposal_eligible: boolean
  eligibility_reasons: string[]
  status: string
  review: AnnotationReview | null
  measurement_uncertainty?: MeasurementUncertaintyInput
  probability_status?: Record<string, unknown>
  sampling_eligibility?: Record<string, unknown>
}

export type MeasurementUncertaintyInput = {
  schema_version: 'measurement-uncertainty-input@0.2.0'
  source: Record<string, unknown>
  review: Record<string, unknown> | null
  validity_state: 'SOURCE_NATIVE' | 'REVIEWED' | 'PROVISIONAL' | 'DISPUTED' | 'REJECTED' | 'ABSTAIN' | 'UNAVAILABLE'
  score_semantics: string
  raw_score: number | null
  calibrated_probability: number | null
  calibration_identity: string | null
  alternatives: Array<Record<string, unknown>>
  endpoint_state: 'RESOLVED' | 'ALTERNATIVE_SET' | 'DISPUTED' | 'ABSTAIN' | 'NO_LINK_ALLOWED' | 'UNAVAILABLE'
  dependencies: Array<Record<string, unknown>>
  sampling_contract: Record<string, unknown> | null
}

export type DiscourseRelation = {
  id: string
  annotation_id: string
  source_message_id: string
  target_message_id: string
  source_revision_id: string
  target_revision_id: string
  relation_type: string
  method: string
  raw_score: number | null
  status: string
  review: AnnotationReview | null
}

export type ConversationGraph = {
  run: ConversationGraphRun
  validity_report: ValidityReport
  messages: ConversationGraphMessage[]
  explicit_replies: Array<{
    source_message_id: string
    target_message_id: string
    relation_type: 'REPLIES_TO'
    source_native: true
    markup_certainty: 1
    semantic_response_confidence: null
    score_semantics: 'source_markup_certainty'
    legacy_confidence: 1
    confidence: 1
    measurement_uncertainty?: MeasurementUncertaintyInput
    probability_status?: Record<string, unknown>
    sampling_eligibility?: Record<string, unknown>
  }>
  response_candidates: ResponseCandidate[]
  discourse_relations: DiscourseRelation[]
  page: { offset: number; limit: number }
  guardrail: string
}

export type ConversationGraphEvaluation = {
  status: string
  reference_population: {
    split: 'train' | 'development' | 'test'
    units: number
    split_policy_ids: string[]
    split_policy_hashes: string[]
    split_limitation: string | null
  }
  candidate_policy?: Record<string, unknown>
  candidate_feature_policy?: Record<string, unknown>
  candidate_generation: {
    availability_status: 'AVAILABLE' | 'UNAVAILABLE'
    reason?: string
    reference_targets: number
    generated_pairs?: number
    hits?: number
    recall: number | null
    precision: number | null
    coverage: number | null
    out_of_window_native_targets: number | null
    out_of_window_native_hits: number | null
    out_of_window_native_misses: number | null
  }
  reply_ranking: Record<string, {
    reference_targets?: number
    hits?: number
    full_ranking_recall?: number | null
    full_ranking_precision?: number | null
    mean_reciprocal_rank?: number | null
    coverage?: number | null
    rank_tradeoff?: Array<{
      k: number
      predicted_pairs: number
      true_positive: number
      precision: number | null
      recall: number | null
    }>
    comparable_sources?: number
    disagreements?: number
    rate?: number | null
  }>
  discourse: {
    reference_relations: number
    predicted_relations: number
    true_positive: number
    precision: number | null
    recall: number | null
    f1: number | null
    by_label: Record<string, unknown>
  }
  reference_judgments: Record<string, number>
  calibration: { ece: number | null; brier: number | null; reason: string }
}

export type LinguisticAnnotation = {
  id: string
  kind: string
  value: Record<string, unknown>
  evidence: Annotation['evidence']
  status: string
  raw_confidence: number | null
  calibrated_confidence: number | null
  alternatives: Array<{ value: Record<string, unknown> }>
  provenance: Record<string, unknown>
}

export type LinguisticAnalysis = {
  run: ConversationGraphRun
  message_id: string
  revision_id: string
  annotations: LinguisticAnnotation[]
  guardrail: string
  validity_report?: ValidityReport
}

export type ReasoningGraph = {
  run: ConversationGraphRun
  validity_report?: ValidityReport
  propositions: Array<{ id: string; text: string; type: string }>
  relations: Array<{
    id: string
    annotation_id: string
    source_proposition_id: string
    target_proposition_id: string
    relation_type: string
    method: string
    raw_score: number | null
    status: string
  }>
  argument_components: Array<{
    id: string
    proposition_id: string
    component_type: string
    status: string
    evidence: Annotation['evidence']
  }>
  relation_candidates: Array<{
    id: string
    source_proposition_id: string
    target_proposition_id: string
    accepted_relation: null
    proposal_eligible: boolean
    eligibility_reasons: string[]
    abstention_reasons?: string[]
    status: string
    evidence: Annotation['evidence']
  }>
  nli_challengers: Array<{
    id: string
    source_proposition_id: string
    target_proposition_id: string
    label: string
    scores: Record<string, number>
    truth_status: string
    status: string
    calibrated_confidence: number | null
  }>
  guardrail: string
}

export type SemanticIdentityLevel =
  | 'EXACT_IDENTITY'
  | 'REVIEWED_SEMANTIC_IDENTITY'
  | 'PROVISIONAL_SEMANTIC_NEIGHBORHOOD'

export type SemanticIdentityRelationType =
  | 'SEMANTICALLY_EQUIVALENT'
  | 'REFINES'
  | 'SPECIALIZES'
  | 'REVISES'
  | 'CONTRADICTS'
  | 'RELATED'

export type TemporalScopeMetadata = {
  mode?: string
  prediction_time?: string | null
  availability_status?: string
  available_at?: string | null
  max_input_available_at?: string | null
  max_dependency_available_at?: string | null
  max_object_available_at?: string | null
  max_event_available_at?: string | null
  max_goal_available_at?: string | null
  semantic_identity_available_at?: string | null
  outcome_available_at?: string | null
  retrospective_future_bracket_proxies_present?: boolean
  unknown_reasons?: string[]
  support_start_at?: string | null
  support_end_at?: string | null
  computed_at?: string | null
  predictive_eligible?: boolean
  predictive_reason?: string | null
  [key: string]: unknown
}

export type DomainRecordAvailability = {
  availability_status: 'KNOWN' | 'UNKNOWN' | string
  available_at: string | null
  event_at?: string | null
  observed_at?: string | null
  review_available_at?: string | null
  source_availability_status?: string
  source_evidence_available_at?: string | null
  reason?: string | null
}

export type OutcomeConsumptionManifest = {
  schema: string
  outcome_run_id: string
  snapshot_id: string
  segmentation_run_id: string | null
  semantic_identity_run_id: string | null
  semantic_identity_state_hash: string | null
  state_ordering_policy: string
  episode_goal_ordering_policy: string
  object_count: number
  participant_count: number
  event_count: number
  episode_goal_count: number
  content_hash: string
}

export type DecisionIncorporationBinding = {
  knowledge_event_id: string
  knowledge_event_content_hash: string
  outcome_object_id: string | null
  outcome_object_content_hash?: string | null
  supporting_uptake_event_id: string | null
  supporting_uptake_content_hash: string | null
  legacy_provenance_unknown: boolean
  interpretation_scope: string
  decision_at_incorporation: {
    state: 'OBSERVED' | 'UNKNOWN' | 'CONFLICTED'
    status: string | null
    event_id: string | null
    event_content_hash: string | null
    occurred_at: string | null
    tied_statuses: string[]
  } | null
  decision_current_state: {
    state: 'OBSERVED' | 'UNKNOWN' | 'CONFLICTED'
    status: string | null
    event_id: string | null
    event_content_hash: string | null
    occurred_at: string | null
    tied_statuses: string[]
    reversal_status?: 'REVERSED' | 'NOT_REVERSED' | 'CONFLICTED' | 'UNKNOWN'
    decision_currently_reversed: boolean | null
    reversed_after_incorporation: boolean | null
  } | null
}

export type KnowledgeConsumptionManifest = {
  schema: string
  knowledge_run_id: string
  snapshot_id: string
  segmentation_run_id: string | null
  semantic_identity_run_id: string | null
  semantic_identity_state_hash: string | null
  opportunity_set_id: string | null
  opportunity_set_hash: string | null
  outcome_run_id: string | null
  outcome_consumption_hash: string | null
  event_count: number
  decision_incorporation_bindings: DecisionIncorporationBinding[]
  content_hash: string
}

export type DomainAnalysisRunSummary = {
  id: string
  snapshot_id: string
  run_type: string
  status: string
  analysis_version?: string | null
  started_at?: string | null
  completed_at?: string | null
  configuration: Record<string, unknown>
}

export type SemanticIdentityReviewConflict = {
  status: 'CLEAR' | 'DISPUTED' | 'CONTESTED'
  policy: string
  confirmed_equivalence_review_ids: string[]
  active_confirmed_equivalence_review_ids?: string[]
  contesting_review_ids: string[]
  has_non_union_confirmation_only?: boolean
  same_reviewer_reversal: boolean
}

export type SemanticClusterSplitPayload = {
  reviewer: string
  rationale: string
  partitions?: string[][]
  contesting_review_id?: string
}

export type SemanticIdentityArtifact = {
  run: ConversationGraphRun
  validity_report: ValidityReport
  temporal_scope?: TemporalScopeMetadata
  identity_contract: {
    levels: SemanticIdentityLevel[]
    accepted_grouping_levels: SemanticIdentityLevel[]
    provisional_neighborhoods_are_clusters: false
    similarity_is_transitive: false
    identity_union_relations: SemanticIdentityRelationType[]
    non_union_relations: SemanticIdentityRelationType[]
    human_confirmation_is_scientific_validation: false
    review_conflict_policy?: string
    automatic_global_split_on_pair_rejection?: boolean
  }
  proposition_mentions: SemanticIdentityPropositionMention[]
  concept_mentions: SemanticIdentityConceptMention[]
  candidate_pairs: Array<{
    id: string
    source_scope: string
    source_id: string
    source_text: string | null
    target_scope: string
    target_id: string
    target_text: string | null
    lexical_signal: SemanticIdentitySignal
    lemma_signal: SemanticIdentitySignal
    entity_signal: SemanticIdentitySignal
    srl_signal: SemanticIdentitySignal
    encoder_signal: SemanticIdentitySignal
    raw_similarity: number | null
    calibrated_probability: number | null
    score_semantics: string
    candidate_state: SemanticIdentityLevel
    alternatives: Array<{
      target_id: string
      target_text: string | null
      rank: number
      raw_similarity: number | null
    }>
    reviews: Array<{
      id: string
      sequence: number
      reviewer: string
      decision: string
      relation_type: SemanticIdentityRelationType | null
      evidence: Array<Record<string, unknown>>
      reviewed_at: string
    }>
    review_conflict?: SemanticIdentityReviewConflict
  }>
  proposition_clusters: SemanticIdentityCluster[]
  concept_clusters: SemanticIdentityCluster[]
  relations: Array<{
    id: string
    source_scope: string
    source_id: string
    target_scope: string
    target_id: string
    relation_type: SemanticIdentityRelationType
    identity_level: SemanticIdentityLevel
    review_id: string | null
    evidence: Array<Record<string, unknown>>
  }>
  chronological_mentions: SemanticIdentityPropositionMention[]
  chronological_concept_mentions: SemanticIdentityConceptMention[]
  split_result?: {
    predecessor_cluster_id: string
    created_cluster_ids: string[]
  }
  guardrails: string[]
}

export type SemanticIdentitySignal = {
  status: string
  method: string
  raw_similarity: number | null
  calibrated_probability: number | null
  score_semantics: string
  reason: string | null
}

export type SemanticIdentityPropositionMention = {
  id: string
  source_annotation_id: string
  message_id: string
  revision_id: string
  start_codepoint: number
  end_codepoint: number
  text: string
  language: string
  proposition_type: string
  producer: {
    analysis_run_id: string
    pipeline_version: string | null
    model_provider: string | null
    model: string | null
  }
  occurred_at: string
  exact_identity: {
    status: string
    identity_level: SemanticIdentityLevel | null
    identity_key: string | null
    key_version: string
    structure: Record<string, unknown>
    unavailable_reasons: string[]
    scientific_status: string
  } | null
  identity_reference: {
    identity_level: SemanticIdentityLevel
    cluster_id: string
    cluster_key: string
    cluster_version: number
    identity_key_version: string
    exact_identity_key: string | null
    validation_status: string
  } | null
}

export type SemanticIdentityConceptMention = {
  id: string
  message_id: string
  revision_id: string
  start_codepoint: number
  end_codepoint: number
  exact_text: string
  normalized_text: string
  mention_kind: string
  language: string
  producer: string
  evidence: Array<Record<string, unknown>>
  occurred_at: string
  identity_reference: SemanticIdentityPropositionMention['identity_reference']
}

export type SemanticIdentityCluster = {
  id: string
  cluster_key: string
  version: number
  predecessor_ids: string[]
  decision_type: string
  identity_level: SemanticIdentityLevel
  identity_key_version: string
  validation_status: string
  validation_evidence?: Record<string, unknown>
  is_active?: boolean
  support_status?: 'UNCONTESTED' | 'CONTESTED' | 'SUPERSEDED'
  contesting_candidate_ids?: string[]
  contesting_review_ids?: string[]
  remediation_action?: string | null
  availability?: TemporalScopeMetadata
  members: Array<Record<string, unknown>>
}

export type StanceTargetReference = {
  proposition_id: string
  text: string | null
  comparison_key: string
  comparison_basis: string
  identity_reference: SemanticIdentityPropositionMention['identity_reference']
}

export type StanceTrajectoryArtifact = {
  artifact_id: string
  content_hash: string
  run: ConversationGraphRun
  validity_report: ValidityReport
  temporal_scope?: TemporalScopeMetadata
  analysis_version: string
  corpus_id: string
  snapshot_id: string
  dependencies: {
    foundation_run_id: string
    semantic_identity_run_id: string
    semantic_identity_state_hash: string
    observation_state_hash: string
  }
  state_specification: {
    carry_forward_policy: 'NONE'
    carry_forward_is_observed: false
  }
  participants: Array<{ id: string; display_name: string; pseudonym: string }>
  stance_events: Array<{
    id: string
    channel: 'STANCE'
    annotation_id: string
    holder_id: string
    occurred_at: string
    source_message_id: string | null
    source_revision_id: string | null
    source_text: string | null
    position: string | null
    strength: number | null
    certainty: number | null
    target_weight: number | null
    resolution_status: string
    review_state: string
    attribution: {
      attributed_source_id: string | null
      quoted_view: boolean
      speaker_position_eligible: boolean
      ineligibility_reason: string | null
    }
    target: StanceTargetReference | null
    alternatives: Array<{
      target: StanceTargetReference
      weight: number | null
      calibrated_probability: number | null
    }>
    measurement_uncertainty: MeasurementUncertaintyInput
    speaker_position_eligible: boolean
    speaker_position_ineligibility_reason: string | null
    probability_status: Record<string, unknown>
    sampling_eligibility: Record<string, unknown>
  }>
  epistemic_events: Array<{
    id: string
    channel: 'EPISTEMIC'
    annotation_id: string
    holder_id: string
    occurred_at: string
    source_message_id: string
    source_revision_id: string
    polarity: string
    commitment: number
    certainty: number
    evidential_basis: string
    attributed_source_id: string | null
    resolution_status: string
    review_state: string
    target: StanceTargetReference
    alternatives: Array<{
      target: StanceTargetReference
      weight: number | null
      calibrated_probability: number | null
    }>
    measurement_uncertainty: MeasurementUncertaintyInput
    speaker_position_eligible: boolean
    speaker_position_ineligibility_reason: string | null
  }>
  trajectories: Array<{
    channel: 'STANCE' | 'EPISTEMIC'
    holder_id: string
    comparison_key: string
    target: StanceTargetReference
    observation_ids: string[]
    observations: number
    transitions: Array<{
      from_event_id: string
      to_event_id: string
      from_state: Record<string, unknown>
      to_state: Record<string, unknown>
      from_uncertainty?: {
        validity_state: MeasurementUncertaintyInput['validity_state'] | null
        endpoint_state: MeasurementUncertaintyInput['endpoint_state'] | null
        score_semantics: string | null
        calibrated_probability: number | null
      }
      to_uncertainty?: {
        validity_state: MeasurementUncertaintyInput['validity_state'] | null
        endpoint_state: MeasurementUncertaintyInput['endpoint_state'] | null
        score_semantics: string | null
        calibrated_probability: number | null
      }
      observed_endpoint_difference: boolean
      elapsed_seconds: number
      gap: {
        status: string
        start_at: string
        end_at: string
        carry_forward_applied: false
      }
    }>
    carry_forward_policy: 'NONE'
  }>
  unresolved_observations: StanceTrajectoryArtifact['stance_events']
  agreement_graph: {
    status: 'AVAILABLE' | 'UNAVAILABLE'
    reason: string | null
    layer: 'STANCE_POSITION_ONLY'
    time_support_policy: {
      policy: 'MAX_OBSERVATION_GAP_SECONDS' | 'UNDECLARED'
      max_gap_seconds: number | null
    }
    comparison_candidates: Array<{
      comparison_key: string
      target: StanceTargetReference
      left_event_id: string
      right_event_id: string
      left_holder_id: string
      right_holder_id: string
      left_position?: string
      right_position?: string
      gap_seconds: number
      time_support_status: 'COMPARABLE' | 'OUTSIDE_OR_UNDECLARED_TIME_SUPPORT'
      position_support_status?: 'SIGNED_COMPARABLE' | 'UNSIGNED_OBSERVED_POSITION'
    }>
    edges: Array<{
      comparison_key: string
      target: StanceTargetReference
      left_event_id: string
      right_event_id: string
      left_holder_id: string
      right_holder_id: string
      gap_seconds: number
      time_support_status: string
      layer: 'STANCE_POSITION_ONLY'
      left_position: string
      right_position: string
      alignment: 'ALIGNED' | 'CONTRADICTORY'
      signed_alignment: 1 | -1
    }>
    missingness: {
      unresolved_or_disputed_stance_observations: number
      speaker_position_ineligible_observations?: number
      observed_target_position_observations?: number
      observed_unsigned_position_observations?: number
      eligible_stance_observations: number
      shared_target_candidate_pairs: number
      signed_shared_target_candidate_pairs?: number
    }
    interpretation: string
    coalition_status: 'GATED'
    persuasion_status: 'GATED'
  }
  guardrails: string[]
}

export type OutcomeEvent = {
  id: string
  sequence: number
  episode_id: string
  status: string
  observation_state: string
  occurred_at: string
  observed_at: string
  source_message_id: string | null
  source_revision_id: string | null
  actor_id: string | null
  endpoint: Record<string, unknown>
  producer: string
  review: { state?: string; reviewer?: string | null; [key: string]: unknown }
  evidence: Array<Record<string, unknown>>
  alternatives: Array<Record<string, unknown>>
  availability?: DomainRecordAvailability
}

export type OutcomeObject = {
  id: string
  object_type: 'QUESTION' | 'PROPOSAL' | 'DECISION' | 'COMMITMENT' | 'DISAGREEMENT'
  episode_id: string
  segmentation_run_id: string
  source: {
    message_id: string
    revision_id: string
    annotation_id: string | null
    start_codepoint: number
    end_codepoint: number
    exact_text: string
    exact_text_hash: string
  }
  endpoint: Record<string, unknown>
  producer: string
  discovery_basis: string
  record_status: string
  review: Record<string, unknown>
  evidence: Array<Record<string, unknown>>
  alternatives: Array<Record<string, unknown>>
  participants: Array<{
    participant_id: string
    role: string
    evidence: Array<Record<string, unknown>>
  }>
  accepted_status: string | null
  candidate_status: string | null
  reviewed_outcome_observation: {
    state: 'OBSERVED' | 'UNKNOWN' | 'CONFLICTED'
    latest_confirmed_event_id: string | null
    tied_latest_confirmed_event_ids?: string[]
    tied_latest_confirmed_statuses?: string[]
    state_ordering_policy?: string
    missing_evidence_does_not_imply_status: true
  }
  disputed_event_ids: string[]
  availability?: DomainRecordAvailability
  events: OutcomeEvent[]
}

export type OutcomeObjectCreatePayload = {
  run_id: string
  object_type: 'QUESTION' | 'PROPOSAL' | 'DECISION' | 'COMMITMENT' | 'DISAGREEMENT'
  source_revision_id: string
  start_codepoint: number
  end_codepoint: number
  initial_status: string
  reviewer: string
  proposition_id?: string
  occurred_at?: string
  evidence?: Array<Record<string, unknown>>
  alternatives?: Array<Record<string, unknown>>
}

export type EpisodeGoalEvent = {
  id: string
  episode_id: string
  sequence: number
  goal: string
  action: 'ADD' | 'END'
  basis: 'HUMAN_DECLARED' | 'PROVISIONALLY_INFERRED'
  occurred_at: string
  observed_at: string
  producer: string
  review: Record<string, unknown>
  evidence: Array<Record<string, unknown>>
  alternatives: Array<Record<string, unknown>>
  availability?: DomainRecordAvailability
}

export type OutcomeArtifact = {
  schema: 'hetaira.outcome-events.v1'
  analysis_version: string
  run: ConversationGraphRun
  validity_report: ValidityReport
  temporal_scope?: TemporalScopeMetadata
  consumption_manifest?: OutcomeConsumptionManifest
  dependencies: {
    segmentation_run_id: string
    segmentation_fingerprint: string
    foundation_run_id: string
    semantic_identity_run_id: string
    semantic_identity_state_hash: string
  }
  outcome_vocabulary: Record<string, string[]>
  state_ordering_policy?: string
  episode_goal_ordering_policy?: string
  participants: Array<{ id: string; display_name: string; pseudonym: string }>
  objects: OutcomeObject[]
  episode_goal_vocabulary: string[]
  episode_goals: EpisodeGoalEvent[]
  active_episode_goals: Record<
    string,
    { human_declared: string[]; provisionally_inferred: string[] }
  >
  guardrails: string[]
}

export type KnowledgeEvent = {
  id: string
  event_type:
    | 'INTRODUCED'
    | 'EXPOSED'
    | 'ACKNOWLEDGED'
    | 'REUSED'
    | 'ENDORSED'
    | 'TRANSMITTED'
    | 'INCORPORATED_INTO_DECISION'
  subject_scope: 'CONCEPT_MENTION' | 'PROPOSITION_MENTION'
  subject_id: string
  identity_reference: Record<string, unknown>
  actor_id: string | null
  source_participant_id: string | null
  recipient_id: string | null
  source_message_id: string | null
  source_revision_id: string | null
  source_start_codepoint: number | null
  source_end_codepoint: number | null
  decision_outcome_object_id: string | null
  event_at: string
  observed_at: string
  exposure_level: 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
  exposure_basis: Record<string, unknown>
  uncertainty: Record<string, unknown>
  producer: string
  review: Record<string, unknown>
  evidence: Array<Record<string, unknown>>
  alternatives: Array<Record<string, unknown>>
  availability?: DomainRecordAvailability
}

export type KnowledgeExposureEvidence = {
  identity_reference: Record<string, unknown>
  subject_id: string
  source_message_id: string
  participant_id: string
  exposure_level: 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
  concept_exposure_level: 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
  basis: string
  concept_read_status: 'UNKNOWN' | string
  creates_exposed_event: boolean
  read_receipt_claim: boolean
  endorsement_claim: boolean
  retrospective_proxy_uses_future_bracket?: boolean
  predictive_eligible?: boolean
  temporal_scope_basis?: string
  reply_message_id?: string
  relation_id?: string
}

export type KnowledgeUptakeSummary = {
  identity_reference: Record<string, unknown>
  introduced_event_id: string
  population_definition: string
  observation_horizon: {
    start_at: string | null
    window_start_at: string | null
    window_end_at: string | null
    censor_at: string | null
    observation_window_id: string | null
    basis: string
  }
  prior_uptake_exclusion: string
  prior_uptake_excluded_actor_count: number
  introducing_actor_excluded: boolean
  censoring: {
    policy: string
    unknown_prior_history_retained: boolean
    post_censor_reuse_excluded: number
  }
  uptake_event: 'REUSED'
  strata: Array<{
    exposure_level: 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
    denominator: number
    first_uptake: number
    repeat_uptake: number
    first_uptake_rate: number | null
    rate_semantics: string
  }>
}

export type KnowledgeTrace = {
  identity_reference: Record<string, unknown>
  events: KnowledgeEvent[]
  opportunities_and_exposure: KnowledgeExposureEvidence[]
  gaps: string[]
  alternatives: Array<Record<string, unknown>>
}

export type KnowledgeFlowArtifact = {
  schema: 'hetaira.knowledge-flow.v1'
  analysis_version: string
  run: Run & { snapshot_id: string }
  validity_report: ValidityReport
  temporal_scope?: TemporalScopeMetadata
  consumption_manifest?: KnowledgeConsumptionManifest
  dependencies: {
    segmentation_run_id: string
    segmentation_fingerprint: string
    semantic_identity_run_id: string
    semantic_identity_state_hash: string
    opportunity_set_id: string
    opportunity_set_hash: string
    outcome_run_id: string | null
  }
  event_types: KnowledgeEvent['event_type'][]
  exposure_levels: Array<'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'>
  events: KnowledgeEvent[]
  exposure_evidence: KnowledgeExposureEvidence[]
  traces: KnowledgeTrace[]
  uptake_summaries: KnowledgeUptakeSummary[]
  guardrails: string[]
}

export type TopicReliabilityReport = {
  schema: string
  status: 'available' | 'partial' | 'unavailable'
  scientific_status: 'diagnostic_only'
  scientific_reason: string
  seed_stability: Record<string, {
    status: string
    successful_fits?: number
    comparison_count?: number
    mean_top_term_jaccard?: number
    mean_document_assignment_agreement?: number
    mean_adjusted_rand_index?: number
  }>
  bootstrap_stability: {
    status: string
    resampling_unit: string
    unique_resampling_units?: number
    methods?: Record<string, {
      status: string
      successful_draws?: number
      requested_draws?: number
      mean_top_term_jaccard?: number
      mean_document_assignment_agreement?: number
      mean_adjusted_rand_index?: number
    }>
    reason?: string
  }
  topic_count_sensitivity: { status: string; baseline_topic_count?: number }
  preprocessing_sensitivity: { status: string }
  method_disagreement: {
    status: string
    reason?: string
    methods?: string[]
    interpretation?: string
    mean_top_term_jaccard?: number
    document_assignment_agreement?: number
    adjusted_rand_index?: number
  }
  coverage: {
    requested_fits: number
    successful_fits: number
    failed_or_unavailable_fits: number
  }
  failures: Array<Record<string, unknown>>
}

export type ChangePointInferenceTest = {
  member_id: string
  label: string
  metadata: Record<string, unknown>
  status: string
  reason?: string | null
  decision: 'no_change' | 'change_candidate' | 'unavailable'
  raw_p: number | null
  adjusted_p: number | null
  correction: string
  decision_level?: number
  observed?: {
    month: string
    score: number
    absolute_mean_shift: number
    standardized_mean_shift: number
  }
  location_uncertainty?: {
    status: string
    lower_month?: string
    upper_month?: string
    interpretation?: string
  }
  scientific_change_claim?: { status: string; reason: string }
}

export type LatentStateReliabilityModel = {
  status: string
  reason?: string | null
  state_count: number
  role: string
  states_are_unlabeled?: boolean
  initializations: Array<{
    seed: number
    status: string
    converged: boolean
    log_likelihood?: number
  }>
  occupancy?: Record<string, number>
  transition_counts?: number[][]
  posterior_probabilities?: Array<{
    month: string
    probabilities: Record<string, number>
  }>
  posterior_probability_semantics?: string
  information_criteria?: {
    status: string
    parameter_count: number
    aic: number | null
    bic: number | null
  }
  held_out_likelihood?: {
    status: string
    reason?: string
    fit_scope: string
    mean_log_likelihood_per_time_point?: number
  }
  bootstrap_stability?: {
    status: string
    reason?: string
    successful_draws?: number
    requested_draws?: number
    mean_aligned_assignment_agreement?: number
    mean_adjusted_rand_index?: number
  }
}

export type LatentStateReliabilityReport = {
  schema: string
  status: 'available' | 'partial' | 'unavailable'
  reason?: string | null
  scientific_status: 'diagnostic_only'
  scientific_state_estimates: ScientificStateEstimateStatus
  held_out_policy: {
    status: string
    reason?: string | null
    training_fraction: number
    minimum_training_time_points: number
    minimum_held_out_time_points: number
    future_rows_allowed_in_fit?: boolean
  }
  models: Record<string, LatentStateReliabilityModel>
}

export type ScientificStateEstimateStatus = {
  status: string
  reason: string | null
  recovery_status?: string
  reliability_status?: string
  interpretation_scope?: string
  model_selection_claim?: string
  promotion_claim?: string
}

export type SemanticStateArtifact = {
  generated_at?: string
  validity_report?: ValidityReport
  artifact_id: string
  content_hash: string
  analysis_version: string
  corpus_id: string
  snapshot_id: string
  segmentation_dependency?: {
    run_id: string
    fingerprint: string
    algorithm: string
    configuration: Record<string, unknown>
    legacy_provenance: string
    status: string
  }
  temporal_scope?: {
    mode: 'RETROSPECTIVE_SNAPSHOT' | 'PREDICTIVE_AS_OF'
    prediction_time: string | null
    input_availability_status: string
    max_input_available_at: string | null
    support_start_at: string | null
    support_end_at: string | null
    message_count: number
  }
  resolved_dependencies?: {
    representation: 'tfidf_context' | 'sentence_embedding'
    version?: string
    requirement?: Record<string, unknown>
    resolution?: Record<string, unknown>
  }
  semantic_change: {
    status: string
    representation?: string
    representation_role?: string
    reason?: string
    inference_status?: string
    inference_reason?: string
    descriptive_only?: boolean
    window_policy?: {
      policy: string
      version: string
      timezone_policy: string
      empty_month_policy: string
    }
    eligibility_policy?: {
      status: string
      required_contract: string
      reason?: string | null
      thresholds: Record<string, number | null>
      recovery_report_id?: string
      recovery_report_hash?: string
      recovery_contract_report_id?: string
      recovery_contract_hash?: string
    }
    occurrence_level_change?: {
      status: string
      required_contract: string
      reason: string
    }
    boundary_family?: {
      schema: string
      version: string
      content_hash: string
      automatic_fallback: boolean
      outcome_dependent_selection: string
      members: Record<string, {
        status: string
        reason?: string | null
        window_width_months?: number | null
        target_occurrences_per_window?: number | null
      }>
    }
    sensitivity_specifications?: Record<string, {
      status: string
      reason?: string | null
      policy: string
      role?: string
      automatic_fallback?: boolean
      scientific_status?: string
      realized_boundary_manifest_hash?: string
      rolling_width_months?: number | null
      target_occurrences_per_window?: number
      predictive_use?: string
      window_inventory?: Array<Record<string, unknown>>
      comparisons?: Array<Record<string, unknown>>
    }>
    hypothesis_family?: {
      id: string
      family_key: string
      test_universe: Array<{ id: string; label: string; metadata: Record<string, unknown> }>
      correction: { method: string; rationale: string; discovery_flag_policy?: string; promotion_flag_policy?: string }
    }
    terms: Array<{ term: string; average_pairwise_cosine_distance: number }>
    window_inventory?: Array<{
      conversation_id: string
      month: string
      observed_message_count: number
      distinct_participants: number
      activity_status: string
      coverage: { status: string; reason: string }
    }>
    comparisons?: Array<{
      conversation_id: string
      status: string
      reason: string | null
      scientific_status?: string
      scientific_reason?: string | null
      scientifically_eligible_term_count?: number
      left: { month: string; observed_message_count: number; coverage: { status: string } }
      right: { month: string; observed_message_count: number; coverage: { status: string } }
      terms: Array<{
        term: string
        status: string
        scientific_status?: string
        average_pairwise_cosine_distance: number | null
        support: {
          left: { occurrences: number; distinct_messages: number; distinct_participants: number }
          right: { occurrences: number; distinct_messages: number; distinct_participants: number }
        }
        scientific_eligibility: {
          status: string
          required_contract: string
          failed_criteria?: string[]
          windows?: {
            left: { status: string; observed: Record<string, number>; failed_criteria: string[] }
            right: { status: string; observed: Record<string, number>; failed_criteria: string[] }
          }
        }
      }>
      unavailable_terms?: Array<{
        term: string
        status: string
        reason: string | null
        scientific_status?: string
        average_pairwise_cosine_distance: number | null
        support: {
          left: { occurrences: number; distinct_messages: number; distinct_participants: number }
          right: { occurrences: number; distinct_messages: number; distinct_participants: number }
        }
        scientific_eligibility: { status: string; required_contract: string }
      }>
    }>
  }
  topic_challengers: {
    models: Record<string, {
      status: string
      topic_count?: number
      reason?: string
      topics?: Array<{
        topic_id: number
        terms: string[]
        trajectory: Array<{ month: string; documents: number; share: number }>
      }>
    }>
    agreement: { adjusted_rand_index: number; interpretation: string } | null
    reliability?: TopicReliabilityReport
  }
  change_points: {
    inference_status?: string
    inference_reason?: string
    descriptive_only?: boolean
    hypothesis_family?: {
      id: string
      family_key: string
      test_universe: Array<{ id: string; label: string; metadata: Record<string, unknown> }>
      correction: { method: string; rationale: string; discovery_flag_policy?: string; promotion_flag_policy?: string }
    }
    calendar_timeline?: Array<{
      month: string
      status: string
      message_activity: number | null
    }>
    search_aware_inference?: {
      status: string
      reason?: string | null
      family_size: number
      available_tests: number
      unavailable_tests: number
      correction_status: string
      tests: ChangePointInferenceTest[]
    }
    message_activity: Array<{ method: string; month: string; score: number }>
    topic_prevalence?: Record<string, Array<{
      topic_id: number
      series?: Array<{ month: string; share: number | null; status: string }>
      candidates: Array<{ method: string; month: string; score: number }>
    }>>
  }
  conversation_states: {
    status: string
    method?: string
    inference_mode?: string
    predictive_eligible?: boolean
    states_are_unlabeled?: boolean
    sequence?: Array<{ month: string; state: string }>
    transition_matrix?: number[][]
    state_means_standardized?: number[][]
    features?: string[]
    reason?: string
    fit_eligibility?: FitEligibility
    scientific_state_estimates?: ScientificStateEstimateStatus
    reliability?: LatentStateReliabilityReport
    as_of_state?: {
      month: string
      state: string
      probabilities: Record<string, number>
    }
  }
  guardrail: string
}

export type SemanticStateBuildRequest = {
  representation: 'tfidf' | 'sentence_embedding'
  snapshot_id?: string
  segmentation_run_id?: string
  feature_set_id?: string
  feature_run_id?: string
  prediction_time?: string
  semantic_window_recovery_report_id?: string
  latent_state_recovery_report_id?: string
  window_sensitivity?: {
    rolling_window_months?: number
    occurrence_balanced_target_occurrences?: number
  }
}

export type NetworkSequenceArtifact = {
  artifact_id: string
  content_hash: string
  generated_at?: string
  validity_report?: ValidityReport
  snapshot_id?: string
  segmentation_dependency?: {
    run_id: string
    fingerprint: string
    algorithm: string
    configuration: Record<string, unknown>
    legacy_provenance: string
    status: string
  }
  community_lineage_recovery_binding?: {
    status: 'bound' | 'unavailable'
    reason?: string | null
    recovery_report_id?: string
    recovery_contract_report_id?: string
    production_parameters?: Record<string, unknown>
  }
  excitation_moment_baseline?: {
    status: string
    method?: string
    spectral_radius?: number
    spectral_radius_ge_one?: boolean
    spectral_radius_interpretation?: string
    reason?: string
    fit_eligibility?: FitEligibility
  }
  hawkes?: { status: string; method?: string; spectral_radius?: number; reason?: string }
  multilayer_communities: {
    layers: Record<string, { status: string; communities: Array<{ community_id: number; participants: Array<{ id: string; name: string }> }> }>
    dynamic_interaction: Array<{
      month: string
      status: string
      communities?: Array<{ community_id: number; participants: Array<{ id: string; name: string }> }>
      reason?: string
    }>
    community_lineage?: {
      status: string
      scientific_status: string
      method?: string
      identity_rule?: string
      threshold_calibration?: {
        status: string
        reason?: string
        overlap_metric?: string
        minimum_overlap_fraction?: number
        recovery_report_id?: string
      }
      resolution_sensitivity?: {
        status: string
        reason?: string
        selected_resolution?: number
        evaluated_resolutions?: number[]
        recovery_report_id?: string
      }
      interpretation?: string
      events: Array<{ type: string; [key: string]: unknown }>
      transitions: Array<{
        from_month: string
        to_month: string
        status: string
        reason?: string
        overlap_matrix?: number[][]
        diagnostics?: {
          shared_actor_count: number
          variation_of_information: number | null
          hungarian_overlap_fraction_of_shared_actors: number | null
        }
      }>
    }
    knowledge_flow: { status: string; reason: string }
    stance?: { status: string; reason: string }
    relationship_states?: { status: string; reason: string }
  }
  network_motifs: {
    status: string
    reason?: string
    method?: string
    permutations: number
    accepted_draws?: number
    distinct_worlds?: number
    duplicate_draws?: number
    block_policy?: string
    family_size?: number
    correction_status?: string
    minimum_attainable_p?: number | null
    hypothesis_family?: {
      id: string
      family_key: string
      test_universe: Array<{ id: string; label: string; metadata: Record<string, unknown> }>
      monte_carlo: {
        execution_draws: number | null
        minimum_attainable_p: number | null
        target_min_attainable_p: number | null
      }
      correction: { method: string; rationale: string }
    }
    motifs: Record<string, {
      status?: string
      reason?: string | null
      observed?: number
      null_mean?: number
      null_sd?: number
      z_score?: number | null
      standardized_score_status?: string
      standardized_score_reason?: string | null
      one_sided_p?: number | null
      raw_p?: number | null
      adjusted_p?: number | null
      correction?: string
      valid_null_draws?: number
    }>
  }
  receiver_choice_gof?: {
    status: string
    reason?: string
    method: string
    accepted_draws?: number
    distinct_worlds?: number
    family_size: number
    correction_status: string
    scientific_status: string
    interpretation?: string
    metrics: Record<string, {
      status: string
      reason?: string | null
      observed?: number
      null_mean?: number
      null_sd?: number
      standardized_departure?: number | null
      two_sided_p?: number | null
      raw_p?: number | null
      adjusted_p?: number | null
      correction?: string
      valid_null_draws?: number
    }>
    temporal_gof: {
      status: string
      reason: string
      required_model?: string
      current_excitation_baseline?: string
    }
  }
  dialogue_sequences: {
    status: string
    inference_status?: string
    inference_reason?: string
    descriptive_only?: boolean
    hypothesis_family?: {
      id: string
      family_key: string
      test_universe: Array<{ id: string; label: string; metadata: Record<string, unknown> }>
      correction: {
        method: string
        rationale: string
        discovery_flag_policy?: string
        promotion_flag_policy?: string
      }
    }
    episode_eligibility?: {
      eligible_complete_episode_count: number
      development_episode_count: number
      held_out_episode_count: number
      descriptive_fallback_sequence_count: number
      rule: string
    }
    correction_status?: string
    held_out_tests?: Record<string, {
      status: string
      sequence: string[]
      eligible_episode_count: number
      support_episode_count: number
      support: number | null
      occurrence_count: number
      prefix: string[]
      next_act: string
      prefix_opportunity_count: number
      confidence: number | null
      next_act_opportunity_count: number
      next_act_count: number
      next_act_base_rate: number | null
      lift: number | null
      expected_support_episode_count: number
      null_sd: number
      standardized_departure: number | null
      one_sided_p: number
      raw_p: number
      adjusted_p: number
      correction: string
      valid_null_draws: number
      markov_specification?: {
        status: string
        method: string
        expected_support_episode_count?: number | null
        standardized_departure?: number | null
        interpretation: string
      }
    }>
    primary_null?: { method: string; preserves: string[]; changes: string }
    markov_specification?: { method: string; role: string; fit_population: string }
    transitions: Array<{ from: string; to: string; count: number }>
    frequent_patterns: Array<{
      sequence: string[]
      count: number
      development_episode_support_count?: number
      development_eligible_episode_count?: number
      support?: number | null
      selection_population?: string
    }>
    outcome_association?: { status: string; reason: string }
  }
  guardrail: string
}

export type StatisticalSynthesisArtifact = {
  artifact_id: string
  content_hash: string
  generated_at?: string
  validity_report?: ValidityReport
  null_models: {
    status: string
    null?: string
    sampling?: string
    block_policy?: string
    accepted_draws?: number
    attempted_proposals?: number
    rejected_proposals?: number
    distinct_worlds?: number
    duplicate_draws?: number
    exact_oracle?: Record<string, unknown>
    family_size?: number
    correction_status?: string
    minimum_attainable_p?: number | null
    hypothesis_family?: {
      id: string
      family_key: string
      selection_rule: string
      statistic: string
      direction: string
      estimand: string
      null_sampler_version: string
      test_universe: Array<{
        id: string
        label: string
        metadata: Record<string, unknown>
      }>
      monte_carlo: {
        decision_level: number
        requested_p_resolution: number
        family_first_step_threshold: number | null
        target_min_attainable_p: number | null
        requested_draws: number
        execution_draws: number | null
        draw_cap: number
        minimum_attainable_p: number | null
        proposal_cap: number | null
        seed_schedule: number[]
        precision_status: string
        precision_reason?: string | null
      }
      correction: {
        method: string
        rationale: string
      }
    }
    tests?: Array<{
      source_id: string
      target_id: string
      family_member_id?: string
      opportunity_exposure?: number
      event_count?: number
      observed?: number
      null_mean?: number
      null_sd?: number
      z_score?: number | null
      standardized_score_status?: string
      standardized_score_reason?: string | null
      one_sided_p?: number | null
      raw_p?: number | null
      adjusted_p?: number | null
      correction?: string
      status?: string
      reason?: string | null
      valid_null_draws?: number
    }>
    reason?: string
  }
  regularized_group_effects_reply_model?: {
    status: string
    method?: string
    reason?: string
    sample_size?: number
    events?: number
    non_events?: number
    participants?: number
    conversations?: number
    fixed_effects?: Record<string, { log_odds: number; odds_ratio: number }>
    participant_group_offsets?: Record<string, number>
    conversation_group_offsets?: Record<string, number>
    controls?: string[]
    uncertainty?: Record<string, string>
    fit_eligibility?: FitEligibility
  }
  hierarchical_reply_model?: {
    status: string
    reason?: string
    sample_size?: number
    events?: number
    fixed_effects?: Record<string, { log_odds: number; odds_ratio: number }>
    participant_random_intercepts?: Record<string, number>
    conversation_random_intercepts?: Record<string, number>
    controls?: string[]
    uncertainty?: Record<string, string>
  }
  guardrail: string
}

export type ExperimentalDynamicsArtifact = {
  artifact_id: string
  content_hash: string
  generated_at?: string
  validity_report?: ValidityReport
  semantic_information_dynamics: {
    status: string
    reason?: string | null
    representation?: string
    bias_warning?: string
    family_size?: number
    correction_status?: string
    minimum_attainable_p?: number | null
    hypothesis_family?: {
      id: string
      family_key: string
      test_universe: Array<{ id: string; label: string; metadata: Record<string, unknown> }>
      monte_carlo: { execution_draws: number | null; minimum_attainable_p: number | null }
      correction: { method: string; rationale: string }
    }
    transfer_entropy?: Array<{
      source_id: string
      target_id: string
      family_member_id?: string
      complete_transitions?: number
      status?: string
      reason?: string | null
      transfer_entropy_bits?: number
      null_mean?: number
      one_sided_p?: number | null
      raw_p?: number | null
      adjusted_p?: number | null
      correction?: string
      attempted_null_draws?: number
      valid_null_draws?: number
      random_seed?: number
    }>
    partial_information?: Array<{
      left_source_id: string
      right_source_id: string
      target_id: string
      redundancy_bits: number
      unique_left_bits: number
      unique_right_bits: number
      synergy_bits: number
      estimator: string
    }>
  }
  linguistic_affect_dynamics: {
    status: string
    messages: number
    messages_with_nonzero_signal: number | null
    interpretation: string
    monthly_trajectory: Array<Record<string, number | string>>
    valence?: number | null
    arousal?: number | null
    method?: string
    dimensions?: unknown[]
    legacy_label?: string
    redirect?: string
    reason?: string
  }
  guardrail: string
}

export type InteractionDynamicsArtifact = {
  run: {
    id: string
    snapshot_id: string
    status: string
    progress: number
    configuration: Record<string, unknown>
    execution_provenance?: { completed_at?: string | null } | null
  }
  measurements: {
    'retrospective-whole-snapshot-coordination@0.1.0'?: {
      estimate: Array<{
        initiator_id: string
        responder_id: string
        events: number
        raw_reply_similarity: number
        whole_snapshot_baseline_similarity: number
        accommodation_delta: number
        lower: null
        upper: null
        interval_status: 'unavailable'
        interval_reason: string
      }>
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      retrospective: true
      uses_future_data_relative_to_event: true
      baseline_scope: string
      baseline_includes_evaluated_reply: true
      baseline_may_include_post_event_messages: true
    }
    'directional-coordination@0.1.0'?: {
      estimate: Array<{ initiator_id: string; responder_id: string; events: number; accommodation_delta: number; lower: number; upper: number }>
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
    }
    'directional-coordination@0.2.0'?: {
      estimate: Array<{ initiator_id: string; responder_id: string; events: number; accommodation_delta: number; lower: number; upper: number }>
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
    }
    'directional-coordination@0.3.0'?: {
      estimate: Array<{
        initiator_id: string
        responder_id: string
        events: number
        raw_reply_similarity: number
        pre_event_baseline_similarity: number
        accommodation_delta: number
        matched_adjusted_delta: number | null
        matched_events: number
        matching_coverage: number
        matched_control_status: 'available' | 'partial' | 'unavailable'
        matched_control_unavailable_reasons: Record<string, number>
        episode_cluster_count: number
        conversation_cluster_count: number
        lower: number | null
        upper: number | null
        interval_status: 'available' | 'unavailable'
        interval_reason: string | null
        interval_method: string
      }>
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      matching: {
        matched_events: number
        eligible_events: number
        coverage: number
        time_policy: string
        reply_policy: string
        dialogue_act_dependency: Record<string, unknown>
        topic_dependency: Record<string, unknown>
        unavailable_control_reasons: Record<string, number>
      }
      cluster_design: Record<string, unknown>
      sensitivity: Record<string, unknown>
      controls: string[]
      configuration: Record<string, unknown>
    }
    'response-survival@0.1.0'?: {
      estimate: { median_minutes: number | null; survival_curve: Array<{ minutes: number; survival: number; at_risk: number; replies: number; censored: number }> }
      sample_size: number
      numerator: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
    }
    'response-survival@0.2.0'?: {
      estimate: { median_minutes: number | null; survival_curve: Array<{ minutes: number; survival: number; at_risk: number; replies: number; censored: number }> }
      estimand: string
      sample_size: number
      numerator: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      opportunity_set_id: string
    }
    'response-survival@0.3.0'?: {
      estimate: {
        median_minutes: number | null
        survival_curve: Array<{
          minutes: number
          survival: number
          variance: number | null
          lower: number | null
          upper: number | null
          interval_status: 'available' | 'unavailable'
          interval_reason: string | null
          at_risk: number
          events: number
          replies: number
          censored: number
        }>
      }
      estimand: string
      sample_size: number
      numerator: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      opportunity_set_id: string
      censoring: Record<string, unknown>
      population_policy: Record<string, unknown>
      sensitivity: Record<string, unknown>
    }
    'response-survival@0.4.0'?: {
      estimate: {
        median_minutes: number | null
        survival_curve: Array<{
          minutes: number
          survival: number
          variance: number | null
          lower: number | null
          upper: number | null
          interval_status: 'available' | 'unavailable'
          interval_reason: string | null
          at_risk: number
          events: number
          replies: number
          censored: number
        }>
      }
      estimand: string
      sample_size: number
      numerator: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      opportunity_set_id: string
      censoring: Record<string, unknown>
      population_policy: Record<string, unknown>
      sensitivity: Record<string, unknown>
      populations: Record<string, {
        status: 'available' | 'unavailable'
        reason?: string
        selector?: string | null
        selector_version?: string | null
        selected_count?: number
        population_count?: number
        exclusion_count?: number
        denominator: number | null
        numerator: number | null
        missingness: Record<string, number>
        estimate: Record<string, unknown> | null
        uncertainty: Record<string, unknown>
      }>
    }
    'response-survival@0.5.0'?: {
      estimate: {
        median_minutes: number | null
        median_status: 'available' | 'unavailable'
        median_reason: string | null
        survival_curve: Array<{
          minutes: number
          survival: number
          variance: number | null
          lower: number | null
          upper: number | null
          interval_status: 'available' | 'unavailable'
          interval_reason: string | null
          at_risk: number
          events: number
          replies: number
          censored: number
        }>
      }
      estimand: string
      sample_size: number
      numerator: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      opportunity_set_id: string
      censoring: Record<string, unknown>
      population_policy: Record<string, unknown>
      sensitivity: Record<string, unknown>
      populations: Record<string, {
        status: 'available' | 'unavailable'
        reason?: string
        selector?: string | null
        selector_version?: string | null
        selected_count?: number
        population_count?: number
        exclusion_count?: number
        denominator: number | null
        numerator: number | null
        missingness: Record<string, number>
        estimate: Record<string, unknown> | null
        uncertainty: Record<string, unknown>
      }>
    }
    'response-survival@0.6.0'?: {
      estimate: {
        median_minutes: number | null
        median_status: 'available' | 'unavailable'
        median_reason: string | null
        survival_curve: Array<{
          minutes: number
          survival: number
          variance: number | null
          lower: number | null
          upper: number | null
          interval_status: 'available' | 'unavailable'
          interval_reason: string | null
          at_risk: number
          events: number
          replies: number
          censored: number
        }>
      }
      estimand: string
      sample_size: number
      numerator: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      opportunity_set_id: string
      censoring: Record<string, unknown>
      population_policy: Record<string, unknown>
      sensitivity: {
        clustered_episode_or_conversation_bootstrap: {
          status: 'available' | 'unavailable'
          reason: string | null
          method: 'episode_cluster_bootstrap_percentile'
          confidence_level: number
          cluster_design: {
            segmentation_run_id: string
            segmentation_fingerprint: string
            unit: string
            conversation_count: number
            episode_cluster_count: number
            clustered_sample_size: number
            bootstrap_repetitions: number
            seed: number
            resampling_policy: string
          }
          missingness: {
            eligible_observations_without_episode_membership: number
          }
          interpretation: string
          available_curve_point_count?: number
          unavailable_curve_point_count?: number
          survival_curve: Array<{
            minutes: number
            lower: number | null
            upper: number | null
            interval_status: 'available' | 'unavailable'
            interval_reason: string | null
          }>
          median: {
            status: 'available' | 'unavailable'
            reason: string | null
            lower_minutes: number | null
            upper_minutes: number | null
            attained_draws?: number
            unattained_draws?: number
          }
        }
      }
      populations: Record<string, {
        status: 'available' | 'unavailable'
        reason?: string
        selector?: string | null
        selector_version?: string | null
        selected_count?: number
        population_count?: number
        exclusion_count?: number
        denominator: number | null
        numerator: number | null
        missingness: Record<string, number>
        estimate: Record<string, unknown> | null
        uncertainty: Record<string, unknown>
      }>
    }
    'relational-event-choice@0.1.0'?: {
      estimate: { coefficients?: Record<string, number>; relative_choice_odds?: Record<string, number>; converged?: boolean }
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      causal_status: string
    }
    'relational-event-choice@0.2.0'?: {
      estimate: { coefficients?: Record<string, number>; relative_choice_odds?: Record<string, number>; converged?: boolean }
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      causal_status: string
      opportunity: Record<string, unknown>
    }
    'relational-event-choice@0.3.0'?: {
      status: string
      method: string
      estimate: { coefficients?: Record<string, number>; relative_choice_odds?: Record<string, number>; converged?: boolean }
      sample_size: number
      denominator: number
      uncertainty: Record<string, unknown>
      missingness: Record<string, number>
      controls: string[]
      causal_status: string
      opportunity: Record<string, unknown>
      fit_eligibility: FitEligibility
      measurement_sensitivity?: {
        status: 'available' | 'unavailable'
        reason?: string
        results: Array<{
          specification_id: string
          status: 'available' | 'unavailable' | 'failed'
          metrics: Record<string, number>
          reason: string | null
        }>
        metric_comparisons?: Array<{
          metric: string
          baseline_value: number
          minimum: number
          maximum: number
          max_absolute_delta_from_baseline: number
          materiality_threshold: number | null
          material_change: boolean | null
          materiality_status: string
        }>
        materiality_thresholds: null | Record<string, number>
        interpretation: 'sensitivity_across_alternatives_not_posterior'
        pooling_policy: 'none'
      }
    }
  }
  validity_reports: Record<string, ValidityReport>
  guardrail: string
}

export type Workspace = {
  corpus: Corpus
  messages: MessageItem[]
  selected_message_id: string
  microscope: Microscope
  run: Run | null
  overview: {
    message_count: number
    loaded_message_count?: number
    participant_count: number
    validated_language: boolean
    epistemic_levels: string[]
    snapshot_id: string
    snapshot_manifest_hash: string
  }
}

export type BootstrapResponse = {
  status: 'ready' | 'empty_corpora' | 'corpus_not_found' | 'corpus_empty'
  corpora: Corpus[]
  corpus: Corpus | null
  snapshots: CorpusSnapshotSummary[]
  selected_message_id: string | null
  run: Run | null
  overview: Workspace['overview'] | null
  read_epochs: Record<string, number>
}

export type CorpusParticipantRosterItem = {
  id: string
  display_name: string
  initials: string
  snapshot_message_count: number
  linked_accounts_count: number
  live_claim_count: number
}

export type CorpusParticipantsRosterResponse = {
  corpus_id: string
  snapshot_id: string
  participants: CorpusParticipantRosterItem[]
}

export type ArchiveSearchMode = 'lexical' | 'phrase'

export type ArchiveSearchMatchSpan = {
  start_codepoint: number
  end_codepoint: number
  start_utf16: number
  end_utf16: number
  exact_text: string
  exact_text_hash: string
}

export type ArchiveSearchHit = {
  message_id: string
  revision_id: string
  conversation_id: string
  sender_id: string | null
  sender_name: string
  sender_initials: string
  sender_identity_status: 'resolved' | 'unresolved' | 'service'
  sent_at: string
  text: string
  score: number
  exact_match: boolean
  match_spans: ArchiveSearchMatchSpan[]
}

export type ArchiveSearchBounds = {
  lexical_candidate_cap: number
  phrase_candidate_cap: number
  scan_cap: number | null
}

export type ArchiveSearchFilters = {
  participant_id: string | null
  conversation_id: string | null
  date_from: string | null
  date_to_exclusive: string | null
}

export type ArchiveSearchRequest = {
  query: string
  mode?: ArchiveSearchMode
  limit?: number
  candidate_cap?: number
  participant_id?: string | null
  conversation_id?: string | null
  date_from?: string | null
  date_to_exclusive?: string | null
  snapshot_id?: string | null
  cursor?: string | null
  /** Suggestions while typing: one page, and the server does not store the query. */
  preview?: boolean
}

export type ArchiveSearchResponse = {
  trace_id: string | null
  snapshot_id: string | null
  snapshot_manifest_hash: string | null
  status: 'empty_query' | 'complete' | 'partial' | 'unavailable'
  status_message: string | null
  effective_mode: 'lexical' | 'phrase' | 'substring_fallback'
  strategy: string
  policy_version: string
  normalization_policy: string
  index_status: string
  scan_order: string
  snapshot_message_count: number
  indexed_revision_count: number | null
  scanned_message_count: number | null
  scan_complete: boolean
  candidate_count: number
  lexical_candidate_count: number
  phrase_candidate_count: number
  candidate_set_complete: boolean
  truncation_reasons: string[]
  warnings: string[]
  bounds: ArchiveSearchBounds
  filters: ArchiveSearchFilters
  has_more: boolean
  next_cursor: string | null
  page_size: number
  hits: ArchiveSearchHit[]
}

export type ArchiveSearchFacets = {
  snapshot_id: string
  snapshot_manifest_hash: string
  participants: Array<{ id: string; display_name: string }>
  conversations: Array<{ id: string; title: string; message_count: number }>
  date_bounds: {
    min_sent_at: string | null
    max_sent_at: string | null
  }
}

export type ArchiveSearchTraceSummary = {
  trace_id: string
  corpus_id: string
  snapshot_id: string
  snapshot_identity_status: string
  strategy: string
  query: string
  filters: Record<string, unknown>
  candidate_count: number
  returned_count: number
  coverage: number
  result_refs: Array<Record<string, unknown>>
  created_at: string
}

export type ScopedSourceTurn = {
  message_id: string
  external_id: string
  revision_id: string
  revision_number: number
  revision_kind: string
  conversation_id: string
  sender_id: string | null
  sender_name: string
  sender_initials: string
  sender_identity_status: 'resolved' | 'unresolved' | 'service'
  sent_at: string
  text: string
  text_hash: string
  reply_to_external_id: string | null
  attachments?: MessageAttachmentSummary[]
}

export type ScopedSourceSpan = {
  start_codepoint: number
  end_codepoint: number
  start_utf16: number
  end_utf16: number
  exact_text: string
  exact_text_hash: string
  hash_algorithm: string
  verified: boolean
}

export type ScopedSourceProvenance = {
  fidelity_level: 'stored_normalized_revision'
  normalization_applied: string
  raw_export_verified: boolean
  edited_at: string | null
  source_artifact_id: string | null
  source_artifact_name: string | null
  source_artifact_sha256: string | null
  source_artifact_media_type: string | null
}

export type ScopedSourceLinkReview = {
  id: string
  decision: string
  reviewer: string
  reviewed_at: string
}

export type ScopedSourceProposedLink = {
  relation_id: string
  annotation_id: string | null
  relation_type: string
  scoring_method: string
  confidence: number
  status: string
  review_scope?: 'single_link' | 'shared_candidate_set' | 'none'
  reviewable?: boolean
  target: ScopedSourceTurn
  reviews: ScopedSourceLinkReview[]
}

export type ScopedSource = {
  corpus_id: string
  snapshot_id: string
  snapshot_manifest_hash: string
  is_latest_snapshot: boolean
  latest_snapshot_id: string
  newer_revision_exists: boolean
  conversation_id: string
  conversation_title: string
  conversation_platform: string
  anchor: ScopedSourceTurn
  selected_span: ScopedSourceSpan | null
  reply_target_status: 'resolved_in_snapshot' | 'missing_in_snapshot' | 'not_applicable'
  reply_target_external_id: string | null
  reply_target: ScopedSourceTurn | null
  neighbors_before: ScopedSourceTurn[]
  neighbors_after: ScopedSourceTurn[]
  provenance: ScopedSourceProvenance
  proposed_links: ScopedSourceProposedLink[]
}

export type AnnotationSet = {
  id: string
  corpus_id: string
  snapshot_id: string
  name: string
  language: string
  codebook_key: string
  codebook_version: string
  codebook_artifact_hash: string
  status: string
  target_size: number
  sampling_spec: Record<string, unknown>
  manifest_hash: string | null
  frozen_at: string | null
  created_at: string
}

export type AnnotationSetStatistics = {
  annotation_set_id: string
  name: string
  status: string
  target_size: number
  total_units: number
  status_counts: Record<string, number>
  split_counts: Record<string, number>
  difficult_units: number
  confirmed_units: number
  coverage_by_kind: Record<string, number>
  task_completion?: Record<string, { completed: number; required: number }>
  double_annotation: {
    required: number
    completed: number
    fraction: number
  }
  agreement: {
    comparable_unit_kinds: number
    exact: number
    raw_rate: number | null
    by_task?: Record<string, { comparable: number; exact: number; raw_rate: number | null }>
    stage?: string
  }
  freeze_ready: boolean
  manifest_hash: string | null
  judgment_protocol?: string
}

export type UnitAnnotation = {
  id: string
  kind: string
  value: Record<string, unknown>
  evidence: Array<Record<string, unknown>>
  role: string
  superseded_by: string | null
  review: {
    decision: string
    reviewer: string
    reviewed_at: string
  } | null
}

export type AnnotationUnit = {
  id: string
  ordinal: number
  object_type: string
  object_id: string
  revision_id: string
  group_id: string
  split: 'pending' | 'train' | 'development' | 'test'
  strata: Record<string, unknown>
  status: string
  sender_id: string | null
  sent_at: string
  text: string
  text_hash: string
  annotations: UnitAnnotation[]
  judgment_progress?: Record<string, { completed: number; required: number }>
}

export type GoldTaskJudgment = {
  id: string
  task: string
  slot: 'A' | 'B' | 'FINAL'
  stage: 'independent' | 'adjudicated'
  status: 'PRESENT' | 'ABSENT' | 'ABSTAIN' | 'NOT_ANNOTATED'
  annotator: string | null
  submitted_at: string | null
  annotations: Array<{
    id: string
    kind: string
    value: Record<string, unknown>
    evidence: Array<Record<string, unknown>>
    status: string
  }>
}

export type JudgmentAnnotationDraft = {
  draft_id: number
  kind: string
  value: Record<string, unknown>
  spans: Array<{ start_codepoint: number; end_codepoint: number }>
}

export type AnnotationUnitContext = {
  unit_id: string
  annotation_set_id: string
  split: 'train' | 'development' | 'test'
  strata: Record<string, unknown>
  slot: 'A' | 'B' | 'FINAL'
  blind: boolean
  anchor_message_id: string
  anchor_conversation_id: string
  anchor_revision_id: string
  episode_id: string | null
  episode_size: number
  context_policy: Record<string, unknown>
  messages: Array<{
    message_id: string
    sender_id: string | null
    sender_name: string
    sent_at: string
    text: string
    context_role: 'reply_target' | 'previous' | 'anchor' | 'next'
    labelable: boolean
  }>
  judgments: GoldTaskJudgment[]
}

export type ObservatoryFinding = {
  id: string
  dimension: string
  claim: string
  epistemic_level: string
  causal_status: string
  supporting_evidence: Array<{ object_type: string; object_id: string }>
  alternative_explanations: string[]
}

export type SemanticThemeChange = {
  month: string
  direction: 'increase' | 'decrease'
  previous_share: number
  share: number
  share_delta: number
  robust_score: number
  persistence_months: number
}

export type SemanticTheme = {
  theme_id: number
  label: string
  terms: string[]
  episodes: number
  messages: number
  trajectory: Array<{ month: string; messages: number; share: number }>
  change_points: SemanticThemeChange[]
  top_participants: Array<{
    participant_id: string
    participant: string
    messages: number
    share: number
  }>
  representative_message_ids: string[]
}

export type DiscoveryOnlyHypothesisFamily = {
  id: string
  family_key: string
  test_universe: Array<{ id: string; label: string; metadata: Record<string, unknown> }>
  correction: {
    method: string
    rationale: string
    discovery_flag_policy?: string
    promotion_flag_policy?: string
  }
}

export type ParticipantIdentityProfile = {
  participant_id: string
  corpus_id: string
  display_name: string
  message_count: number
  identities: Array<{
    platform: string
    source_namespace: string
    external_id: string
    display_name: string
  }>
  observed_names: Array<{ name: string; messages: number }>
  identity_basis: Array<{ basis: string; messages: number }>
  roster_aliases: Array<{
    external_id: string
    alias: string
    evidence_message_ids: string[]
  }>
  status: string
  guardrail: string
}

export type EpisodeMicroscope = {
  analysis_version: string
  status: string
  corpus_id: string
  snapshot_id: string
  window: {
    episode_id: string
    episode_title: string
    window_index: number
    message_limit: number
    selected_message_id: string
    message_count: number
    start_at: string | null
    end_at: string | null
  }
  messages: Array<{
    message_id: string
    external_id: string
    sender_id: string | null
    sender: string
    sent_at: string
    text: string
    reply_to_external_id: string | null
    selected: boolean
    ordinal: number
    dialogue_acts: string[]
    propositions: EpisodeProposition[]
    grounding: Array<EpisodeGrounding>
  }>
  propositions: EpisodeProposition[]
  stance_edges: Array<{
    source_message_id: string
    holder_id: string | null
    holder: string
    target_message_id: string
    target_proposition_id: string | null
    target_text: string | null
    position: 'SUPPORT' | 'OPPOSE' | 'ABSTAIN'
    resolution_status: string
    alternatives: Array<{ proposition_id: string; text: string }>
    confidence: number | null
    evidence: { object_type: string; object_id: string; exact_text: string }
  }>
  grounding_events: EpisodeGrounding[]
  agreement_structure: {
    support: number
    oppose: number
    abstain: number
    participant_positions: Array<{
      participant_id: string | null
      participant: string
      support: number
      oppose: number
      abstain: number
    }>
  }
  guardrail: string
}

export type EpisodeProposition = {
  proposition_id: string
  message_id: string
  holder_id: string | null
  holder: string
  text: string
  type: string
  evidence: {
    object_type: string
    object_id: string
    revision_id: string
    start_codepoint: number
    end_codepoint: number
    exact_text: string
  }
  status: string
}

export type EpisodeGrounding = {
  label: string
  holder_id: string | null
  message_id: string
  evidence: {
    object_type: string
    object_id: string
    revision_id: string
    start_codepoint: number
    end_codepoint: number
    exact_text: string
  }
}

export type ObservatoryOverview = {
  artifact_id: string
  content_hash: string
  run_id: string
  schema: string
  analysis_version: string
  corpus: {
    id: string
    name: string
    language: string
    privacy_policy: string
  }
  snapshot: {
    id: string
    manifest_hash: string
    message_count: number
    created_at: string
  }
  dimensions: {
    source: Record<string, unknown>
    temporal: {
      monthly_activity: Array<{ month: string; messages: number }>
      busiest_month: { month: string; messages: number } | null
      hypothesis_family?: DiscoveryOnlyHypothesisFamily
      inference_status?: string
      inference_reason?: string
      descriptive_only?: boolean
      change_points: Array<{
        month: string
        previous_messages: number
        messages: number
        robust_score: number
        direction: string
      }>
      change_method: string
      partial_month_warning: boolean
    }
    participation: {
      normalized_entropy: number
      gini: number
      top_1_share: number
      top_10_share: number
      top_participants: Array<{
        participant_id: string
        participant: string
        messages: number
        share: number
      }>
      interpretation_guardrail: string
    }
    reply_structure: Record<string, unknown>
    network: {
      participants: number
      directed_dyads: number
      interaction_communities: Array<{
        community_id: number
        size: number
        members: string[]
      }>
      top_nodes: Array<{
        participant_id: string
        participant: string
        pagerank: number
        betweenness: number
        degree: number
        messages: number
        replies_sent: number
        replies_received: number
      }>
      interpretation_guardrail: string
    }
    lexical_evolution: {
      method: string
      themes: Array<{
        theme_id: number
        terms: string[]
        document_frequency: number
      }>
      guardrail: string
    }
    semantic_themes?: {
      method: string
      status: string
      unit: string
      structural_episode_count: number
      window_message_limit: number
      episode_count: number
      cluster_count: number
      silhouette: number | null
      separation_quality: 'high' | 'moderate' | 'low' | 'unavailable'
      quality_note: string
      explained_variance: number | null
      term_hypothesis_family?: DiscoveryOnlyHypothesisFamily
      term_inference_status?: string
      term_inference_reason?: string
      change_hypothesis_family?: DiscoveryOnlyHypothesisFamily
      change_inference_status?: string
      change_inference_reason?: string
      descriptive_only?: boolean
      themes: SemanticTheme[]
      change_events: Array<SemanticThemeChange & {
        theme_id: number
        theme_label: string
        representative_message_id: string | null
      }>
      guardrail: string
    }
    health_primitives: Record<string, unknown>
    data_quality: Record<string, unknown>
  }
  findings: ObservatoryFinding[]
  measurement_result_ids: Record<string, string>
  epistemic_status: string
  generated_at: string
}

export type CorpusDateSlicePreview = {
  corpus_id: string
  snapshot_id: string
  total_snapshot_messages: number
  archive_min_sent_at: string | null
  archive_max_sent_at: string | null
  date_from: string | null
  date_to_exclusive: string | null
  matched_messages: number
  small_n_limit: number
  within_small_n_limit: boolean
}

export type CorpusDateSliceCreated = {
  corpus_id: string
  corpus_name: string
  snapshot_id: string
  manifest_hash: string
  message_count: number
  participant_count: number
  source_corpus_id: string
  source_snapshot_id: string
  date_from: string | null
  date_to_exclusive: string | null
}

export type AnalysisPreflight = {
  execution_class: 'STREAMING' | 'MATRIX' | 'SMALL-N RESEARCH'
  allowed: boolean
  refusal_reason: string | null
  snapshot_id: string
  snapshot_manifest_hash: string
  estimated_input: {
    units: number
    unit: string
    messages: number | null
    snapshot_messages: number
    text_codepoints: number
    text_bytes_upper_bound: number
    basis: string
  }
  estimated_output: {
    rows: number
    rows_per_input_assumption: number
    input_unit: string
    rows_per_message_assumption: number | null
    bytes: number
    bytes_per_row_assumption: number
    basis: string
  }
  peak_memory_strategy: string
  configured_resource_caps: Record<string, number>
  bounded_state: Record<string, number>
  benchmark_status: string
}

export type RecoveryLabTemplate = {
  id: string
  engine: string
  scenario_version: string
  conditions: string[]
  dgp_parameters: Record<string, unknown>
  observation_process: Record<string, unknown>
  estimator_configuration: Record<string, unknown>
  truth: Record<string, unknown>
  repetitions: number
  development_seed_schedule: number[]
  held_out_seed_schedule_hash: string
  held_out_seed_values_exposed: false
  template_manifest_hash?: string
  engine_reference_grid?: string[]
}

export type RecoveryThresholdSpec = {
  operator: '<=' | '>='
  value: number
}

export type RecoveryReport = {
  id: string
  corpus_id: string
  snapshot_id: string
  analysis_run_id: string
  report_kind: 'simulation_result' | 'recovery_contract' | 'held_out_manifest_evaluation'
  report_version: string
  engine: string
  manifest_role: 'DEVELOPMENT' | 'HELD_OUT_EVALUATION'
  simulation_run_ids: string[]
  source_report_ids: string[]
  metrics: Record<string, unknown>
  eligibility_observations: Record<string, unknown>
  recovery_tolerances: Record<string, RecoveryThresholdSpec>
  sample_eligibility_rules: Record<string, RecoveryThresholdSpec>
  contract_evaluation: Record<string, unknown>
  evidence_status: string
  interpretation_scope: Record<string, unknown>
  content_hash: string
  scenarios: Array<{
    id: string
    scenario_key: string
    scenario_version: string
    engine: string
    manifest_role: 'DEVELOPMENT' | 'HELD_OUT_EVALUATION'
    conditions: string[]
    dgp_parameters: Record<string, unknown>
    observation_process: Record<string, unknown>
    seed_schedule: number[]
    seed_schedule_hash: string
    repetitions: number
    estimator_configuration: Record<string, unknown>
    truth: Record<string, unknown>
    content_hash: string
    simulation_run_id: string
    simulation_run_hash: string
    computational_cost: Record<string, unknown>
    result_summary: {
      aggregate_metrics: Record<string, unknown>
      scope: Record<string, unknown>
      repetition_outcomes: Array<Record<string, unknown>>
    }
  }>
  created_at: string
}

export type SpecificationFamily = {
  id: string
  corpus_id: string
  snapshot_id: string
  population_manifest_id: string
  source_family_id: string | null
  family_key: string
  family_version: string
  manifest_role: 'DEVELOPMENT' | 'CHALLENGE' | 'FROZEN_EVALUATION'
  estimand: string
  budget: number
  dimensions: Record<string, unknown>
  members: Array<{
    member_id: string
    status: 'bound' | 'unavailable'
    specification: Record<string, unknown>
    effect_scale?: string | null
    effect_group?: string
    reason?: string | null
    analysis_run_id?: string
    run_identity_hash?: string
    requested_run_identity_hash?: string
    negative_control?: Record<string, unknown> | null
  }>
  selection_policy: Record<string, unknown>
  dependence_policy: Record<string, unknown>
  negative_control_policy: Record<string, unknown>
  population_hash: string
  content_hash: string
  evaluation: null | {
    id: string
    analysis_run_id: string
    evaluation_version: string
    member_results: Array<Record<string, unknown>>
    summary: {
      family_member_denominator: number
      status_counts: Record<string, number>
      effect_range_and_sign: Record<string, unknown>
      failed_member_ids: string[]
      unavailable_member_ids: string[]
      independent_replications_claimed: false
      winner_selected: false
      placebo_diagnostics: Array<Record<string, unknown>>
    }
    content_hash: string
  }
}

export type InterpretationLens =
  | 'intellectual'
  | 'social'
  | 'relational'
  | 'cultural'
  | 'personal'
  | 'historical'

export type ConsumedDependencyRef = {
  dependency_type: string
  dependency_key: string
  version_hash: string
}

export type EvidenceSetItem = {
  role: 'support' | 'exception' | 'context' | 'absent_search'
  message_id: string | null
  revision_id: string | null
  external_id: string | null
  conversation_id: string | null
  sender_id: string | null
  sender_name: string | null
  sent_at: string | null
  start_codepoint: number | null
  end_codepoint: number | null
  start_utf16: number | null
  end_utf16: number | null
  exact_text: string
  exact_text_hash: string
  note: string
}

export type EvidenceSetRead = {
  id: string
  corpus_id: string
  snapshot_id: string
  snapshot_manifest_hash: string
  title: string
  selection_provenance: Record<string, unknown>
  items: EvidenceSetItem[]
  consumed_dependencies: ConsumedDependencyRef[]
  content_hash: string
  created_at: string
}

export type DecisiveStratum = {
  period: 'before' | 'after'
  stratum_key: string
  label: string
  unresolved: number
  eligible: number
  max_rate_swing_pp: number
  evidence_message_ids: string[]
}

export type MissingnessBounds = {
  before_lower: string
  before_upper: string
  after_lower: string
  after_upper: string
  before_lower_pp: number
  before_upper_pp: number
  after_lower_pp: number
  after_upper_pp: number
  diff_lower: string
  diff_upper: string
  diff_lower_pp: number
  diff_upper_pp: number
  crosses_zero: boolean
  direction_ambiguous: boolean
  decisive_unresolved_count: number
  decisive_strata: DecisiveStratum[]
}

export type KitagawaStratumDetail = {
  stratum_key: string
  label: string
  eligible_before: number
  confirmed_before: number
  unresolved_before: number
  eligible_after: number
  confirmed_after: number
  unresolved_after: number
  rate_before: string
  rate_after: string
  rate_before_pp: number
  rate_after_pp: number
  rate_diff_pp: number
  weight_before_pp: number
  weight_after_pp: number
  within_contribution_pp: number
  composition_contribution_pp: number
}

export type KitagawaDecomposition = {
  status: 'available' | 'unavailable'
  reason: string | null
  common_strata: KitagawaStratumDetail[]
  dropped_before_strata: string[]
  dropped_after_strata: string[]
  common_support_share_before?: string
  common_support_share_after?: string
  common_support_share_before_pp?: number
  common_support_share_after_pp?: number
  pooled_before_common?: string | null
  pooled_after_common?: string | null
  pooled_before_common_pp?: number | null
  pooled_after_common_pp?: number | null
  within_context_change: string | null
  composition_change: string | null
  total_common_change: string | null
  within_context_change_pp: number | null
  composition_change_pp: number | null
  total_common_change_pp: number | null
  direction_reversal?: boolean
}

export type ComparisonComputedResult = {
  status: 'available' | 'unavailable'
  reason: string | null
  pooled_before: string | null
  pooled_after: string | null
  total_change: string | null
  pooled_before_pp?: number | null
  pooled_after_pp?: number | null
  total_change_pp?: number | null
  totals?: {
    before: { eligible: number; confirmed: number; unresolved: number }
    after: { eligible: number; confirmed: number; unresolved: number }
  }
  missingness_bounds: MissingnessBounds | null
  kitagawa_decomposition: KitagawaDecomposition
}

export type ComparisonArtifactRead = {
  id: string
  corpus_id: string
  snapshot_id: string
  evidence_set_id: string | null
  question: string
  comparison_kind: 'period_rates' | 'contextual_slices' | 'pair_baseline'
  unit: string
  slices: {
    before_label: string
    after_label: string
    before_strata: Array<Record<string, unknown>>
    after_strata: Array<Record<string, unknown>>
  }
  computed_result: ComparisonComputedResult
  limitations: string[]
  consumed_dependencies: ConsumedDependencyRef[]
  content_hash: string
  created_at: string
}

export type InterpretationRevisionRead = {
  id: string
  corpus_id: string
  snapshot_id: string
  interpretation_key: string
  version: number
  predecessor_id: string | null
  evidence_set_id: string
  comparison_id: string | null
  lens: InterpretationLens
  subject_type: 'group' | 'participant' | 'pair' | 'idea'
  subject_id: string | null
  claim: string
  scope_statement: string
  alternative_explanation: string
  next_question: string
  status:
    | 'accepted'
    | 'pending_review'
    | 'narrowed'
    | 'superseded'
    | 'rejected'
    | 'insufficient_evidence'
  producer_kind: 'human' | 'deterministic'
  reviewer: string
  consumed_dependencies: ConsumedDependencyRef[]
  content_hash: string
  created_at: string
}

export type InterpretationChallengeRead = {
  id: string
  corpus_id: string
  interpretation_revision_id: string
  outcome: 'support' | 'narrower_wording' | 'changed_interpretation' | 'insufficient_evidence'
  contrary_evidence_set_id: string | null
  rationale: string
  next_question: string
  reviewer: string
  resulting_revision_id: string | null
  content_hash: string
  created_at: string
}

export type InterpretationHistoryEntry = {
  id: string
  version: number
  status: string
  claim: string
  reviewer: string
  created_at: string
}

export type SharedPlacementSummary = {
  placement_id: string
  view_type: 'group' | 'participant' | 'pair' | 'idea'
  subject_id: string | null
  lens: InterpretationLens
  live_status: 'current' | 'pending_review'
}

export type LiveClaimItem = {
  placement_id: string
  interpretation_key: string
  view_type: 'group' | 'participant' | 'pair' | 'idea'
  subject_id: string | null
  lens: InterpretationLens
  live_status: 'current' | 'pending_review'
  invalidation_reason: string | null
  invalidated_by_event_id: string | null
  pending_invalidation_event_ids?: string[]
  updated_at: string
  shared_placements: SharedPlacementSummary[]
  revision: InterpretationRevisionRead
  evidence_set: EvidenceSetRead | null
  comparison: ComparisonArtifactRead | null
  challenges: InterpretationChallengeRead[]
  revision_history: InterpretationHistoryEntry[]
}

export type LiveClaimsResponse = {
  corpus_id: string
  view_type: string | null
  subject_id: string | null
  lens: InterpretationLens | null
  available_lenses: InterpretationLens[]
  lens_counts?: Record<string, number>
  all_lenses: InterpretationLens[]
  participants: Array<{
    id: string
    display_name: string
    initials: string
  }>
  items: LiveClaimItem[]
}

export type SavedInvestigationLiveState = {
  latest_revision_id: string
  latest_version: number
  superseded_in_live: boolean
  pending_review_in_live: boolean
  live_statuses: Array<'current' | 'pending_review'>
  live_invalidation_reasons: string[]
}

export type SavedInvestigationPinnedRevision = {
  revision: InterpretationRevisionRead
  evidence_set: EvidenceSetRead | null
  comparison: ComparisonArtifactRead | null
  challenges: InterpretationChallengeRead[]
  revision_history: InterpretationHistoryEntry[]
  live_state: SavedInvestigationLiveState
}

export type SavedInvestigationSummary = {
  id: string
  corpus_id: string
  title: string
  question: string
  scope: Record<string, unknown>
  notes: string
  pinned_snapshot_id: string
  pinned_snapshot_manifest_hash: string | null
  latest_snapshot_id: string | null
  newer_snapshot_available: boolean
  live_claim_status_changed: boolean
  pinned_revisions_count?: number
  pinned_evidence_sets_count?: number
  pinned_comparisons_count?: number
  pinned_revisions?: SavedInvestigationPinnedRevision[]
  pinned_evidence_sets?: EvidenceSetRead[]
  pinned_comparisons?: ComparisonArtifactRead[]
  content_hash?: string
  created_at: string
}

export type SavedInvestigationRead = {
  id: string
  corpus_id: string
  title: string
  question: string
  scope: Record<string, unknown>
  notes: string
  pinned_snapshot_id: string
  pinned_snapshot_manifest_hash: string
  latest_snapshot_id: string | null
  newer_snapshot_available: boolean
  live_claim_status_changed: boolean
  pinned_revisions: SavedInvestigationPinnedRevision[]
  pinned_evidence_sets: EvidenceSetRead[]
  pinned_comparisons: ComparisonArtifactRead[]
  content_hash: string
  created_at: string
}

export type SourceAnchorRef = {
  corpus_id: string
  snapshot_id: string
  message_id: string
  revision_id: string
}

export type DebateCategory =
  | 'fact'
  | 'definition'
  | 'evidence_standard'
  | 'value'
  | 'practical_tradeoff'

export type ContinuingThreadSummary = {
  id: string
  corpus_id: string
  snapshot_id: string
  thread_key: string
  version: number
  title: string
  topic_summary: string
  debate_category: DebateCategory | null
  status: string
  turn_count: number
  episode_count: number
  branch_count: number
  link_count: number
  provisional_link_count: number
  max_gap_hours: number
  has_long_gap: boolean
  content_hash: string
  created_at: string
}

export type ContinuingThreadTurn = {
  membership_id: string
  message_id: string
  revision_id: string
  external_id: string
  conversation_id: string
  sender_id: string | null
  sender_name: string
  sender_identity_status: 'resolved' | 'unresolved'
  sent_at: string
  text: string
  text_hash: string
  episode_index: number
  position_in_thread: number
  transition_kind: string
  branch_label: string
  membership_status: 'primary' | 'plausible_alternative'
  attribution_note: string
  also_in_threads: Array<{
    thread_id: string
    thread_key: string
    title: string
    version: number
    membership_status: 'primary' | 'plausible_alternative'
    branch_label: string
  }>
  source_anchor: SourceAnchorRef
}

export type ContinuingThreadEpisode = {
  episode_index: number
  started_at: string
  ended_at: string
  turn_count: number
  gap_hours_since_previous: number | null
  is_long_gap: boolean
  turns: ContinuingThreadTurn[]
}

export type ContinuingThreadLinkRead = {
  id: string
  source_message_id: string
  source_revision_id: string
  target_message_id: string
  target_revision_id: string
  link_kind: string
  evidence_rationale: string
  time_gap_hours: number | null
  provenance: Record<string, unknown>
  review_status: 'provisional' | 'accepted' | 'rejected'
  reviewer: string | null
  reviewed_at: string | null
  review_note: string
}

export type ContinuingThreadDetail = {
  id: string
  corpus_id: string
  snapshot_id: string
  thread_key: string
  version: number
  latest_version: number
  predecessor_id: string | null
  title: string
  topic_summary: string
  debate_category: DebateCategory | null
  status: string
  reviewer: string
  membership_hash: string
  content_hash: string
  created_at: string
  first_observed_at: string | null
  archive_earliest_at: string | null
  archive_latest_at: string | null
  archive_bound_note: string
  separated_evidence_counts: {
    attention_turns: number
    formulations: number
    objections: number
    distinctions: number
    qualifications: number
    revisions: number
    repetitions: number
    reuses_without_endorsement: number
    endorsements: number
    unresolved_branches: number
  }
  episodes: ContinuingThreadEpisode[]
  branches: Array<{
    branch_label: string
    turn_count: number
    has_unresolved: boolean
    status: 'active' | 'unresolved'
    first_seen_at: string
    last_seen_at: string
  }>
  turns: ContinuingThreadTurn[]
  links: ContinuingThreadLinkRead[]
  participant_contributions: Array<{
    participant_id: string
    display_name: string
    initials: string
    total_turns: number
    roles: Record<string, number>
  }>
  versions: Array<{
    id: string
    version: number
    reviewer: string
    content_hash: string
    created_at: string
  }>
  live_claims: LiveClaimsResponse
}

export type RelationshipParticipantBadge = {
  id: string
  display_name: string
  initials: string
  linked_accounts_count?: number
}

export type RelationshipPairSummary = {
  pair_key: string
  participant_a: RelationshipParticipantBadge
  participant_b: RelationshipParticipantBadge
  a_to_b_replies: number
  b_to_a_replies: number
  total_directed_replies: number
  live_claim_count: number
}

export type RelationshipPairsResponse = {
  corpus_id: string
  snapshot_id: string
  participants: RelationshipParticipantBadge[]
  pairs: RelationshipPairSummary[]
}

export type RelationshipAlignmentEpisode = {
  origin: 'discourse_relation' | 'continuing_thread'
  thread_key?: string
  thread_title?: string
  relation_type: string
  status: string
  speaker_id: string
  speaker_name: string
  target_speaker_id: string
  target_speaker_name: string
  message_id: string
  revision_id: string
  sent_at: string
  excerpt: string
  source_anchor: SourceAnchorRef
}

export type RelationshipPairAtlas = {
  corpus_id: string
  snapshot_id: string
  pair_key: string
  topic_thread_key: string | null
  topic_thread_title: string | null
  available_topics: Array<{
    thread_key: string
    title: string
    version: number
    debate_category: DebateCategory | null
  }>
  participant_a: RelationshipParticipantBadge
  participant_b: RelationshipParticipantBadge
  interaction_status: 'observed' | 'sparse' | 'none'
  availability_note: string
  engagement: {
    total_directed_replies: number
    a_to_b_replies: number
    b_to_a_replies: number
    a_initiations: number
    b_initiations: number
    sustained_exchange_count: number
    median_a_to_b_latency_seconds: number | null
    median_b_to_a_latency_seconds: number | null
    substantive_turn_count: number
    substantive_turn_share: number | null
    episodes: Array<{
      anchor_message_id: string
      anchor_revision_id: string
      started_at: string
      ended_at: string
      initiator_id: string | null
      initiator_name: string
      turn_count: number
      is_sustained: boolean
      excerpt: string
      source_anchor: SourceAnchorRef
    }>
  }
  expressed_alignment: {
    status: 'observed' | 'unavailable'
    note: string
    agreeing_count: number
    disagreeing_count: number
    uncertain_or_repair_count: number
    agreeing_episodes: RelationshipAlignmentEpisode[]
    disagreeing_episodes: RelationshipAlignmentEpisode[]
    uncertain_or_repair_episodes: RelationshipAlignmentEpisode[]
  }
  baseline: {
    scope_snapshot_id: string
    a_total_messages: number
    a_total_explicit_replies: number
    a_full_snapshot_to_b_replies: number
    a_share_directed_to_b: number | null
    b_total_messages: number
    b_total_explicit_replies: number
    b_full_snapshot_to_a_replies: number
    b_share_directed_to_a: number | null
    pair_baseline_comparisons: ComparisonArtifactRead[]
  }
  triad_episodes: Array<{
    third_participant_id: string
    third_participant_name: string
    direction: 'third_replied_to_pair' | 'pair_replied_to_third'
    message_id: string
    revision_id: string
    target_message_id: string
    target_sender_name: string
    sent_at: string
    excerpt: string
    source_anchor: SourceAnchorRef
  }>
  live_claims: LiveClaimsResponse
}

export type SavedInvestigationDiffClaim = {
  interpretation_key: string
  pinned_revision_id: string
  pinned_version: number
  pinned_snapshot_id: string
  pinned_claim: string
  latest_revision_id: string
  latest_version: number
  latest_snapshot_id: string
  latest_claim: string
  latest_status: string
  change_status:
    | 'unchanged'
    | 'strengthened'
    | 'weakened'
    | 'superseded'
    | 'invalidated_pending_review'
    | 'snapshot_expanded'
  cause_category: 'none' | 'human_review' | 'new_snapshot' | 'both'
  explanation: string
  invalidation_event_id: string | null
  later_challenge_count: number
  later_challenge_outcomes: string[]
  edited_anchor_message_ids: string[]
  missing_anchor_message_ids: string[]
  ready_for_target_snapshot: boolean
}

export type SavedInvestigationDiff = {
  investigation_id: string
  corpus_id: string
  title: string
  pinned_snapshot_id: string
  pinned_snapshot_message_count: number
  target_snapshot_id: string
  target_snapshot_message_count: number
  snapshot_changed: boolean
  message_count_delta: number
  new_message_delta: number
  has_changes: boolean
  counts_by_change: Record<string, number>
  claims: SavedInvestigationDiffClaim[]
}

export type SavedInvestigationRefreshResponse = {
  refreshed_investigation: SavedInvestigationRead
  original_investigation_id: string
  diff: SavedInvestigationDiff
}

export type PortraitTurnCard = {
  message_id: string
  revision_id: string
  conversation_id: string
  conversation_title: string
  sender_id: string | null
  sender_name: string
  sender_identity_status: 'resolved' | 'unresolved'
  sent_at: string | null
  char_count: number
  is_question: boolean
  reply_count: number
  excerpt: string
  role_note: string | null
  source_anchor: SourceAnchorRef
}

export type PortraitExpressedAlignment = {
  available: boolean
  agreeing_count: number
  disagreeing_count: number
  uncertain_or_repair_count: number
  total_classified: number
  unavailable_reason: string | null
}

export type PortraitComparisonBlock = {
  result: ComparisonComputedResult
  limitations: string[]
}

export type GroupDiscoveryLead = {
  lead_id: string
  lens: InterpretationLens
  title: string
  summary: string
  why_worth_checking: string
  target_view: 'group' | 'participant' | 'pair' | 'idea' | 'source'
  target_subject_id: string | null
  source_anchor: SourceAnchorRef | null
}

export type ReplyActivityState =
  | 'answered'
  | 'unanswered'
  | 'outcome_unknown'
  | 'unresolved_sender'

export type ReplyActivityDay = Record<ReplyActivityState, number> & {
  date: string
  first_message_id: string
}

export type ReplyActivity = {
  day_basis: 'stored_sent_at_utc'
  days: ReplyActivityDay[]
  message_outcomes: Array<{ message_id: string; state: ReplyActivityState }> | null
  /** Words that each conversation uses more often than the others; null without message detail. */
  talk_words?: Array<{ first_message_id: string; words: string[] }> | null
}

export type GroupPortraitResponse = {
  corpus_id: string
  snapshot_id: string
  snapshot_manifest_hash: string
  archive_min_sent_at: string | null
  archive_max_sent_at: string | null
  coverage: {
    total_messages: number
    resolved_sender_messages: number
    unresolved_sender_messages: number
    resolved_participants_count: number
    total_corpus_participants_count: number
    conversations_count: number
    explicit_replies_in_snapshot: number
    missing_reply_targets_count: number
    question_messages_count: number
    right_censored_messages_count: number
    censor_window_hours: number
    continuing_threads_count: number
    live_group_claims_count: number
    archive_bounded_note: string
    unresolved_excluded_note: string
  }
  period_comparison: {
    available: boolean
    unavailable_reason: string | null
    split_at: string | null
    split_strategy: 'explicit' | 'midpoint_messages' | 'unavailable'
    outcome_definition: string
    all_participants: PortraitComparisonBlock | null
    continuing_participants: {
      available: boolean
      unavailable_reason: string | null
      result: ComparisonComputedResult | null
      limitations: string[]
    } | null
    continuing_participants_count: number
    before_only_participants_count: number
    after_only_participants_count: number
    reversals_or_notes: string[]
  }
  reply_activity?: ReplyActivity
  attention_and_roles: {
    participants: Array<{
      participant_id: string
      display_name: string
      initials: string
      linked_accounts_count?: number
      messages_sent: number
      questions_asked: number
      replies_sent: number
      replies_received: number
      distinct_partners: number
      threads_participated_in: number
      incoming_reply_rate_confirmed: number | null
      incoming_reply_rate_upper_bound: number | null
      messages_with_reply: number
      unresolved_outcome_messages: number
    }>
    total_active_resolved_participants: number
    unresolved_sender_messages_excluded: number
  }
  cultural_and_social_entries: {
    first_observed_welcomes: Array<{
      participant_id: string
      participant_name: string
      archive_bounded_first_observed: boolean
      replies_count: number
      opening_turn: PortraitTurnCard
      first_reply_turn: PortraitTurnCard
    }>
    /** Absent in portraits cached before newcomers were counted. */
    newcomers_without_reply?: Array<{
      participant_id: string
      participant_name: string
      first_message_at: string
      messages_in_first_7_days: number
      opening_turn: PortraitTurnCard
    }>
    newcomers_total?: number
    newcomers_answered_within_24h?: number
    newcomers_outcome_unknown?: number
    joint_multi_person_exchanges: Array<{
      anchor_message_id: string
      anchor_revision_id: string
      conversation_id: string
      conversation_title: string
      distinct_participants_count: number
      participant_names: string[]
      turn_count: number
      started_at: string | null
      ended_at: string | null
      excerpt: string
      counted_as_single_joint_event: boolean
      source_anchor: SourceAnchorRef
    }>
    unanswered_questions: PortraitTurnCard[]
  }
  continuing_threads_preview: ContinuingThreadSummary[]
  active_pairs_preview: RelationshipPairSummary[]
  discovery_leads: GroupDiscoveryLead[]
  lead_lens_counts?: Record<string, number>
  live_claims: LiveClaimsResponse
}

export type ParticipantPartnerRow = {
  participant_id: string
  display_name: string
  initials: string
  pair_key: string
  sent_to_partner: number
  received_from_partner: number
  questions_to_partner: number
  questions_from_partner: number
  total_replies: number
}

export type ParticipantThreadRow = {
  thread_key: string
  thread_id: string
  title: string
  version: number
  debate_category: string | null
  participant_message_count: number
  total_thread_messages: number
}

export type ParticipantScoreStatus = 'answered' | 'unanswered' | 'unknown_author' | 'too_early'

export type ParticipantScoreMessage = {
  message_id: string
  revision_id: string
  external_id: string
  sender_id: string | null
  sender_name: string
  sent_at: string
  excerpt: string
  own: boolean
  status: ParticipantScoreStatus | null
}

/** The latest turns of a participant with their context; the totals cover the whole snapshot. */
export type ParticipantScore = {
  own_total: number
  /** How many of the latest turns come after the ones sent here. */
  own_offset: number
  own_shown: number
  own_answered: number
  own_unanswered: number
  own_unknown: number
  messages: ParticipantScoreMessage[]
  replies: Array<{ source_id: string; target_id: string }>
}

export type ParticipantPortraitResponse = {
  corpus_id: string
  snapshot_id: string
  snapshot_manifest_hash: string
  scope_mode?: 'single_account' | 'linked_cluster'
  linked_accounts_count?: number
  included_accounts?: Array<{ id: string; display_name: string }>
  archive_min_sent_at: string | null
  archive_max_sent_at: string | null
  participant: {
    id: string
    display_name: string
    initials: string
  }
  coverage: {
    snapshot_total_messages: number
    snapshot_resolved_messages: number
    snapshot_unresolved_sender_messages: number
    participant_messages_count: number
    first_observed_at: string | null
    last_observed_at: string | null
    censor_window_hours: number
    archive_bounded_note: string
    available_conversations: Array<{
      conversation_id: string
      title: string
      message_count: number
    }>
    available_threads: ParticipantThreadRow[]
    available_partners: ParticipantPartnerRow[]
  }
  outgoing_contributions: {
    messages_sent: number
    share_of_resolved_messages: number | null
    /** Forwards stay in `messages_sent`, but the measures of text leave them out. */
    forwarded_messages: number
    own_messages: number
    questions_asked: number
    question_rate: number | null
    explicit_replies_sent: number
    unsolicited_or_opening_messages: number
    substantive_messages_count: number
    substantive_rate: number | null
    median_message_chars: number | null
    distinct_partners_addressed: number
    conversations_active_in: number
    group_baseline: {
      available: boolean
      /** The baseline is the median of this many other people; 0 when there are too few. */
      people: number
      min_own_messages: number
      question_rate: number | null
      substantive_rate: number | null
      median_message_chars: number | null
    }
    representative_turns: PortraitTurnCard[]
    atypical_or_exception_turns: PortraitTurnCard[]
  }
  incoming_reception: {
    explicit_replies_received: number
    questions_received_from_others: number
    distinct_partners_replying: number
    messages_with_at_least_one_reply: number
    eligible_messages_for_reply_rate: number
    right_censored_messages: number
    unresolved_outcome_messages: number
    unresolved_sender_replies_received: number
    incoming_reply_rate_confirmed: number | null
    incoming_reply_rate_lower_bound: number | null
    incoming_reply_rate_upper_bound: number | null
    group_baseline_reply_rate_confirmed: number | null
    group_baseline_reply_rate_upper_bound: number | null
    expressed_alignment_received: PortraitExpressedAlignment
    incoming_examples: Array<{
      is_incoming_question: boolean
      target_turn: PortraitTurnCard
      incoming_turn: PortraitTurnCard
    }>
    unacknowledged_examples: PortraitTurnCard[]
  }
  top_partners: ParticipantPartnerRow[]
  score: ParticipantScore
  top_threads: ParticipantThreadRow[]
  live_claims: LiveClaimsResponse
}

export type ParticipantSliceDimension = 'period' | 'partner' | 'topic' | 'purpose'

export type ParticipantSliceSummary = {
  label: string
  eligible_messages: number
  own_messages: number
  sparse_warning: boolean
  questions_count: number
  question_rate: number | null
  substantive_count: number
  substantive_rate: number | null
  median_chars: number | null
  replies_sent_count: number
  confirmed_replied_to: number
  unresolved_replied_to: number
  reply_rate_confirmed: number | null
  reply_rate_lower_bound: number | null
  reply_rate_upper_bound: number | null
  expressed_alignment: PortraitExpressedAlignment
  representative_turns: PortraitTurnCard[]
  complicating_turns: PortraitTurnCard[]
}

export type ParticipantSliceCompareResponse = {
  corpus_id: string
  snapshot_id: string
  participant: {
    id: string
    display_name: string
    initials: string
  }
  dimension: ParticipantSliceDimension
  slice_a_param: string | null
  slice_b_param: string | null
  split_at: string | null
  outcome_definition: string
  slice_a: ParticipantSliceSummary
  slice_b: ParticipantSliceSummary
  comparison_available: boolean
  comparison_unavailable_reason: string | null
  reply_rate_comparison: PortraitComparisonBlock | null
  caveats: string[]
}

export type EvidenceBasketItem = {
  corpus_id: string
  snapshot_id: string
  message_id: string
  revision_id: string
  sender_name: string
  sent_at: string | null
  excerpt: string
  role: 'support' | 'exception' | 'context'
  rationale: string
}

export type ImportPlatform = 'telegram' | 'telegram_html' | 'whatsapp'

export type ReactionNames = {
  total: number
  named: number
  messages: number
  messages_all_named: number
}

export type ImportResult = {
  import_run_id: string
  corpus_id: string
  snapshot_id: string
  artifact_id: string
  source_hash: string
  imported_messages: number
  imported_participants: number
  warnings: string[]
  reactions?: ReactionNames | null
}

export type MergeManifestCounts = {
  export_count?: number
  total_merged_messages?: number
  unchanged?: number
  recovered_deleted?: number
  outside_later_coverage?: number
  added_in_newer?: number
  backfilled_missing?: number
  edited?: number
  tombstoned?: number
  metadata_updated?: number
  total_revisions?: number
  multi_revision_messages?: number
  identity_preserved_from_older?: number
  identity_upgraded_from_newer?: number
  became_deleted_account?: number
  sender_renamed?: number
  reaction_updated?: number
  media_reconciled?: number
  recovered_reply_targets?: number
  identity_conflicts?: number
  reply_conflicts?: number
}

export type MergeImportManifest = {
  policy_version?: string
  merge_hash?: string
  conversation_external_id?: string
  conversation_title?: string
  primary_platform?: string
  source_namespace?: string
  compatibility_basis?: string
  exports?: Array<{
    label?: string
    platform?: string
    source_hash?: string
    message_count?: number
  }>
  counts?: MergeManifestCounts
  warnings?: string[]
  identity_conflicts?: Array<Record<string, unknown>>
  reply_conflicts?: Array<Record<string, unknown>>
}

export type MergeImportResult = ImportResult & {
  merge_manifest: MergeImportManifest
}

export type ContinuingThreadTransitionKind =
  | 'first_observed'
  | 'formulation'
  | 'objection'
  | 'distinction'
  | 'qualification'
  | 'revision'
  | 'repetition'
  | 'reuse_without_endorsement'
  | 'endorsement'
  | 'unresolved_branch'
  | 'context'

export type ContinuingThreadLinkKind =
  | 'native_reply'
  | 'explicit_reference'
  | 'cross_episode_continuation'
  | 'branch'
  | 'competing_continuation'

export type ContinuingThreadCreatePayload = {
  snapshot_id: string
  thread_key: string
  title: string
  topic_summary?: string
  debate_category?: DebateCategory | null
  memberships: Array<{
    message_id: string
    revision_id?: string | null
    episode_index?: number
    transition_kind?: ContinuingThreadTransitionKind
    branch_label?: string
    membership_status?: 'primary' | 'plausible_alternative'
    attribution_note?: string
  }>
  links?: Array<{
    source_message_id: string
    target_message_id: string
    link_kind?: ContinuingThreadLinkKind
    evidence_rationale?: string
    review_status?: 'provisional' | 'accepted' | 'rejected'
    reviewer?: string
    review_note?: string
  }>
  reviewer?: string
  idempotency_key?: string
}

export type ComparisonStratumInput = {
  stratum_key: string
  label?: string
  eligible: number
  confirmed: number
  unresolved?: number
  evidence_message_ids?: string[]
}

export type ComparisonCreatePayload = {
  snapshot_id: string
  evidence_set_id?: string | null
  question: string
  comparison_kind: 'period_rates' | 'contextual_slices' | 'pair_baseline'
  unit: string
  before_label?: string
  after_label?: string
  before_strata: ComparisonStratumInput[]
  after_strata: ComparisonStratumInput[]
}

export type ParticipantIdentityCorrectionResult = {
  participant: {
    id: string
    corpus_id: string
    display_name: string
    initials: string
  }
  invalidation: {
    id: string
    corpus_id: string
    dependency_type: string
    dependency_key: string
    previous_version_hash: string
    new_version_hash: string
    reason: string
    affected_placement_count: number
    actor: string
    content_hash: string
    created_at: string
  }
  affected_placement_count: number
}

export type CapabilityRecord = {
  id: string
  parent_id: string | null
  canonical_requirement_id: string
  ledger_role: string
  source_reference: string
  audit_ids: string[]
  intended_behavior: string
  implementation_evidence: string[]
  implementation_commit: string | null
  uncommitted_evidence_digest?: string | null
  tests: string[]
  producer: string
  configuration: string
  dependencies: string[]
  tranche: string
  implementation_chronology: string | null
  counts_as_current_obligation: boolean
  superseded_by: string | null
  disposition: 'active' | 'deferred' | 'superseded'
  deferral_reason: string | null
  unlock_condition: string | null
  implementation_state: 'PLANNED' | 'PARTIAL' | 'IMPLEMENTED'
  method_role: 'BASELINE' | 'CHALLENGER' | 'PRODUCTION'
  evaluation_state: 'UNEVALUATED' | 'REFERENCE_EVALUATED' | 'VALIDATED'
  promotion_state: 'PROVISIONAL' | 'PROMOTED' | 'RETIRED'
  contract_state: 'UNSPECIFIED' | 'CONTRACT_DEFINED'
}

export type CapabilityDenominators = {
  source_area_breadth: {
    total_parent_areas: number
    areas_with_active_children: number
    note: string
  }
  active_continuation_obligations: {
    total: number
    represented: number
    implemented: number
  }
  active_capability_children: {
    total: number
    current_obligation_children: number
    historical_stage_records: number
  }
  scientific_maturity: {
    total_current_children: number
    unevaluated: number
    reference_evaluated: number
    validated: number
    provisional: number
    promoted: number
    retired: number
  }
  deferred_obligations: {
    total: number
    deferred_challengers: number
    deferred_guardrails: number
  }
  tranche_counts: Record<string, number>
  audit_coverage: {
    total_canonical_audits: number
    mapped_audits: number
  }
}

export type CapabilityInventory = {
  schema_version: string
  projection_version: string
  parent_ids: string[]
  children: CapabilityRecord[]
  deferred_children: CapabilityRecord[]
  counts: Record<string, Record<string, number>>
  denominators: CapabilityDenominators
}

export type SplitUnitPolicy = {
  id: string
  annotation_set_id: string
  task: string
  policy_version: string
  generalization_target: string
  independence_unit: string
  grouping_keys: string[]
  connected_groups: Array<Record<string, unknown>>
  group_to_split: Record<string, string>
  source_versions: Record<string, unknown>
  identity_versions: Record<string, unknown>
  claim_scope: string
  limitation: string | null
  manifest_hash: string
  frozen_at: string
}

export type ReferenceAcquisitionManifest = {
  id: string
  snapshot_id: string
  selector: string
  selector_version: string
  population_count: number
  exclusion_count: number
  population_hash: string
  source_lineage: {
    selector_metadata?: {
      artifact_kind?: string
      manifest_role?: string
      selection_mode?: string
      source_annotation_set_id?: string
      selection_independence?: string
      annotator_payload_policy?: string
      signal_names?: string[]
    }
    [key: string]: unknown
  }
  created_at?: string
}

export type BlindReferenceQueueItem = {
  unit_id: string
  slot?: string
  blind?: boolean
  anchor_message_id?: string
  anchor_revision_id?: string
  anchor_conversation_id?: string
  episode_id?: string | null
  episode_size?: number
  messages?: Array<{
    message_id: string
    revision_id?: string
    sender_name?: string
    text: string
    labelable?: boolean
    context_role?: string
  }>
  judgments?: Array<{
    task: string
    slot?: string
    status: string
  }>
  [key: string]: unknown
}

export type ReferenceDriftStability = {
  eligible_repeated_units: number
  eligible_repeated_judgments: number
  exact_matches: number
  exact_stability: number | null
  endpoint_comparable: number
  endpoint_matches: number
  endpoint_stability: number | null
}

export type ReferenceDriftSummary = {
  schema?: string
  protocol_id?: string
  source_annotation_set_id?: string
  sentinel_units?: number
  eligible_repeated_units?: number
  eligible_checks?: number
  ineligible_checks?: number
  incomplete_checks?: number
  within_annotator_within_codebook?: ReferenceDriftStability
  within_annotator_before_after_codebook_revision?: ReferenceDriftStability
  reviewer_changed?: {
    count: number
    pooled_with_intra_rater_stability: boolean
  }
  counts_as_second_independent_human?: boolean
  counts_as_extra_gold?: boolean
  counts_as_scientific_validation?: boolean
  [key: string]: unknown
}

export type ReferenceDriftProtocolItem = {
  id: string
  source_annotation_set_id: string
  original_codebook: string
  repeated_codebook: string
  washout_period_seconds: number
  cadence_seconds: number
  first_repeat_after: string
  sentinel_unit_count: number
  manifest_hash: string
  frozen_at: string
  summary?: ReferenceDriftSummary
}

export type ChronologicalSupportFailure = {
  dimension: string
  observed: number
  minimum: number
  task?: string
  class?: string
}

export type ChronologicalSliceReport = {
  slice: {
    key: string
    start_at?: string
    end_at?: string
  }
  evidence_status: string
  support?: {
    sufficient: boolean
    failures: ChronologicalSupportFailure[]
    rules?: Record<string, unknown>
    unsupported_results_remain_visible?: boolean
  }
  metrics?: {
    sample_units?: number
    task_macro_f1?: number | null
    micro_f1?: number | null
    span_exact_match?: number | null
    span_overlap_f1?: number | null
    [key: string]: unknown
  }
  composition?: Record<string, unknown>
  composition_change_from_previous_slice?: Record<string, unknown>
  [key: string]: unknown
}

export type ChronologicalEvaluationManifestItem = {
  id: string
  annotation_set_id: string
  analysis_run_id: string
  evaluation_version: string
  split_policy_ids: string[]
  producer_identity: Record<string, unknown>
  producer_hash: string
  codebook_identity: Record<string, unknown>
  slice_spec: Array<{ key: string; start_at: string; end_at: string }>
  minimum_support: Record<string, unknown>
  operating_policy: Record<string, unknown>
  manifest_hash: string
  frozen_at: string
  latest_result?: null | {
    id: string
    content_hash: string
    report: {
      aggregate_holdout?: Record<string, unknown>
      chronological_slices?: ChronologicalSliceReport[]
      reference_and_codebook_drift?: Record<string, unknown>
      interpretation?: Record<string, unknown>
      [key: string]: unknown
    }
  }
}

export type UnresolvedSenderParticipantOption = {
  id: string
  display_name: string
  snapshot_message_count: number
}

export type UnresolvedSenderSample = {
  message_id: string
  revision_id: string
  snapshot_id: string
  sent_at: string
  excerpt: string
  conversation_title: string
  presence_status: string | null
}

export type UnresolvedSenderGroup = {
  source_sender_name: string
  message_count: number
  first_sent_at: string
  last_sent_at: string
  is_placeholder: boolean
  linkable: boolean
  non_linkable_reason: string | null
  presence_counts: Record<string, number>
  suggested_participants: UnresolvedSenderParticipantOption[]
  sample_messages: UnresolvedSenderSample[]
}

export type UnresolvedSendersResponse = {
  corpus_id: string
  snapshot_id: string
  total_unresolved_messages: number
  linkable_unresolved_messages: number
  non_message_unresolved_count: number
  groups: UnresolvedSenderGroup[]
  participants: UnresolvedSenderParticipantOption[]
}

export type UnresolvedSenderLinkPayload = {
  source_sender_name: string
  target_participant_id: string
  reason: string
  actor?: string
  snapshot_id?: string | null
  idempotency_key?: string | null
}

export type UnresolvedSenderLinkResult = {
  corpus_id: string
  snapshot_id: string
  source_sender_name: string
  linked_message_count: number
  target_participant: {
    id: string
    corpus_id: string
    display_name: string
  }
  invalidation: Record<string, unknown>
  affected_placement_count: number
  idempotent_replay: boolean
}

export type ParticipantAccountLinkRelationKind =
  | 'same_person_confirmed'
  | 'same_person_suspected'

export type ParticipantAccountLinkItem = {
  id: string
  corpus_id: string
  participant_a_id: string
  participant_a_name: string
  participant_a_message_count: number
  participant_b_id: string
  participant_b_name: string
  participant_b_message_count: number
  other_participant_id: string | null
  other_display_name: string | null
  other_message_count: number | null
  relation_kind: ParticipantAccountLinkRelationKind
  status: 'active' | 'revoked'
  reason: string
  actor: string
  revoked_reason: string | null
  revoked_by: string | null
  revoked_at: string | null
  created_at: string | null
}

export type LinkedClusterAccount = {
  id: string
  display_name: string
  snapshot_message_count: number
  is_current: boolean
  confirmed_connected: boolean
}

export type ParticipantAccountLinksResponse = {
  corpus_id: string
  snapshot_id: string | null
  participant_id: string
  participant_display_name: string
  participant_message_count: number
  links: ParticipantAccountLinkItem[]
  revoked_links: ParticipantAccountLinkItem[]
  cluster_accounts: LinkedClusterAccount[]
  cluster_total_messages: number
  confirmed_cluster_total_messages: number
  available_participants: UnresolvedSenderParticipantOption[]
}

export type ParticipantAccountLinkCreatePayload = {
  participant_a_id: string
  participant_b_id: string
  relation_kind: ParticipantAccountLinkRelationKind
  reason: string
  actor?: string
  snapshot_id?: string | null
}

export type ParticipantAccountLinkRevokePayload = {
  reason: string
  actor?: string
  snapshot_id?: string | null
}

export type RecalculationStatus = {
  corpus_id: string
  snapshot_id: string | null
  calculated_run_types: string[]
  stale_run_types: string[]
  last_structural_change_at: string | null
  latest_run_completed_at: Record<string, string | null>
  status: 'idle' | 'running' | 'completed' | 'error'
  trigger_reason: string | null
  queued_run_types: string[]
  current_run_type: string | null
  completed_run_types: string[]
  failed_run_types: Record<string, string>
  started_at: string | null
  finished_at: string | null
}

export type LocalSemanticSearchHit = {
  message_id: string
  revision_id: string
  snapshot_id: string
  external_id: string
  conversation_id: string
  conversation_title: string
  sender_id: string | null
  sender_name: string
  sender_identity_status: 'resolved' | 'unresolved' | 'service'
  sent_at: string
  text: string
  score: number
  matched_lemmas: string[]
}

export type LocalSemanticSearchResponse = {
  corpus_id: string
  snapshot_id: string
  query: string
  query_lemmas: string[]
  method: string
  privacy_mode: string
  scanned_messages: number
  indexed_messages: number
  truncated: boolean
  fallback_reason?: string | null
  dense_backend?: string | null
  dense_coverage?: number | null
  partial_index?: boolean
  reranker_model?: string | null
  hits: LocalSemanticSearchHit[]
}

export type EmbeddingIndexJob = {
  id: string
  corpus_id: string
  snapshot_id: string
  model: string
  model_revision: string
  context_version: string
  status: 'queued' | 'running' | 'completed' | 'failed' | string
  backend: string
  total_turns: number
  processed_turns: number
  indexed_new: number
  already_present: number
  dimensions: number
  last_message_id: string | null
  error: string | null
  created_at: string | null
  updated_at: string | null
  completed_at: string | null
}

export type EmbeddingStatusResponse = {
  corpus_id: string
  snapshot_id: string
  configured: boolean
  privacy_mode: string
  backend: string
  model: string | null
  model_revision: string | null
  context_version: string
  indexed_turns: number
  total_turns: number
  complete: boolean
  reranker_configured: boolean
  reranker_model: string | null
  latest_job: EmbeddingIndexJob | null
}

export type ThreadSuggestionMemberRef = {
  message_id: string
  revision_id: string
  snapshot_id: string
  suggested_transition_kind: ContinuingThreadTransitionKind
}

export type ThreadSuggestionMember = {
  message_id: string
  revision_id: string
  snapshot_id: string
  sender_name: string
  sent_at: string
  excerpt: string
  suggested_transition_kind: ContinuingThreadTransitionKind
}

export type ThreadSuggestion = {
  suggestion_id: string
  suggested_title: string
  suggested_category: DebateCategory
  keywords: string[]
  message_count: number
  distinct_participants: number
  participant_names: string[]
  first_sent_at: string
  last_sent_at: string
  span_hours: number
  sample_members: ThreadSuggestionMember[]
  member_refs?: ThreadSuggestionMemberRef[]
  members_truncated?: boolean
}

export type ThreadSuggestionsResponse = {
  corpus_id: string
  snapshot_id: string
  method: string
  privacy_mode: string
  requires_human_confirmation: boolean
  suggestions: ThreadSuggestion[]
}


export type LinguisticCorpusSummaryMessage = {
  message_id: string
  external_id: string
  word_count: number
  dict_count: number
  guessed_count: number
  unparsed_count: number
}

export type LinguisticCorpusSummaryGuess = {
  surface: string
  lemma: string
  upos: string
  methods: string[]
  count: number
  message_ids: string[]
  external_ids: string[]
}

export type ExcludedPerson = {
  id: string
  external_id: string
  created_at: string
  checked_corpus_ids: string[]
}

export type ExcludedPersonAddResult = {
  stored: ExcludedPerson[]
  skipped: string[]
}

export type ExcludedPersonPlace = {
  corpus_id: string
  corpus_name: string
  message_count: number
  reaction_count?: number
  cannot_verify: boolean
  cannot_verify_note: string | null
  checked: boolean
  is_date_slice: boolean
}

export type ExcludedPersonPlaces = {
  id: string
  external_id: string
  places: ExcludedPersonPlace[]
  finished: boolean
  incomplete_reason: string | null
}

export type LinguisticCorpusSummary = {
  corpus_id: string
  snapshot_id: string
  run_id: string
  totals: {
    messages_analyzed: number
    total_words: number
    dict_count: number
    guessed_count: number
    unparsed_count: number
  }
  messages: LinguisticCorpusSummaryMessage[]
  guesses: LinguisticCorpusSummaryGuess[]
}

export type OwnerGoalKind =
  | 'known_by_more'
  | 'helpful'
  | 'admin_path'
  | 'welcome_people'
  | 'custom'

export type OwnerStepKind =
  | 'reply_someone_new'
  | 'answer_and_ask'
  | 'welcome_newcomer'
  | 'invite_by_name'
  | 'shared_work'

export type OwnerStepState = 'proposed' | 'accepted' | 'done' | 'skipped'

export type OwnerPersonRead = {
  participant_id: string
  display_name: string
}

export type OwnerProfileWrite = {
  participant_id: string
  include_linked_accounts: boolean
  ignored_participant_ids: string[]
  timezone: string
}

export type OwnerProfileRead = {
  id: string
  corpus_id: string
  participant_id: string
  display_name: string | null
  include_linked_accounts: boolean
  ignored_participant_ids: string[]
  ignored_participants: OwnerPersonRead[]
  timezone: string
  suggested_ignored: OwnerPersonRead[]
  created_at: string
  updated_at: string
}

export type OwnerProfileLookup =
  | { kind: 'ready'; profile: OwnerProfileRead }
  | { kind: 'missing'; suggested_ignored: OwnerPersonRead[] }

export type OwnerCopyRead = {
  profiles: number
  goals: number
  steps: number
  account_links: number
  skipped_account_links: number
  skipped_people: number
}

export type OwnerGoalRead = {
  id: string
  corpus_id: string
  kind: OwnerGoalKind
  text: string | null
  status: 'active' | 'closed'
  closed_at: string | null
  created_at: string
  updated_at: string
}

export type OwnerReasonRead = {
  text: string
  kind: 'chat' | 'study' | 'caution'
  numbers: Record<string, number>
}

export type OwnerStepRead = {
  id: string
  corpus_id: string
  goal_id: string
  week_start: string
  kind: OwnerStepKind
  snapshot_id: string | null
  if_text: string
  then_text: string
  shared_work_text: string | null
  reasons: OwnerReasonRead[]
  candidates: OwnerPersonRead[]
  chosen_participant_id: string | null
  state: OwnerStepState
  note: string | null
  decided_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
}

export type OwnerStepUpdate = {
  state?: OwnerStepState
  chosen_participant_id?: string | null
  note?: string | null
  shared_work_text?: string | null
}

export type OwnerWarningRead = {
  code: string
  text: string
}

export type OwnerValueRead = {
  value: number | null
  count: number
  cases: number | null
}

export type OwnerGroupRead = {
  median: number
  q1: number
  q3: number
  people: number
}

export type OwnerMeasureRead = {
  key: string
  label: string
  mine: OwnerValueRead
  earlier: OwnerValueRead
  group: OwnerGroupRead | null
  group_note: string | null
}

export type OwnerPositionRead = {
  measures: OwnerMeasureRead[]
  group_size: number
  group_note: string | null
}

export type OwnerCountRead = {
  count: number
  cases: number
}

export type OwnerPatternEffectRead = {
  effect: number
  low: number
  high: number
  mine: OwnerCountRead
}

export type OwnerPatternKindRead = {
  kind: string
  label: string
  messages: number
  effects: Partial<Record<'reaction' | 'reply', OwnerPatternEffectRead>>
}

export type OwnerPatternRead = {
  note: string
  people: number
  messages: number
  kinds: OwnerPatternKindRead[]
}

export type OwnerCommunityWindowRead = {
  start: string
  end: string
  people_who_wrote: number
  top_ten_share: OwnerValueRead
  newcomers: number
  newcomers_answered: OwnerValueRead
  newcomers_unknown: number
  new_in_core: number
  core_history_complete: boolean
}

export type OwnerCommunityRead = {
  current: OwnerCommunityWindowRead | null
  earlier: OwnerCommunityWindowRead | null
  newcomer_note: string | null
  goal: string
}

export type OwnerTrendWeekRead = {
  start: string
  end: string
  people_who_replied_to_me: number
  people_i_replied_to: number
  questions_answered_first: number
}

export type OwnerTrendRead = {
  weeks: OwnerTrendWeekRead[]
  note: string
}

export type OwnerReportRead = {
  archive_last_message_at: string | null
  archive_age_days: number | null
  corpus_id: string
  snapshot_id: string
  window_days: number
  warnings: OwnerWarningRead[]
  replay_available: boolean
  position: OwnerPositionRead
  pattern: OwnerPatternRead
  community: OwnerCommunityRead
  trend: OwnerTrendRead
  notes: string[]
}
