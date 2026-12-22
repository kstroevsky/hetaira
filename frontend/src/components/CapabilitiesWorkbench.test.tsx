import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { CapabilityInventory } from '../api/types'
import { CapabilitiesWorkbench } from './CapabilitiesWorkbench'
import { TooltipProvider } from './MetricTip'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const fixtureInventory: CapabilityInventory = {
  schema_version: 'hetaira.capability-inventory.v1',
  projection_version: 'hetaira.canonical-completion-projection.v1',
  parent_ids: ['NLP-01', 'NLP-08', 'NLP-09', 'NLP-17'],
  children: [
    {
      id: 'OBS-03-B1',
      parent_id: null,
      canonical_requirement_id: 'OBS-03',
      ledger_role: 'implementation',
      source_reference: 'algorithmic-nlp-completion-plan.md#OBS-03',
      audit_ids: ['AUD-37', 'AUD-08'],
      intended_behavior: 'Propagate as-of availability through consumed dependencies.',
      implementation_evidence: ['availability.py', 'outcomes.py'],
      implementation_commit: '94ce70c',
      tests: ['test_availability.py', 'test_close05_close06_consumption_availability.py'],
      producer: 'hetaira.as-of-availability.v2',
      configuration: 'Strict as-of availability with explicit retrospective scope.',
      dependencies: ['RUN-01-B1', 'OBS-01-B1'],
      tranche: 'B',
      implementation_chronology: 'B',
      counts_as_current_obligation: true,
      superseded_by: null,
      disposition: 'active',
      deferral_reason: null,
      unlock_condition: null,
      implementation_state: 'IMPLEMENTED',
      method_role: 'PRODUCTION',
      evaluation_state: 'UNEVALUATED',
      promotion_state: 'PROVISIONAL',
      contract_state: 'CONTRACT_DEFINED',
    },
    {
      id: 'DOM-04-D1',
      parent_id: 'NLP-09',
      canonical_requirement_id: 'DOM-04',
      ledger_role: 'implementation',
      source_reference: 'algorithmic-nlp-continuation-plan.md#DOM-04',
      audit_ids: ['AUD-28', 'AUD-30'],
      intended_behavior: 'Evidence-based knowledge flow without a forced funnel.',
      implementation_evidence: ['knowledge_flow.py@0.3.0', 'KnowledgeFlowWorkbench.tsx'],
      implementation_commit: 'a268c2e',
      tests: ['test_knowledge_flow.py', 'KnowledgeFlowWorkbench.test.tsx'],
      producer: 'knowledge-flow@0.3.0',
      configuration: 'Pinned semantic identity and frozen consumption manifests.',
      dependencies: ['RUN-02-B1', 'DOM-03-D1'],
      tranche: 'F',
      implementation_chronology: 'D',
      counts_as_current_obligation: true,
      superseded_by: null,
      disposition: 'active',
      deferral_reason: null,
      unlock_condition: null,
      implementation_state: 'IMPLEMENTED',
      method_role: 'PRODUCTION',
      evaluation_state: 'UNEVALUATED',
      promotion_state: 'PROVISIONAL',
      contract_state: 'CONTRACT_DEFINED',
    },
    {
      id: 'FIX-03-C1',
      parent_id: 'NLP-08',
      canonical_requirement_id: 'FIX-03',
      ledger_role: 'implementation',
      source_reference: 'algorithmic-nlp-continuation-plan.md#FIX-03',
      audit_ids: ['AUD-08', 'AUD-09'],
      intended_behavior: 'Kaplan-Meier response survival with Greenwood log-log intervals.',
      implementation_evidence: ['interaction_dynamics.py@0.11.0'],
      implementation_commit: '8293990',
      tests: ['test_interaction_dynamics.py'],
      producer: 'interaction-dynamics@0.12.0',
      configuration: 'Source-native explicit-reply endpoint.',
      dependencies: ['OBS-01-B1'],
      tranche: 'C',
      implementation_chronology: 'C',
      counts_as_current_obligation: true,
      superseded_by: null,
      disposition: 'active',
      deferral_reason: null,
      unlock_condition: null,
      implementation_state: 'IMPLEMENTED',
      method_role: 'BASELINE',
      evaluation_state: 'REFERENCE_EVALUATED',
      promotion_state: 'PROVISIONAL',
      contract_state: 'CONTRACT_DEFINED',
    },
    {
      id: 'FIX-03-A',
      parent_id: 'NLP-08',
      canonical_requirement_id: 'FIX-03',
      ledger_role: 'implementation',
      source_reference: 'algorithmic-nlp-continuation-plan.md#FIX-03',
      audit_ids: ['AUD-08', 'AUD-09'],
      intended_behavior: 'Historical tranche-A label correction before C-stage intervals.',
      implementation_evidence: ['interaction_dynamics.py'],
      implementation_commit: '64fd671',
      tests: ['test_interaction_dynamics.py'],
      producer: 'interaction-dynamics@0.3.0',
      configuration: 'Superseded interim correction.',
      dependencies: [],
      tranche: 'A',
      implementation_chronology: 'A',
      counts_as_current_obligation: false,
      superseded_by: 'FIX-03-C1',
      disposition: 'active',
      deferral_reason: null,
      unlock_condition: null,
      implementation_state: 'IMPLEMENTED',
      method_role: 'BASELINE',
      evaluation_state: 'UNEVALUATED',
      promotion_state: 'PROVISIONAL',
      contract_state: 'CONTRACT_DEFINED',
    },
  ],
  deferred_children: [
    {
      id: 'DEFER-LLM',
      parent_id: null,
      canonical_requirement_id: 'DEFER-LLM',
      ledger_role: 'negative_control',
      source_reference: 'algorithmic-nlp-completion-plan.md#DEFER-LLM',
      audit_ids: [],
      intended_behavior: 'Defer generative LLM extraction and composite influence/power scores.',
      implementation_evidence: [],
      implementation_commit: null,
      tests: [],
      producer: 'deferred:generative-and-composite-guardrail',
      configuration: 'No generative LLM adapter enabled.',
      dependencies: ['GOV-02-A'],
      tranche: 'Later',
      implementation_chronology: null,
      counts_as_current_obligation: true,
      superseded_by: null,
      disposition: 'deferred',
      deferral_reason: 'Out of non-generative measurement scope.',
      unlock_condition: 'Preserved scientific gates pass plus explicit accepted scope decision.',
      implementation_state: 'PLANNED',
      method_role: 'CHALLENGER',
      evaluation_state: 'UNEVALUATED',
      promotion_state: 'PROVISIONAL',
      contract_state: 'CONTRACT_DEFINED',
    },
  ],
  counts: {
    implementation_state: { IMPLEMENTED: 4 },
    evaluation_state: { REFERENCE_EVALUATED: 1, UNEVALUATED: 3 },
    promotion_state: { PROVISIONAL: 4 },
  },
  denominators: {
    source_area_breadth: {
      total_parent_areas: 22,
      areas_with_active_children: 11,
      note: 'Breadth count only; not a completion denominator.',
    },
    active_continuation_obligations: {
      total: 39,
      represented: 39,
      implemented: 39,
    },
    active_capability_children: {
      total: 4,
      current_obligation_children: 3,
      historical_stage_records: 1,
    },
    scientific_maturity: {
      total_current_children: 3,
      unevaluated: 2,
      reference_evaluated: 1,
      validated: 0,
      provisional: 3,
      promoted: 0,
      retired: 0,
    },
    deferred_obligations: {
      total: 1,
      deferred_challengers: 0,
      deferred_guardrails: 1,
    },
    tranche_counts: { A: 0, B: 1, C: 1, D: 0, E: 0, F: 1 },
    audit_coverage: { total_canonical_audits: 40, mapped_audits: 40 },
  },
}

