import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import type { Microscope } from '../api/types'
import { EvidenceChain } from './EvidenceChain'

it('keeps observations that share a kind and a label apart', () => {
  const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const item = { kind: 'dialogue_act', value: { label: 'ASSERTION' } }
  const microscope: Microscope = {
    message: {
      id: '1', external_id: '1', sender_id: 'p1', sender_name: 'Анна', sender_initials: 'А',
      sent_at: '2026-01-01T10:00:00Z', text: 'Проверка', reply_count: 0, selected: true,
    },
    revision_id: 'r1',
    text_hash: 'hash',
    sections: [],
    evidence_chain: [{ level: 'L1', title: 'Наблюдения', items: [item, { ...item }] }],
    supporting_cases: [],
    counterexamples: [],
  }
  render(<EvidenceChain microscope={microscope} />)
  expect(screen.getAllByText('ASSERTION')).toHaveLength(2)
  expect(errors).not.toHaveBeenCalled()
  errors.mockRestore()
})
