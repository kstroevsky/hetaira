import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { Microscope } from '../api/types'
import { AnalysisMicroscope } from './AnalysisMicroscope'
import { EvidenceChain } from './EvidenceChain'

afterEach(cleanup)

const microscope = (more: Partial<Microscope> = {}, text = 'Слово дело'): Microscope => ({
  message: {
    id: '1',
    external_id: '7',
    sender_id: 'p1',
    sender_name: 'Анна',
    sender_initials: 'А',
    sent_at: '2026-01-01T10:00:00',
    text,
    reply_count: 0,
    selected: true,
  },
  revision_id: 'r1',
  text_hash: 'hash',
  sections: [{ key: 'proposition', title: 'Пропозиции', annotations: [] }],
  evidence_chain: [{ level: 'L0', title: 'Источник', items: [{ external_id: '7', text_hash: 'abc' }] }],
  supporting_cases: [],
  counterexamples: [],
  ...more,
})

it('offers the first analysis only while there is none', () => {
  const onAnalyze = vi.fn()
  const { rerender } = render(<AnalysisMicroscope microscope={microscope()} onAnalyze={onAnalyze} />)
  fireEvent.click(screen.getByRole('button', { name: 'Рассчитать базовый разбор' }))
  expect(onAnalyze).toHaveBeenCalledOnce()

  rerender(
    <AnalysisMicroscope
      microscope={microscope()}
      onAnalyze={onAnalyze}
      analyzing
      analyzeError={new Error('снимок занят')}
    />,
  )
  expect(screen.getByRole('button', { name: 'Считаем…' })).toBeDisabled()
  expect(screen.getByRole('alert')).toHaveTextContent('Расчёт не выполнен: снимок занят')

  rerender(
    <AnalysisMicroscope
      microscope={microscope({
        evidence_chain: [{ level: 'L1', title: 'Наблюдение', items: [{ kind: 'language_routing' }] }],
      })}
      onAnalyze={onAnalyze}
    />,
  )
  expect(screen.queryByText('Базового разбора ещё нет')).not.toBeInTheDocument()
  expect(screen.getByText('Наблюдений нет')).toBeVisible()
})

it('explains a message without words instead of listing empty observations', () => {
  render(
    <AnalysisMicroscope
      microscope={microscope(
        { evidence_chain: [{ level: 'L1', title: 'Наблюдение', items: [{ kind: 'language_routing' }] }] },
        '',
      )}
    />,
  )
  expect(screen.getByText(/Реплика есть, но слов в ней нет/)).toBeVisible()
  expect(screen.queryByText('Наблюдений нет')).not.toBeInTheDocument()
})

it('shows missing steps of the chain as missing and calls a shared lead a tie', () => {
  const { rerender } = render(<EvidenceChain microscope={microscope()} />)
  expect(screen.getByText('Наблюдения: 0')).toBeVisible()
  expect(screen.getByText('Нужны наблюдения')).toBeVisible()

  rerender(
    <EvidenceChain
      microscope={microscope({
        evidence_chain: [
          {
            level: 'L2',
            title: 'Измерение',
            items: [
              {
                definition_id: 'participation-share@1',
                estimate: { p1: 0.4, p2: 0.4, p3: 0.2 },
                sample_size: 10,
              },
            ],
          },
          { level: 'L3', title: 'Интерпретация', items: [{ claim: 'Анна написала больше всех.' }] },
        ],
      })}
    />,
  )
  expect(screen.getByText(/Анна: 4 из 10 реплик/)).toBeVisible()
  expect(screen.getByText(/Это ничья: наибольшая доля одинакова у 2 участников/)).toBeVisible()
})
