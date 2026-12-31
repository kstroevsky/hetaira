import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { MessageItem } from '../api/types'
import { MessageTimeline } from './MessageTimeline'

afterEach(cleanup)

const message = (id: string, more: Partial<MessageItem> = {}): MessageItem => ({
  id,
  external_id: id,
  sender_id: 'p1',
  sender_name: 'Анна',
  sender_initials: 'А',
  sent_at: `2026-01-0${id}T10:00:00`,
  text: `Реплика ${id}`,
  reply_count: 0,
  selected: false,
  ...more,
})

it('narrows the feed to messages with attachments and says which files are missing', () => {
  render(
    <MessageTimeline
      selectedId="1"
      onSelect={vi.fn()}
      messages={[
        message('1'),
        message('2', {
          text: '',
          attachments: [
            { label: 'схема.png', included: true, media_type: 'image/png' },
            { label: 'отчёт.pdf', included: false, media_type: 'application/pdf' },
          ],
        }),
      ]}
    />,
  )
  expect(screen.getByText('Реплика без текста')).toBeVisible()
  expect(screen.getByText('файла нет в экспорте')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Реплики с вложениями' }))
  expect(screen.queryByText('Реплика 1')).not.toBeInTheDocument()
  expect(screen.getByText(/В экспорт попали 1 из 2 вложений/)).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Показать все реплики' }))
  expect(screen.getByText('Реплика 1')).toBeVisible()
})

it('does not pass a loaded part off as the whole archive', () => {
  render(
    <MessageTimeline
      selectedId="1"
      onSelect={vi.fn()}
      messages={[message('1'), message('2')]}
      totalMessageCount={900}
    />,
  )
  expect(screen.getByText('2 из 900')).toBeVisible()
  expect(screen.getByText(/Загружены 2 реплики/)).toBeVisible()
  expect(screen.queryByRole('button', { name: /вложениями/ })).not.toBeInTheDocument()
})
