import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { classifyTokenOrigin, type LinguisticToken } from './linguistics/tokens'
import { WordReadingStrip } from './linguistics/WordReadingStrip'

afterEach(() => {
  cleanup()
})

const SAMPLE_TOKENS: LinguisticToken[] = [
  {
    id: 1,
    text: 'замок',
    lemma: 'замок',
    upos: 'NOUN',
    grammemes: ['sing', 'nomn'],
    start_codepoint: 0,
    end_codepoint: 5,
    morphology: {
      status: 'available',
      policy_version: 'pymorphy3-alternatives@0.1.0',
      selection_rule: 'first',
      selected_index: 0,
      score_semantics: 'rank',
      alternatives: [
        {
          index: 0,
          lemma: 'замок',
          opencorpora_pos: 'NOUN',
          upos: 'NOUN',
          grammemes: ['sing', 'nomn'],
          score: 0.6,
          analyzer_methods: ['DictionaryAnalyzer'],
        },
        {
          index: 1,
          lemma: 'замокнуть',
          opencorpora_pos: 'VERB',
          upos: 'VERB',
          grammemes: ['past'],
          score: 0.2,
          analyzer_methods: ['DictionaryAnalyzer'],
        },
      ],
    },
  },
  {
    id: 2,
    text: 'моки',
    lemma: 'мока',
    upos: 'NOUN',
    grammemes: ['plur'],
    start_codepoint: 6,
    end_codepoint: 10,
    morphology: {
      status: 'available',
      policy_version: 'pymorphy3-alternatives@0.1.0',
      selection_rule: 'first',
      selected_index: 0,
      score_semantics: 'rank',
      alternatives: [
        {
          index: 0,
          lemma: 'мока',
          opencorpora_pos: 'NOUN',
          upos: 'NOUN',
          grammemes: ['plur'],
          score: 0.5,
          analyzer_methods: ['KnownSuffixAnalyzer'],
        },
      ],
    },
  },
  {
    id: 3,
    text: 'UI',
    lemma: 'UI',
    upos: 'X',
    grammemes: [],
    start_codepoint: 11,
    end_codepoint: 13,
    language_route: {
      route: 'ENGLISH',
      basis: 'latin',
      morphology_supported: false,
    },
    morphology: {
      status: 'unavailable',
      policy_version: 'pymorphy3-alternatives@0.1.0',
      reason: 'language_route_english_unsupported',
      selection_rule: null,
      selected_index: null,
      score_semantics: 'rank',
      alternatives: [],
    },
  },
]

describe('Slice 4: Redesigned Word-Once Linguistics Strip', () => {
  it('classifies dictionary, guessed, and unparsed tokens strictly from analyzer methods', () => {
    expect(classifyTokenOrigin(SAMPLE_TOKENS[0])).toBe('dict')
    expect(classifyTokenOrigin(SAMPLE_TOKENS[1])).toBe('guessed')
    expect(classifyTokenOrigin(SAMPLE_TOKENS[2])).toBe('unparsed')
  })

  it('defaults detail strip to guessed word, shows competing lemmas, and updates on click/keyboard', () => {
    const onOpenSource = vi.fn()
    render(
      <WordReadingStrip
        tokens={SAMPLE_TOKENS}
        messageAuthor="Иван П."
        messageExternalId="5"
        onOpenSource={onOpenSource}
      />,
    )

    expect(screen.getByText('1 слово из 3 прочитано по догадке')).toBeVisible()
    expect(screen.getByText('или замокнуть')).toBeVisible()
    expect(screen.getByText(/неверные, неизвестно: вручную никто не проверял/)).toBeVisible()

    const detail = screen.getByRole('region', { name: 'Разборы выбранного слова' })
    expect(detail).toHaveTextContent('моки')
    expect(detail).toHaveTextContent('Похоже на слова с таким же концом')

    // Clicking the ambiguous dictionary word reveals all competing readings in the fixed strip
    fireEvent.click(screen.getByRole('button', { name: /замок/i }))
    expect(detail).toHaveTextContent('замокнуть, глаг.')

    // Clicking the unparsed English token updates the fixed strip cleanly
    fireEvent.click(screen.getByRole('button', { name: /UI/i }))
    expect(detail).toHaveTextContent('разбора нет')
    expect(detail).toHaveTextContent('цифры или латиница')

    fireEvent.click(screen.getByRole('button', { name: 'Открыть источник' }))
    expect(onOpenSource).toHaveBeenCalledTimes(1)
  })
})