describe('CapabilitiesWorkbench', () => {
  it('renders explicit denominators, filters A-F tranches, separates historical stages, and drills into deferred unlocks & evidence', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/capabilities')) {
          return new Response(JSON.stringify(fixtureInventory), { status: 200 })
        }
        return new Response('not found', { status: 404 })
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <CapabilitiesWorkbench pageSize={2} />
        </TooltipProvider>
      </QueryClientProvider>,
    )

    expect(
      await screen.findByRole('heading', { name: /Реализовано 3 из 3, научно подтверждено 0/ }),
    ).toBeVisible()
    // Breadth, delivery and scientific maturity keep separate denominators
    expect(screen.getByText(/Пунктов плана закрыто: 39 из 39/)).toHaveTextContent(
      /Охват областей: 11 из 22, это ширина архитектуры.*аудита связано с записями: 40 из 40/,
    )
    const shares = screen.getAllByRole('listitem').map((item) => item.textContent)
    expect(shares).toContain('Сверено с эталоном1 из 3')
    expect(shares).toContain('Повышено до вывода0 из 3')

    // Pagination keeps page bounded to 2 items and reaches page 2 cleanly
    expect(screen.getByText('OBS-03-B1')).toBeVisible()
    expect(screen.getByText('DOM-04-D1')).toBeVisible()
    expect(screen.queryByText('FIX-03-C1')).not.toBeInTheDocument()
    expect(screen.queryByText('FIX-03-A')).not.toBeInTheDocument()

    // Drill-through reveals the registry's own wording, commit, evidence, and tests
    const row = screen.getByText('OBS-03-B1').closest('tr')!
    expect(within(row).getByText('94ce70c')).not.toBeVisible()
    fireEvent.click(within(row).getByText(/^Какие данные уже существовали/))
    expect(within(row).getByText('availability.py, outcomes.py')).toBeVisible()
    expect(within(row).getByText('94ce70c')).toBeVisible()
    expect(within(row).getByText(/Propagate as-of availability/)).toBeVisible()

    // Next page reveals FIX-03-C1
    fireEvent.click(screen.getByRole('button', { name: 'Дальше' }))
    expect(await screen.findByText('FIX-03-C1')).toBeVisible()
    expect(screen.getByText('сверено')).toBeVisible()

    // Filter by Tranche F shows DOM-04-D1 with implementation chronology D
    fireEvent.change(screen.getByLabelText('Транш'), { target: { value: 'F' } })
    await waitFor(() => {
      expect(screen.getByText('DOM-04-D1')).toBeVisible()
      expect(screen.getByText('F (сделано в D)')).toBeInTheDocument()
    })

    // Historical tab displays FIX-03-A separately from current active obligations
    fireEvent.click(screen.getByRole('button', { name: 'Исторические (1)' }))
    expect(await screen.findByText('FIX-03-A')).toBeVisible()
    expect(screen.getByText('FIX-03-C1')).toBeVisible()
    expect(screen.getByText(/Историческая стадия/)).toBeVisible()

    // Deferred tab displays exact deferral reason and unlock condition inside the record list
    fireEvent.click(screen.getByRole('button', { name: 'Отложенные (1)' }))
    const list = screen.getByRole('region', { name: 'Записи реестра' })
    expect(await within(list).findByText('DEFER-LLM')).toBeVisible()
    fireEvent.click(within(list).getByText(/^Генеративные модели/))
    expect(within(list).getByText(/Out of non-generative measurement scope\./)).toBeVisible()
    expect(
      within(list).getByText(/Preserved scientific gates pass plus explicit accepted scope/),
    ).toBeVisible()

    // Complete raw JSON technical payload remains inspectable
    fireEvent.click(screen.getByText('Реестр целиком'))
    expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()
  })
})
