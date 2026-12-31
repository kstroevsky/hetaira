import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { HowToReadView } from './guide/HowToReadView'
import { MethodsHubView } from './MethodsHubView'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('Slice 2: Methods Map Hub & How-to-Read Interactive Explainers', () => {
  it('renders all 4 method groups in MethodsHubView, highlights stale methods, and navigates on click', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          corpus_id: 'c1',
          snapshot_id: 's1',
          status: 'idle',
          calculated_run_types: ['linguistic-analysis', 'conversation-graph', 'reasoning-graph'],
          stale_run_types: ['linguistic-analysis', 'conversation-graph'],
          queued_run_types: [],
          completed_run_types: [],
          current_run_type: null,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    const onOpenMethod = vi.fn()
    const onOpenGuide = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })

    render(
      <QueryClientProvider client={qc}>
        <MethodsHubView
          corpusId="c1"
          snapshotId="s1"
          onOpenMethod={onOpenMethod}
          onOpenGuide={onOpenGuide}
        />
      </QueryClientProvider>,
    )

    expect(screen.getByRole('heading', { name: 'Методы и проверка' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Что именно написано?' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Кто кому и что ответил?' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Что меняется?' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Можно ли этому верить?' })).toBeVisible()

    expect((await screen.findAllByLabelText('Устарело')).length).toBeGreaterThanOrEqual(2)

    fireEvent.click(screen.getByRole('button', { name: /Лингвистика Токены/i }))
    expect(onOpenMethod).toHaveBeenCalledWith('Лингвистика')

    fireEvent.click(screen.getByRole('button', { name: /Как читать графики и знаки/i }))
    expect(onOpenGuide).toHaveBeenCalledTimes(1)

    // «Разметка» is made by hand: no run builds it, so it must not read as a missing calculation
    expect(screen.getByRole('button', { name: /Разметка Слепая.*Расчёт не нужен/ })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Позиции, слой «Измерения»' }))
    expect(onOpenMethod).toHaveBeenLastCalledWith('Позиции')
  })

  it('switches across all 6 HowToReadView chapters and drives live UTF-16 & Kitagawa sliders', () => {
    const onSelectChapter = vi.fn()
    const onNavigate = vi.fn()

    const { rerender } = render(
      <HowToReadView
        chapter="signs"
        onSelectChapter={onSelectChapter}
        onNavigate={onNavigate}
      />,
    )

    expect(screen.getByText('Неизвестное никогда не становится нулём')).toBeVisible()
    expect(screen.getByText('Процентный пункт')).toBeVisible()
    expect(screen.getByText('Коэффициент Джини')).toBeVisible()

    fireEvent.click(screen.getByRole('tab', { name: 'От вывода к тексту' }))
    expect(onSelectChapter).toHaveBeenCalledWith('chain')

    // Chapter 2: Chain & UTF-16 emoji offset slider
    rerender(
      <HowToReadView
        chapter="chain"
        onSelectChapter={onSelectChapter}
        onNavigate={onNavigate}
      />,
    )
    expect(screen.getByTestId('utf16-range')).toHaveTextContent('16–18')
    fireEvent.click(screen.getByRole('button', { name: 'После эмодзи' }))
    expect(screen.getByTestId('utf16-range')).toHaveTextContent('25–26')

    // Chapter 3: Kitagawa composition & missingness bounds sliders
    rerender(
      <HowToReadView
        chapter="kitagawa"
        onSelectChapter={onSelectChapter}
        onNavigate={onNavigate}
      />,
    )
    const initialTotal = screen.getByTestId('kitagawa-total').textContent
    fireEvent.click(screen.getByRole('button', { name: 'Проверяют как раньше' }))
    expect(screen.getByTestId('kitagawa-total').textContent).not.toBe(initialTotal)

    // Push unknownEarly high so missingness bounds cross zero
    fireEvent.change(screen.getByLabelText('Неизвестно раньше'), { target: { value: '12' } })
    expect(screen.getByTestId('missing-verdict')).toHaveTextContent(/дошла до нуля или ниже/i)

    // Chapters 4, 5, 6 render cleanly
    rerender(
      <HowToReadView
        chapter="snapshots"
        onSelectChapter={onSelectChapter}
        onNavigate={onNavigate}
      />,
    )
    expect(screen.getByText('Новый импорт ложится рядом, а не поверх')).toBeVisible()

    rerender(
      <HowToReadView
        chapter="authors"
        onSelectChapter={onSelectChapter}
        onNavigate={onNavigate}
      />,
    )
    expect(screen.getByText('Чего программа не делает')).toBeVisible()

    rerender(
      <HowToReadView
        chapter="protocols"
        onSelectChapter={onSelectChapter}
        onNavigate={onNavigate}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Открыть разметку' }))
    expect(onNavigate).toHaveBeenCalledWith('Разметка')
  })
})
