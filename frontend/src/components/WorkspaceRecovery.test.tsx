import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import App from '../App'

type Row = { id: string; name: string; message_count: number }

const corpus = (row: Row) => ({
  ...row, language: 'ru', source_type: 'mixed', privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true, created_at: '2026-01-01T00:00:00Z',
  min_sent_at: row.message_count ? '2026-01-01T10:00:00Z' : null,
  max_sent_at: row.message_count ? '2026-03-01T10:00:00Z' : null,
})

let rows: Row[]
let listFails: boolean
let calls: string[]

beforeEach(() => {
  rows = []
  listFails = false
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    if (url === '/api/corpora' && init?.method === 'POST') {
      rows = [{ id: 'new', name: JSON.parse(String(init.body)).name, message_count: 0 }]
      return Response.json(corpus(rows[0]), { status: 201 })
    }
    if (url === '/api/corpora')
      return listFails ? new Response('', { status: 502 }) : Response.json(rows.map(corpus))
    // Every archive refuses to open: only the recovery screen is under test
    return Response.json({ detail: 'no corpus available' }, { status: 404 })
  }))
})

afterEach(() => {
  cleanup()
  window.history.replaceState(null, '', '/')
})

const open = (search = '') => {
  window.history.replaceState(null, '', `/${search}`)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App />
    </QueryClientProvider>,
  )
}

it('leads from a link to a deleted archive to one that exists', async () => {
  rows = [
    { id: 'empty', name: 'Черновик', message_count: 0 },
    { id: 'full', name: 'Рабочий чат', message_count: 21 },
  ]
  open('?view=group&corpus=gone')
  expect(await screen.findByRole('heading', { name: 'Этого архива больше нет' })).toBeVisible()
  expect(screen.queryByText(/no corpus available/)).toBeNull()

  // Archives with messages come first
  const buttons = screen.getAllByRole('button')
  expect(buttons[0]).toHaveTextContent('Рабочий чат21 сообщение с января 2026 по март 2026')
  expect(buttons[1]).toHaveTextContent('ЧерновикПока без сообщений')

  fireEvent.click(buttons[0])
  await waitFor(() => expect(calls).toContain('GET /api/workspace?corpus_id=full'))
  expect(new URL(window.location.href).searchParams.get('corpus')).toBe('full')
})

it('offers to fill an archive that has no messages', async () => {
  rows = [{ id: 'empty', name: 'Черновик', message_count: 0 }]
  open()
  expect(
    await screen.findByRole('heading', { name: 'В архиве «Черновик» пока нет сообщений' }),
  ).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Загрузить сообщения' }))
  expect(await screen.findByRole('dialog')).toBeVisible()
})

it('creates the first archive instead of loading forever', async () => {
  open()
  expect(await screen.findByRole('heading', { name: 'Архивов пока нет' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Создать архив' }))
  expect(
    await screen.findByRole('heading', { name: 'В архиве «Новый архив» пока нет сообщений' }),
  ).toBeVisible()
})

it('retries when the list of archives does not load', async () => {
  listFails = true
  open()
  expect(await screen.findByRole('heading', { name: 'Список архивов не загрузился' })).toBeVisible()
  expect(screen.getByText('HTTP 502')).toBeInTheDocument()

  listFails = false
  rows = [{ id: 'full', name: 'Рабочий чат', message_count: 21 }]
  fireEvent.click(screen.getByRole('button', { name: 'Попробовать ещё раз' }))
  expect(await screen.findByRole('heading', { name: 'Архив «Рабочий чат» не открылся' })).toBeVisible()
})
