import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ReplyActivityDay } from '../../api/types'
import { LargeArchiveFlowChart } from './LargeArchiveFlowChart'

const make = (count: number, step = 1): ReplyActivityDay[] =>
  Array.from({ length: count }, (_, i) => ({
    date: new Date(Date.UTC(2020, 0, 1 + i * step)).toISOString().slice(0, 10),
    answered: i + 1,
    unanswered: 1,
    outcome_unknown: 0,
    unresolved_sender: 0,
    first_message_id: `m${i}`,
  }))
const NAME = 'Ответы по времени'
const slider = () => screen.getByRole('slider', { name: NAME })
const pick = (value: number) => fireEvent.change(slider(), { target: { value } })

afterEach(cleanup)

describe('LargeArchiveFlowChart', () => {
  it('opens on the latest day and reads the selected day aloud', () => {
    render(<LargeArchiveFlowChart days={make(5)} ariaLabel={NAME} />)
    expect(slider()).toHaveAttribute(
      'aria-valuetext',
      '5 января 2020 г.: сообщений 6, ответ есть у 5, ответа нет у 1',
    )
    pick(0)
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringMatching(/^1 января 2020/))
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.queryByRole('button', { name: /Открыть/ })).toBeNull()
  })

  it('offers to open a day with messages and not a silent one', () => {
    const onOpenMessage = vi.fn()
    render(<LargeArchiveFlowChart days={make(3, 2)} ariaLabel={NAME} onOpenMessage={onOpenMessage} />)
    pick(1)
    expect(slider()).toHaveAttribute('aria-valuetext', '2 января 2020 г.: в архиве нет сообщений')
    expect(screen.queryByRole('button', { name: /Открыть/ })).toBeNull()
    pick(2)
    fireEvent.click(screen.getByRole('button', { name: 'Открыть первое сообщение дня' }))
    expect(onOpenMessage).toHaveBeenCalledExactlyOnceWith('m1')
  })

  it('covers far more than 600 days and lets both ends be enlarged', () => {
    render(<LargeArchiveFlowChart days={make(1500)} ariaLabel={NAME} />)
    expect(screen.getByText(/1 января 2020 г\. — 8 февраля 2024 г\./)).toBeVisible()
    expect(screen.getByText(/Столбик — месяц/)).toBeVisible()
    expect(screen.queryByRole('slider', { name: 'Какой период показан' })).toBeNull()

    pick(0)
    const zoomIn = screen.getByRole('button', { name: 'Приблизить' })
    for (let i = 0; i < 20 && !zoomIn.hasAttribute('disabled'); i += 1) fireEvent.click(zoomIn)
    expect(screen.getByText(/1 января 2020 г\. — 14 января 2020 г\./)).toBeVisible()
    expect(screen.getByText(/Столбик — день/)).toBeVisible()

    const pan = screen.getByRole('slider', { name: 'Какой период показан' }) as HTMLInputElement
    fireEvent.change(pan, { target: { value: pan.max } })
    // The selection stays inside what is shown
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringMatching(/^26 января 2024/))
    expect(screen.getByText(/26 января 2024 г\. — 8 февраля 2024 г\./)).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Весь период' }))
    expect(screen.getByText(/1 января 2020 г\. — 8 февраля 2024 г\./)).toBeVisible()
  })

  it('brings a selected day back into the enlarged window', () => {
    render(<LargeArchiveFlowChart days={make(1500)} ariaLabel={NAME} />)
    pick(0)
    const zoomIn = screen.getByRole('button', { name: 'Приблизить' })
    for (let i = 0; i < 20 && !zoomIn.hasAttribute('disabled'); i += 1) fireEvent.click(zoomIn)
    pick(1499)
    expect(screen.getByText(/26 января 2024 г\. — 8 февраля 2024 г\./)).toBeVisible()
  })
})
