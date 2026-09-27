import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'

import type { ValidityCheck } from '../api/types'
import { makeValidityReport } from '../test/validity'
import { ArtifactDetails } from './ArtifactDetails'

afterEach(() => cleanup())

function check(
  name: string,
  state: ValidityCheck['state'],
  reason: string | null,
): ValidityCheck {
  return {
    name,
    state,
    reason,
    evidence_refs: [],
    run_refs: ['run-1'],
  }
}

it('renders the complete validity contract with actionable references', () => {
  const report = makeValidityReport({
    execution_status: 'completed',
    source_review_status: 'reviewed',
    scientific_validity: 'provisional',
    promotion_disposition: 'provisional',
    effective_sample_size: 42,
    effective_cluster_count: 7,
    generalization_domains: ['within_conversation', 'held_out_family'],
    missing_controls: ['speaker_age'],
    unavailable_reasons: ['independent_validation_missing'],
    input_provenance_checks: [
      {
        name: 'source_revision_pinned',
        state: 'passed',
        reason: null,
        evidence_refs: [{ object_type: 'message', object_id: 'message-1' }],
        run_refs: ['run-1'],
      },
    ],
    statistical_eligibility: check('statistical_eligibility', 'failed', 'too_few_clusters'),
    temporal_eligibility: check('temporal_eligibility', 'unavailable', 'time_support_missing'),
    uncertainty: check('uncertainty', 'unassessed', 'uncertainty_not_run'),
    multiplicity: check('multiplicity', 'passed', null),
    stability: check('stability', 'not_applicable', null),
    sensitivity: check('sensitivity', 'unavailable', 'alternate_spec_missing'),
    run_refs: ['run-1'],
    evidence_refs: [{ source_message_id: 'message-2', revision_id: 'revision-2' }],
  })

  render(<ArtifactDetails value={{ marker: 'raw-marker', validity_report: report }} />)

  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  expect(screen.getByText(/Выполнение: completed; проверка источника: reviewed; научная валидность: предварительная/)).toBeVisible()
  expect(screen.getByText('independent_validation_missing')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Проверки валидности' }))

  expect(screen.getByText('Эффективный n')).toBeVisible()
  expect(screen.getByText('42')).toBeVisible()
  expect(screen.getByText('7')).toBeVisible()
  expect(screen.getByText('within_conversation · held_out_family')).toBeVisible()
  expect(screen.getByText('speaker_age')).toBeVisible()
  for (const name of [
    'source_revision_pinned',
    'statistical_eligibility',
    'temporal_eligibility',
    'uncertainty',
    'multiplicity',
    'stability',
    'sensitivity',
  ]) {
    expect(screen.getByText(name)).toBeVisible()
  }
  expect(screen.getByText('too_few_clusters')).toBeVisible()
  expect(screen.getByText('time_support_missing')).toBeVisible()
  expect(screen.getAllByText(/Действие:/).length).toBeGreaterThanOrEqual(4)

  expect(screen.getAllByRole('link', { name: 'run run-1' })[0]).toHaveAttribute(
    'href',
    '/api/analysis-runs/run-1/executions',
  )
  expect(screen.getByRole('link', { name: 'message message-1' })).toHaveAttribute(
    'href',
    '/api/messages/message-1/microscope',
  )
  expect(screen.getByRole('link', { name: 'message message-2' })).toHaveAttribute(
    'href',
    '/api/messages/message-2/microscope',
  )

  fireEvent.click(screen.getByRole('button', { name: 'Полный технический результат' }))
  expect(screen.getByText(/raw-marker/)).toBeVisible()
})

it('keeps legacy artifacts explicitly unassessed', () => {
  render(<ArtifactDetails value={{ marker: 'legacy-artifact' }} />)

  expect(screen.getByText('Валидность: не оценена')).toBeVisible()
  expect(screen.getByText(/нет ValidityReport/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Проверки валидности' })).not.toBeInTheDocument()
})
