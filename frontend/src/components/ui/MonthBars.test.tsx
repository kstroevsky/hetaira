import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { MonthBars } from './MonthBars'

afterEach(cleanup)

describe('MonthBars', () => {
  it('keeps a silent month apart from a month whose value is zero', () => {
    const { container } = render(
      <MonthBars
        data={[
          { month: '2024-11', value: 0 },
          { month: '2025-01', value: 4 },
          { month: '2025-02', value: 2 },
        ]}
        label="Сообщения"
        format={String}
        silentNote="Штриховка — пустые месяцы."
      />,
    )
    const bars = [...container.querySelectorAll('i')].map((bar) => bar.className)
    expect(bars).toEqual(['zero', 'none', 'top', ''])
    expect(screen.getByRole('img')).toHaveAccessibleName(
      'Сообщения: ноябрь 2024 — 0, декабрь 2024 — сообщений нет, январь 2025 — 4, февраль 2025 — 2',
    )
    expect(screen.getByText('Штриховка — пустые месяцы.')).toBeVisible()
  })

  it('drops the silence note when no month is missing', () => {
    render(
      <MonthBars data={[{ month: '2025-01', value: 1 }]} label="Доля" format={String} silentNote="нет" />,
    )
    expect(screen.queryByText('нет')).toBeNull()
  })
})
