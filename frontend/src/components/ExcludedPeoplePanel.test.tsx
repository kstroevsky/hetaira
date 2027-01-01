import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import * as idbCache from '../api/idbCache'
import type { Corpus } from '../api/types'
import { ExcludedPeoplePanel } from './ExcludedPeoplePanel'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const corpus = {
  id: 'c-old',
  name: 'Старый архив',
  language: 'ru',
  source_type: 'mixed',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2026-01-01T00:00:00Z',
} as Corpus

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/excluded-people' && (!init?.method || init.method === 'GET')) {
        return Response.json([
          {
            id: 'ex-1',
            external_id: 'user101',
            created_at: '2026-01-01T00:00:00Z',
            checked_corpus_ids: [],
          },
        ])
      }
      if (url === '/api/excluded-people' && init?.method === 'POST') {
        return Response.json({
          stored: [
            {
              id: 'ex-2',
              external_id: 'user202',
              created_at: '2026-01-02T00:00:00Z',
              checked_corpus_ids: [],
            },
          ],
          skipped: [],
        })
      }
      if (url === '/api/excluded-people/ex-1/places') {
        return Response.json({
          id: 'ex-1',
          external_id: 'user101',
          finished: false,
          incomplete_reason: 'Не закончено: старый архив нельзя проверить',
          places: [
            {
              corpus_id: 'c-old',
              corpus_name: 'Старый архив',
              message_count: 2,
              reaction_count: 3,
              cannot_verify: true,
              cannot_verify_note: 'нельзя проверить',
              checked: false,
              is_date_slice: false,
            },
          ],
        })
      }
      if (url === '/api/excluded-people/ex-1/checked' && init?.method === 'POST') {
        return Response.json({
          id: 'ex-1',
          external_id: 'user101',
          finished: false,
          incomplete_reason: null,
          places: [
            {
              corpus_id: 'c-old',
              corpus_name: 'Старый архив',
              message_count: 2,
              cannot_verify: false,
              cannot_verify_note: null,
              checked: true,
              is_date_slice: false,
            },
          ],
        })
      }
      return Response.json({ detail: 'unexpected' }, { status: 500 })
    }),
  )
})

it('shows the Russian checklist and the unfinished note', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  expect(await screen.findByText('Не закончено: старый архив нельзя проверить')).toBeVisible()
  expect(screen.getByText(/сообщений: 2 · реакций: 3/)).toBeVisible()
  expect(screen.getByText('Импортируйте JSON-экспорт в новый корпус.')).toBeVisible()
  expect(screen.getByText(/резервные копии тоже остаются/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Удалить этот корпус' }))
  expect(screen.getByRole('button', { name: 'Подтвердить удаление' })).toBeVisible()
  expect(
    screen.getByText('Вместе с корпусом уйдут связи аккаунтов, сохранённые исследования и заметки.'),
  ).toBeVisible()
})

it('invalidates Wave 4/6 profile and tone queries after excluding a person', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const seeded = [
    ['group-portrait', 'c-old', 'snap-1'],
    ['relationship-pairs', 'c-old', 'snap-1'],
    ['relationship-pair-atlas', 'c-old', 'snap-1'],
    ['observatory', 'c-old'],
    ['profile-settings', 'c-old', 'p-1'],
    ['tone-overview', 'c-old', 'snap-1', ''],
    ['person-profile', 'c-old', 'p-1', 'snap-1'],
    ['psych-tier1', 'c-old', 'p-1', 'snap-1'],
    ['cpie-queue', 'c-old', 'snap-1'],
    ['experimental-lab', 'c-old', 'e1', 'snap-1', 'p-1'],
  ] as const
  for (const queryKey of seeded) {
    client.setQueryData(queryKey, { corpus_id: 'c-old', stale: false })
  }
  const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
  const notifySpy = vi.spyOn(idbCache, 'notifyCorpusInvalidated')
  render(
    <QueryClientProvider client={client}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  fireEvent.change(screen.getByLabelText('Номер участника'), { target: { value: '202' } })
  fireEvent.click(screen.getByRole('button', { name: 'Исключить из следующих импортов' }))
  await waitFor(() => {
    const keys = invalidateSpy.mock.calls.map((call) => JSON.stringify(call[0]?.queryKey ?? call[0]))
    expect(keys.some((key) => key.includes('excluded-people'))).toBe(true)
    expect(keys.some((key) => key.includes('person-profile'))).toBe(true)
    expect(keys.some((key) => key.includes('tone-stance'))).toBe(true)
    expect(keys.some((key) => key.includes('psych-tier1'))).toBe(true)
    expect(keys.some((key) => key.includes('cpie-queue'))).toBe(true)
    expect(keys.some((key) => key.includes('experimental-lab'))).toBe(true)
    expect(keys.some((key) => key.includes('group-portrait'))).toBe(true)
    expect(keys.some((key) => key.includes('relationship-pairs'))).toBe(true)
    expect(keys.some((key) => key.includes('observatory'))).toBe(true)
    for (const queryKey of seeded) {
      expect(client.getQueryState(queryKey)?.isInvalidated).toBe(true)
    }
    expect(notifySpy).toHaveBeenCalledWith(client, 'c-old')
  })
})

it('adds a person by number', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  fireEvent.change(screen.getByLabelText('Номер участника'), { target: { value: '202' } })
  fireEvent.click(screen.getByRole('button', { name: 'Исключить из следующих импортов' }))
  await waitFor(() => {
    expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      '/api/excluded-people',
      expect.objectContaining({ method: 'POST' }),
    )
  })
})

