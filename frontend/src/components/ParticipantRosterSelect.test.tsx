import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { ParticipantRosterSelect } from './ParticipantRosterSelect'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderSelect(value = '', onChange = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return {
    onChange,
    ...render(
      <QueryClientProvider client={client}>
        <ParticipantRosterSelect
          corpusId="corp-1"
          snapshotId="snap-1"
          value={value}
          onChange={onChange}
          label="Первый участник"
        />
      </QueryClientProvider>,
    ),
  }
}

it('lists corpus participants by display name and reports the chosen id', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      expect(url).toContain('/api/corpora/corp-1/participants')
      expect(url).toContain('snapshot_id=snap-1')
      return Response.json({
        corpus_id: 'corp-1',
        snapshot_id: 'snap-1',
        participants: [
          {
            id: 'p-aaa111',
            display_name: 'Анна',
            initials: 'А',
            snapshot_message_count: 4,
            linked_accounts_count: 1,
            live_claim_count: 0,
          },
          {
            id: 'p-bbb222',
            display_name: '',
            initials: '?',
            snapshot_message_count: 1,
            linked_accounts_count: 1,
            live_claim_count: 0,
          },
        ],
      })
    }),
  )
  const onChange = vi.fn()
  renderSelect('', onChange)
  const select = await waitFor(() => {
    const control = screen.getByLabelText('Первый участник')
    expect(control.tagName).toBe('SELECT')
    return control
  })
  expect(screen.getByRole('option', { name: 'Анна' })).toBeTruthy()
  expect(screen.getByRole('option', { name: 'Участник без имени (p-bbb2)' })).toBeTruthy()
  fireEvent.change(select, { target: { value: 'p-aaa111' } })
  expect(onChange).toHaveBeenCalledWith('p-aaa111')
})

it('falls back to manual id entry when the roster is empty or missing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('missing', { status: 404 })),
  )
  const onChange = vi.fn()
  renderSelect('', onChange)
  const input = await screen.findByLabelText('Первый участник')
  await waitFor(() => {
    expect(input.tagName).toBe('INPUT')
  })
  expect(screen.getByText(/можно указать идентификатор вручную/)).toBeTruthy()
  fireEvent.change(input, { target: { value: 'person-a' } })
  expect(onChange).toHaveBeenCalledWith('person-a')
})

it('falls back to manual id entry when the roster query fails even if extra options exist', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('roster unavailable', { status: 500 })),
  )
  const onChange = vi.fn()
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={client}>
      <ParticipantRosterSelect
        corpusId="corp-1"
        snapshotId="snap-1"
        value=""
        onChange={onChange}
        label="Собеседник для ходов IPC"
        extraOptions={[{ id: 'p-2', label: 'p-2' }]}
      />
    </QueryClientProvider>,
  )
  const input = await waitFor(() => {
    const control = screen.getByLabelText('Собеседник для ходов IPC')
    expect(control.tagName).toBe('INPUT')
    return control
  })
  fireEvent.change(input, { target: { value: 'p-2' } })
  expect(onChange).toHaveBeenCalledWith('p-2')
})
