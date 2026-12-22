import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import {
  BilateralWings,
  ConversationHealthStrip,
  ExchangeLadderSvg,
  IdeaRiverSvg,
  WhyComparisonList,
} from './ui/InfographicCharts'

afterEach(() => {
  cleanup()
})

describe('Slice 3: Editorial Infographics for Primary Operator Views', () => {
  it('renders WhyComparisonList with common-scale bars and missingness bounds', () => {
    render(
      <WhyComparisonList
        rows={[
          {
            id: 'total',
            question: 'Общий сдвиг откликов',
            subtitle: 'До: 71,4% → После: 88,4%',
            answer: '+17.0 п.п.',
            kind: 'solid',
            value: 17.0,
          },
          {
            id: 'bounds',
            question: 'Границы с учётом пропусков',
            subtitle: 'Неразрешённых случаев: 3',
            answer: '+14.6 п.п. .. +21.6 п.п.',
            kind: 'bounds',
            low: 14.6,
            high: 21.6,
          },
        ]}
      />,
    )

    expect(screen.getByText('Общий сдвиг откликов')).toBeVisible()
    expect(screen.getByText('+17.0 п.п.')).toBeVisible()
    expect(screen.getByText('+14.6 п.п. .. +21.6 п.п.')).toBeVisible()
  })

  it('renders ConversationHealthStrip separating 4 measured primitives from unmeasured dimensions', () => {
    render(
      <ConversationHealthStrip
        measured={[
          { label: 'Баланс участия', value: '93%' },
          { label: 'Медиана ответа', value: '4 мин' },
        ]}
        unmeasured={['семантическая отзывчивость', 'общее понимание']}
      />,
    )

    expect(screen.getByText('Баланс участия')).toBeVisible()
    expect(screen.getByText('семантическая отзывчивость')).toBeVisible()
  })

  it('renders BilateralWings, ExchangeLadderSvg, and IdeaRiverSvg cleanly', () => {
    render(
      <div>
        <BilateralWings
          leftHeading="Елена М."
          rightHeading="База остальных"
          rows={[
            {
              label: 'Вопросы',
              leftValue: 0.35,
              leftText: '35.0%',
              rightValue: 0.2,
              rightText: '20.0%',
              maxValue: 1,
            },
          ]}
        />
        <ExchangeLadderSvg
          nameA="Елена М."
          nameB="Никита В."
          aToB={8}
          bToA={6}
          agreeCount={null}
        />
        <IdeaRiverSvg
          episodes={[
            {
              episodeIndex: 1,
              startedAt: '2025-01-12T10:00:00Z',
              turnCount: 4,
              gapHours: null,
              isLongGap: false,
              hasObjection: false,
              hasEndorsement: true,
              hasUnresolvedBranch: false,
              branchLabels: ['main'],
            },
            {
              episodeIndex: 2,
              startedAt: '2025-03-22T10:00:00Z',
              turnCount: 7,
              gapHours: 1656,
              isLongGap: true,
              hasObjection: true,
              hasEndorsement: false,
              hasUnresolvedBranch: true,
              branchLabels: ['main', 'ui-checks'],
            },
          ]}
        />
      </div>,
    )

    expect(screen.getAllByText('Елена М.').length).toBe(2)
    expect(screen.getByRole('img', { name: /Схема направленных обменов/i })).toBeVisible()
    expect(screen.getByRole('img', { name: /Траектория ветки по 2 эпизодам/i })).toBeVisible()
    expect(screen.getByText(/Тональность согласия\/возражения не рассчитана/i)).toBeVisible()
  })
})