it('shows a Russian error when the places list does not load', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/excluded-people' && (!init?.method || init.method === 'GET')) {
        return Response.json([
          {
            id: 'ex-1',
            external_id: 'user101',
            created_at: '2026-01-01T00:00:00Z',
            checked_corpus_ids: [],
          },
        ])
      }
      if (url === '/api/excluded-people/ex-1/places') {
        return Response.json({ detail: 'Не удалось прочитать места' }, { status: 500 })
      }
      return Response.json({ detail: 'unexpected' }, { status: 500 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Не удалось загрузить список мест, где человек ещё есть',
  )
  expect(screen.queryByText('Список мест пуст. Удаление из архивов закончено.')).toBeNull()
})

it('shows a Russian error when deleting an archive fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/excluded-people' && (!init?.method || init.method === 'GET')) {
        return Response.json([
          {
            id: 'ex-1',
            external_id: 'user101',
            created_at: '2026-01-01T00:00:00Z',
            checked_corpus_ids: [],
          },
        ])
      }
      if (url === '/api/excluded-people/ex-1/places') {
        return Response.json({
          id: 'ex-1',
          external_id: 'user101',
          finished: false,
          incomplete_reason: null,
          places: [
            {
              corpus_id: 'c-old',
              corpus_name: 'Старый архив',
              message_count: 2,
              cannot_verify: false,
              cannot_verify_note: null,
              checked: false,
              is_date_slice: false,
            },
          ],
        })
      }
      if (url.startsWith('/api/corpora/c-old') && init?.method === 'DELETE') {
        return Response.json({ detail: 'Корпус сейчас занят' }, { status: 409 })
      }
      return Response.json({ detail: 'unexpected' }, { status: 500 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  expect(await screen.findByText('Где человек ещё есть: user101')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Удалить этот корпус' }))
  fireEvent.click(screen.getByRole('button', { name: 'Подтвердить удаление' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось удалить корпус')
  expect(screen.getByText('Где человек ещё есть: user101')).toBeVisible()
  expect(screen.queryByText('Список мест пуст. Удаление из архивов закончено.')).toBeNull()
})

it('shows a plain Russian sentence for a wrong participant number', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/excluded-people' && (!init?.method || init.method === 'GET')) {
        return Response.json([])
      }
      if (url === '/api/excluded-people' && init?.method === 'POST') {
        return Response.json(
          { detail: 'У этого участника нет номера. Найдите его в архиве из JSON.' },
          { status: 422 },
        )
      }
      return Response.json({ detail: 'unexpected' }, { status: 500 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  fireEvent.change(screen.getByLabelText('Номер участника'), { target: { value: 'username:anna' } })
  fireEvent.click(screen.getByRole('button', { name: 'Исключить из следующих импортов' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'У этого участника нет номера. Найдите его в архиве из JSON.',
  )
  expect(screen.getByRole('alert').textContent).not.toMatch(/\{"detail"/)
})

it('shows a Russian error when removing a person or marking a corpus fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/excluded-people' && (!init?.method || init.method === 'GET')) {
        return Response.json([
          {
            id: 'ex-1',
            external_id: 'user101',
            created_at: '2026-01-01T00:00:00Z',
            checked_corpus_ids: [],
          },
        ])
      }
      if (url === '/api/excluded-people/ex-1/places') {
        return Response.json({
          id: 'ex-1',
          external_id: 'user101',
          finished: false,
          incomplete_reason: 'Не закончено: старый архив нельзя проверить',
          places: [
            {
              corpus_id: 'c-old',
              corpus_name: 'Старый архив',
              message_count: 2,
              cannot_verify: true,
              cannot_verify_note: 'нельзя проверить',
              checked: false,
              is_date_slice: false,
            },
          ],
        })
      }
      if (url === '/api/excluded-people/ex-1' && init?.method === 'DELETE') {
        return Response.json({ detail: 'Нельзя убрать сейчас' }, { status: 409 })
      }
      if (url === '/api/excluded-people/ex-1/checked' && init?.method === 'POST') {
        return Response.json({ detail: '{"detail":"raw"}' }, { status: 409 })
      }
      return Response.json({ detail: 'unexpected' }, { status: 500 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ExcludedPeoplePanel corpora={[corpus]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Удаление участника из архива' }))
  expect(await screen.findByText('Где человек ещё есть: user101')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Отметить проверенным' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось отметить архив проверенным')
  expect(screen.getByRole('alert').textContent).not.toMatch(/\{"detail"/)
  expect(screen.getByText('Не закончено: старый архив нельзя проверить')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Убрать из списка' }))
  expect(await screen.findByText('Не удалось убрать человека из списка. Человек может оставаться в архиве.')).toBeVisible()
  expect(screen.getByText('user101')).toBeVisible()
  expect(screen.queryByText('Список мест пуст. Удаление из архивов закончено.')).toBeNull()
})
