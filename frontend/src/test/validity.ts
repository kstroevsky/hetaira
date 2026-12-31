import type { ValidityCheck, ValidityReport } from '../api/types'

function unassessedCheck(name: string): ValidityCheck {
  return {
    name,
    state: 'unassessed',
    reason: 'not_assessed_in_test_fixture',
    evidence_refs: [],
    run_refs: ['test-run'],
  }
}

export function makeValidityReport(
  overrides: Partial<ValidityReport> = {},
): ValidityReport {
  return {
    schema: 'hetaira.validity-report.v1',
    execution_status: 'completed',
    source_review_status: 'unassessed',
    scientific_validity: 'provisional',
    input_provenance_checks: [
      {
        name: 'run_identity_recorded',
        state: 'passed',
        reason: null,
        evidence_refs: [],
        run_refs: ['test-run'],
      },
    ],
    statistical_eligibility: unassessedCheck('statistical_eligibility'),
    temporal_eligibility: unassessedCheck('temporal_eligibility'),
    generalization_domains: [],
    effective_sample_size: null,
    effective_cluster_count: null,
    missing_controls: [],
    uncertainty: unassessedCheck('uncertainty'),
    multiplicity: unassessedCheck('multiplicity'),
    stability: unassessedCheck('stability'),
    sensitivity: unassessedCheck('sensitivity'),
    promotion_disposition: 'provisional',
    evidence_refs: [],
    run_refs: ['test-run'],
    unavailable_reasons: [],
    ...overrides,
  }
}
