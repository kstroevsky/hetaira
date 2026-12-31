import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { techValue } from '../test/tech'
import { ExperimentalDynamicsWorkbench } from './ExperimentalDynamicsWorkbench'

afterEach(() => cleanup())

it('renders the registered TE family and retained unavailable members', async () => {
  const payload = {
    semantic_information_dynamics: {
      status: 'available', representation: 'weekly_dominant_tfidf_kmeans_state',
      bias_warning: 'finite_sample_bias_and_discretization_sensitivity', family_size: 2,
      minimum_attainable_p: 1 / 201,
      hypothesis_family: {
        id: 'te-family', family_key: 'semantic-transfer-entropy@1',
        test_universe: [{ id: 'h1', label: 'a → b', metadata: {} }, { id: 'h2', label: 'b → a', metadata: {} }],
        monte_carlo: { execution_draws: 200, minimum_attainable_p: 1 / 201 },
        correction: { method: 'holm', rationale: 'dependent tests' },
      },
      transfer_entropy: [
        { source_id: 'source-a', target_id: 'target-b', status: 'available', complete_transitions: 30, transfer_entropy_bits: 0.12, raw_p: 0.02, adjusted_p: 0.04, correction: 'holm' },
        { source_id: 'target-b', target_id: 'source-a', status: 'unavailable', complete_transitions: 8, reason: 'fewer_than_20_complete_transitions', raw_p: null, adjusted_p: null, correction: 'holm' },
      ],
      partial_information: [],
    },
    linguistic_affect_dynamics: { status: 'retired', method: 'lexicon_affect_retired', messages: 0, messages_with_nonzero_signal: null, interpretation: 'lexicon_affect_retired_see_tone_surface', monthly_trajectory: [], redirect: 'Обзор → Как мы говорим' },
    guardrail: 'Predictive association only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><ExperimentalDynamicsWorkbench corpusId="c1" /></QueryClientProvider>)
  expect(await screen.findByText('порог 20')).toBeTruthy()

  expect(await screen.findByText(/Передачу информации удалось оценить у 1 из 2 пар/)).toBeTruthy()
  expect(techValue('Проверок в семействе')).toBe('2')
  expect(techValue('Поправка')).toBe('holm')
  expect(techValue('Запланировано перестановок')).toBe('200')
  expect(techValue('Наименьшее возможное p')).toBe('0,00498')
  const estimate = screen.getByText('0,120').closest('tr')
  expect(estimate?.textContent).toContain('0,020')
  expect(estimate?.textContent).toContain('0,040')
  // The pair without an estimate stays in the list with its own count.
  expect(screen.getByText('8')).toBeTruthy()
  expect(screen.getByText('30')).toBeTruthy()
  expect(screen.getByText('Словарная тональность снята')).toBeTruthy()
  expect(screen.getByText(/Обзор → Как мы говорим/)).toBeTruthy()
  expect(screen.queryByText('Тональность')).toBeNull()
  expect(screen.queryByText('Напряжение')).toBeNull()
})

it('keeps transfer-entropy visible and labels legacy lexicon artifacts without tone scores', async () => {
  const payload = {
    semantic_information_dynamics: {
      status: 'unavailable', reason: 'requires_30_messages_and_3_participants',
      transfer_entropy: [], partial_information: [],
    },
    linguistic_affect_dynamics: {
      status: 'available', messages: 12, messages_with_nonzero_signal: 4,
      interpretation: 'linguistic_affect_signal_not_internal_emotion',
      monthly_trajectory: [{ month: '2025-01', messages: 12, valence: 0.125, arousal: 0.04 }],
    },
    guardrail: 'Predictive association only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><ExperimentalDynamicsWorkbench corpusId="c1" /></QueryClientProvider>)
  expect(await screen.findByText('Старый словарный способ')).toBeTruthy()
  expect(screen.getByText(/Обзор → Как мы говорим/)).toBeTruthy()
  expect(screen.queryByText('0,125')).toBeNull()
  expect(screen.queryByText('Тональность')).toBeNull()
  expect(screen.queryByText('Напряжение')).toBeNull()
})
