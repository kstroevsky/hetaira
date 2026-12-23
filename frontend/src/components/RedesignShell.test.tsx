import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { EvidenceBasketTray } from './EvidenceBasketTray'
import { MobileNavigation } from './MobileNavigation'
import { RunStrip } from './RunStrip'
import { Sidebar } from './Sidebar'
import {
  CollapsibleFold,
  EpistemicMark,
  MarkLegend,
  RangeBar,
  UnitSquares,
  ValiditySteps,
} from './ui/EpistemicMarks'

afterEach(() => {
  cleanup()
  document.documentElement.removeAttribute('data-theme')
  window.localStorage.clear()
})

describe('Redesign Shell & Epistemic UI Primitives', () => {
  it('renders grouped Sidebar with theme toggle, Methods Hub button, and How-to-Read entry', () => {
    const onChange = vi.fn()
    const onToggleTheme = vi.fn()
    const onToggleNavMode = vi.fn()

    render(
      <Sidebar
        active="Обзор"
        navMode="pilot"
        theme="light"
        onChange={onChange}
        onToggleTheme={onToggleTheme}
        onToggleNavMode={onToggleNavMode}
      />,
    )

    // Away from the methods the list is folded into its hub; inside them it opens
    expect(screen.getByRole('button', { name: 'Методы и проверка' })).toBeVisible()
    expect(screen.queryByText('Источник и язык')).toBeNull()
    for (const props of [{ active: 'Сети' }, { active: 'Корпусы', navMode: 'legacy' as const }]) {
      const { unmount } = render(<Sidebar onChange={onChange} {...props} />)
      expect(screen.getByRole('button', { name: 'Граф диалога' })).toBeVisible()
      unmount()
    }
    cleanup()
    render(
      <Sidebar
        active="Методы и проверка"
        navMode="pilot"
        theme="light"
        onChange={onChange}
        onToggleTheme={onToggleTheme}
        onToggleNavMode={onToggleNavMode}
      />,
    )
    expect(screen.getByText('Источник и язык')).toBeVisible()
    expect(screen.getByText('Ход разговора')).toBeVisible()
    expect(screen.getByText('Время и структура')).toBeVisible()
    expect(screen.getByText('Проверка метода')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Как читать' })).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Включить тёмную тему' }))
    expect(onToggleTheme).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Методы и проверка' }))
    expect(onChange).toHaveBeenCalledWith('Методы и проверка')

    fireEvent.click(screen.getByRole('button', { name: 'Как читать' }))
    expect(onChange).toHaveBeenCalledWith('Как читать')
  })

  it('renders floating EvidenceBasketTray with accessible composer & thread actions', () => {
    const onOpenComposer = vi.fn()
    const onOpenThreadComposer = vi.fn()

    render(
      <EvidenceBasketTray
        items={[
          {
            corpus_id: 'c1',
            snapshot_id: 's1',
            message_id: 'm1',
            revision_id: 'r1',
            sender_name: 'Елена М.',
            sent_at: '2025-03-01T10:00:00Z',
            excerpt: 'Проверяем цитату участника',
            role: 'support',
            rationale: '',
          },
        ]}
        onOpenComposer={onOpenComposer}
        onOpenThreadComposer={onOpenThreadComposer}
      />,
    )

    expect(screen.getByText('1 реплика')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /Корзина доказательств \(1\)/i }))
    expect(onOpenComposer).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Собрать ветку спора' }))
    expect(onOpenThreadComposer).toHaveBeenCalledTimes(1)
  })

  it('renders RunStrip progressbar while running and manifest hash', () => {
    render(
      <RunStrip
        run={{
          id: 'run-12345678',
          snapshot_id: 's1',
          run_type: 'observatory-overview',
          status: 'running',
          progress: 0.64,
          configuration: {},
          started_at: '2025-03-01T10:00:00Z',
          completed_at: null,
          error: null,
        }}
        messageCount={89}
        manifestHash="26249b74c8130000"
      />,
    )

    const bar = screen.getByRole('progressbar', { name: 'Прогресс расчёта' })
    expect(bar).toHaveAttribute('aria-valuenow', '64')
    expect(screen.getByText(/26249b74c8/)).toBeVisible()
  })

  it('renders MobileNavigation bottom tabs and expandable More sheet', () => {
    const onNavigate = vi.fn()
    const onToggleTheme = vi.fn()
    const onToggleNavMode = vi.fn()

    render(
      <MobileNavigation
        active="Обзор"
        navMode="pilot"
        theme="light"
        onNavigate={onNavigate}
        onToggleTheme={onToggleTheme}
        onToggleNavMode={onToggleNavMode}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Ещё' }))
    expect(screen.getByRole('dialog', { name: 'Все разделы' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Граф диалога' }))
    expect(onNavigate).toHaveBeenCalledWith('Граф диалога')
    expect(screen.queryByRole('dialog')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Ещё' }))
    fireEvent.click(screen.getByRole('button', { name: 'Как читать' }))
    expect(onNavigate).toHaveBeenCalledWith('Как читать')

    fireEvent.click(screen.getByRole('button', { name: 'Ещё' }))
    fireEvent.click(screen.getByRole('button', { name: 'Классический режим' }))
    expect(onToggleNavMode).toHaveBeenCalledTimes(1)
  })

  it('keeps the phone bottom bar to the archive sections in the classic mode', () => {
    render(
      <MobileNavigation
        active="Корпусы"
        navMode="legacy"
        theme="light"
        onNavigate={vi.fn()}
        onToggleTheme={vi.fn()}
        onToggleNavMode={vi.fn()}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Обзор' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Корпусы' })).toHaveAttribute('aria-current', 'page')
    fireEvent.click(screen.getByRole('button', { name: 'Ещё' }))
    expect(screen.getByRole('button', { name: 'Режим Hetaira (пилот)' })).toBeVisible()
  })

  it('renders EpistemicMark grammar, UnitSquares, RangeBar, ValiditySteps, and CollapsibleFold', () => {
    render(
      <div>
        <MarkLegend />
        <EpistemicMark kind="hatched" showLabel={true} label="Нет данных" />
        <UnitSquares
          items={[{ kind: 'solid' }, { kind: 'hollow' }, { kind: 'hatched' }]}
          label="3 элемента"
        />
        <RangeBar value={0.4} upperBound={0.75} label="Доля ответов" />
        <ValiditySteps
          steps={[
            { label: 'Расчёт', detail: 'Выполнен', state: 'done' },
            { label: 'Сверка', detail: 'Частично', state: 'provisional' },
            { label: 'Валидация', detail: 'Не пройдена', state: 'pending' },
          ]}
        />
        <CollapsibleFold title="Детали" takeaway="Краткий итог">
          <p>Скрытый блок</p>
        </CollapsibleFold>
      </div>,
    )

    expect(screen.getByText('Нет данных')).toBeVisible()
    expect(screen.getByRole('img', { name: '3 элемента' })).toBeVisible()
    expect(screen.getByRole('img', { name: 'Доля ответов' })).toBeVisible()
    expect(screen.getByText('Краткий итог')).toBeVisible()
  })
})
