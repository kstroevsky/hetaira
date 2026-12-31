import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ImportReportDialog } from './ImportReport'

const text = () => screen.getByRole('dialog').textContent?.replace(/\u00a0/g, ' ') ?? ''

describe('ImportReportDialog', () => {
  afterEach(cleanup)

  it('tells how many reactions have a name', () => {
    const onClose = vi.fn()
    render(
      <ImportReportDialog
        reactions={{ total: 1240, named: 310, messages: 8, messages_all_named: 1 }}
        onClose={onClose}
      />,
    )
    expect(text()).toContain('Имя известно у 310 (25 %)')
    expect(text()).toContain('Все имена известны у 1 сообщения из 8')
    expect(text()).toContain('не больше трёх')
    fireEvent.click(screen.getByRole('button', { name: 'Понятно' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('says how to get the names when the file has none', () => {
    render(
      <ImportReportDialog
        reactions={{ total: 40, named: 0, messages: 8, messages_all_named: 0 }}
        onClose={vi.fn()}
      />,
    )
    expect(text()).toContain('В файле нет имён тех, кто их поставил')
    expect(text()).toContain('Telegram Desktop')
  })
})
