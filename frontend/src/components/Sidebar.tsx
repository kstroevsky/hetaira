import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity,
  ArrowLeftRight,
  BookOpen,
  Braces,
  Calculator,
  ChevronDown,
  Compass,
  Database,
  Fingerprint,
  GitFork,
  GitMerge,
  HelpCircle,
  LayoutDashboard,
  ListChecks,
  Moon,
  Network,
  Share2,
  ShieldCheck,
  Split,
  Sun,
  Tags,
  TestTubeDiagonal,
  Users,
  Waypoints,
  Workflow,
} from 'lucide-react'

import { fetchRecalculationStatus } from '../api/client'
import { LIVE_COORDINATION_QUERY } from '../api/queryOptions'
import type { ThemeMode } from '../hooks/useTheme'
import { HetairaLogo } from './ui/HetairaLogo'
import { type MethodStatus, methodStatus, methodStatusTitle, PROTOCOLS } from './ui/methodStatus'
import { pluralRu } from './ui/pluralRu'

const pilotPrimaryItems = [
  { label: 'Обзор', icon: LayoutDashboard },
  { label: 'Участники', icon: Users },
  { label: 'Отношения', icon: ArrowLeftRight },
  { label: 'Идеи и споры', icon: Split },
  { label: 'Корпусы', icon: Database },
  { label: 'Исследования', icon: BookOpen },
]

const legacyPrimaryItems = [
  { label: 'Корпусы', icon: Database },
  { label: 'Исследования', icon: BookOpen },
]

export const METHOD_GROUPS = [
  {
    group: 'Источник и язык',
    question: 'Что именно написано?',
    items: [
      { label: 'Разметка', icon: Tags, runType: 'reference-annotations', subtitle: 'Слепая разметка и эталонные наборы' },
      { label: 'Лингвистика', icon: Braces, runType: 'linguistic-analysis', subtitle: 'Токены, леммы, морфология' },
      { label: 'Идентичность', icon: Fingerprint, runType: 'semantic-identity', subtitle: 'Одно ли это понятие' },
    ],
  },
  {
    group: 'Ход разговора',
    question: 'Кто кому и что ответил?',
    items: [
      { label: 'Граф диалога', icon: GitFork, runType: 'conversation-graph', subtitle: 'Ответы и дискурсивные связи' },
      { label: 'Аргументы', icon: GitMerge, runType: 'reasoning-graph', subtitle: 'Поддержка, возражения, воздержания' },
      { label: 'Позиции', icon: Waypoints, runType: 'stance-trajectories', subtitle: 'Как менялась позиция' },
      { label: 'Исходы', icon: ListChecks, runType: 'outcome-events', subtitle: 'Вопросы, предложения, решения' },
    ],
  },
  {
    group: 'Время и структура',
    question: 'Что меняется?',
    items: [
      { label: 'Потоки знаний', icon: Share2, runType: 'knowledge-flow', subtitle: 'Кто мог увидеть и повторил' },
      { label: 'Динамика', icon: Activity, runType: 'interaction-dynamics', subtitle: 'Скорость ответа и координация' },
      { label: 'Состояния', icon: Activity, runType: 'semantic-state-dynamics', subtitle: 'Темы и сдвиги по месяцам' },
      { label: 'Сети', icon: Network, runType: 'network-sequence-dynamics', subtitle: 'Сообщества и последовательности' },
    ],
  },
  {
    group: 'Проверка метода',
    question: 'Можно ли этому верить?',
    items: [
      { label: 'Статистика', icon: Calculator, runType: 'statistical-synthesis', subtitle: 'Нулевые модели и эффекты' },
      { label: 'Надёжность', icon: ShieldCheck, runType: 'recovery-laboratory', subtitle: 'Лаборатория восстановления' },
      { label: 'Возможности', icon: ListChecks, runType: 'capabilities', subtitle: 'Реестр зрелости методов' },
      { label: 'Эксперименты', icon: TestTubeDiagonal, runType: 'experimental-information-affect', subtitle: 'Методы без научного статуса' },
    ],
  },
] as const

export type NavigationMode = 'pilot' | 'legacy'

type SidebarProps = {
  active: string
  onChange: (value: string) => void
  onPrefetchNav?: (value: string) => void
  onCancelPrefetch?: () => void
  navMode?: NavigationMode
  onToggleNavMode?: () => void
  theme?: ThemeMode
  onToggleTheme?: () => void
  corpusId?: string
  snapshotId?: string
}

const METHOD_LABELS: ReadonlySet<string> = new Set(
  METHOD_GROUPS.flatMap(({ items }) => items.map(({ label }) => label as string)),
)

function SidebarMethods({
  active,
  onChange,
  onPrefetchNav,
  corpusId,
  snapshotId,
  expanded,
}: {
  active: string
  onChange: (value: string) => void
  onPrefetchNav?: (value: string) => void
  corpusId: string
  snapshotId?: string
  expanded: boolean
}) {
  const statusQuery = useQuery({
    queryKey: ['recalculation-status', corpusId, snapshotId || 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId, snapshotId || undefined, signal),
    ...LIVE_COORDINATION_QUERY,
  })
  const status = statusQuery.data
  const stale = new Set(status?.stale_run_types ?? [])
  const calculated = new Set(status?.calculated_run_types ?? [])

  if (!expanded) {
    if (!status) return null
    const calculations = METHOD_GROUPS.flatMap(({ items }) =>
      items.map(({ runType }) => runType as string),
    ).filter((runType) => !PROTOCOLS.has(runType))
    const staleCount = calculations.filter((runType) => stale.has(runType)).length
    const readyCount = calculations.filter((runType) => calculated.has(runType)).length
    const [kind, text] =
      status.status === 'running'
        ? ['old', 'идёт пересчёт']
        : staleCount > 0
          ? [
              'old',
              `${staleCount} ${pluralRu(staleCount, 'расчёт устарел', 'расчёта устарели', 'расчётов устарели')}`,
            ]
          : readyCount === 0
            ? ['no', 'расчётов пока нет']
            : ['ok', `рассчитано ${readyCount} из ${calculations.length}`]
    return (
      <p className="sidebar-methods-status">
        <i className={`hx-st ${kind}`} aria-hidden="true" />
        {text}
      </p>
    )
  }

  return (
    <MethodButtons
      active={active}
      onChange={onChange}
      onPrefetchNav={onPrefetchNav}
      statusOf={(runType) => methodStatus(runType, status)}
    />
  )
}

function MethodButtons({
  active,
  onChange,
  onPrefetchNav,
  statusOf,
}: {
  active: string
  onChange: (value: string) => void
  onPrefetchNav?: (value: string) => void
  statusOf?: (runType: string) => MethodStatus | undefined
}) {
  return (
    <>
      {METHOD_GROUPS.map(({ group, items }) => (
        <div key={group}>
          <div className="sidebar-section-label">{group}</div>
          {items.map(({ label, runType }) => {
            const status = statusOf?.(runType)
            return (
              <button
                aria-label={label}
                aria-current={active === label ? 'page' : undefined}
                className={
                  active === label
                    ? 'nav-item nav-item-secondary active'
                    : 'nav-item nav-item-secondary'
                }
                key={label}
                onClick={() => onChange(label)}
                onMouseEnter={() => onPrefetchNav?.(label)}
                onFocus={() => onPrefetchNav?.(label)}
                type="button"
              >
                <span>{label}</span>
                {status ? (
                  <i className={`hx-st ${status}`} title={methodStatusTitle(runType, status)} aria-hidden="true" />
                ) : null}
              </button>
            )
          })}
        </div>
      ))}
    </>
  )
}

export function Sidebar({
  active,
  onChange,
  onPrefetchNav,
  onCancelPrefetch,
  navMode = 'pilot',
  onToggleNavMode,
  theme = 'light',
  onToggleTheme,
  corpusId,
  snapshotId,
}: SidebarProps) {
  const primaryItems = navMode === 'legacy' ? legacyPrimaryItems : pilotPrimaryItems
  /* The 15 methods are a second level: listed only while the reader is among them. */
  const methodsOpen =
    navMode === 'legacy' || active === 'Методы и проверка' || METHOD_LABELS.has(active)
  const navRef = useRef<HTMLElement>(null)
  const [hidden, setHidden] = useState({ above: false, below: false })
  const measure = useCallback(() => {
    const nav = navRef.current
    if (!nav) return
    const above = nav.scrollTop > 4
    const below = nav.scrollHeight - nav.clientHeight - nav.scrollTop > 4
    setHidden((was) => (was.above === above && was.below === below ? was : { above, below }))
  }, [])
  // The open section is never left out of sight, however it was opened.
  useEffect(() => {
    const nav = navRef.current
    const current = nav?.querySelector<HTMLElement>('[aria-current="page"]')
    if (nav && current) {
      const box = nav.getBoundingClientRect()
      const item = current.getBoundingClientRect()
      const margin = 44
      if (item.bottom > box.bottom - margin) nav.scrollTop += item.bottom - box.bottom + margin
      else if (item.top < box.top + margin) nav.scrollTop -= box.top + margin - item.top
    }
    measure()
  }, [active, methodsOpen, corpusId, measure])
  useEffect(() => {
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [measure])
  const homeNav = navMode === 'legacy' ? 'Корпусы' : 'Обзор'

  return (
    <aside
      className="sidebar"
      aria-label="Основная навигация"
      onMouseLeave={() => onCancelPrefetch?.()}
    >
      <div className="sidebar-top-row">
        <button
          type="button"
          className="brand"
          aria-label="Hetaira — на главную"
          onClick={() => onChange(homeNav)}
        >
          <HetairaLogo size={24} />
          <span>Hetaira</span>
        </button>
        {onToggleTheme ? (
          <button
            type="button"
            className="theme-toggle-btn"
            aria-label={theme === 'dark' ? 'Включить светлую тему' : 'Включить тёмную тему'}
            title={theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
            onClick={onToggleTheme}
          >
            {theme === 'dark' ? (
              <Sun aria-hidden="true" size={18} />
            ) : (
              <Moon aria-hidden="true" size={18} />
            )}
          </button>
        ) : null}
      </div>

      <nav
        ref={navRef}
        onScroll={measure}
        className={`${hidden.above ? 'more-above' : ''} ${hidden.below ? 'more-below' : ''}`.trim() || undefined}
      >
        {primaryItems.map(({ label, icon: Icon }) => (
          <button
            aria-label={label}
            aria-current={active === label ? 'page' : undefined}
            className={active === label ? 'nav-item active' : 'nav-item'}
            key={label}
            onClick={() => onChange(label)}
            onMouseEnter={() => onPrefetchNav?.(label)}
            onFocus={() => onPrefetchNav?.(label)}
            type="button"
          >
            <Icon aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}

        <div className="sidebar-methods-hub">
          <button
            type="button"
            aria-label="Методы и проверка"
            aria-current={active === 'Методы и проверка' ? 'page' : undefined}
            className={
              active === 'Методы и проверка'
                ? 'nav-item sidebar-hub active'
                : 'nav-item sidebar-hub'
            }
            onClick={() => onChange('Методы и проверка')}
            onMouseEnter={() => onPrefetchNav?.('Методы и проверка')}
            onFocus={() => onPrefetchNav?.('Методы и проверка')}
          >
            <Workflow aria-hidden="true" />
            <span>Методы и проверка</span>
          </button>

          {corpusId ? (
            <SidebarMethods
              active={active}
              onChange={onChange}
              onPrefetchNav={onPrefetchNav}
              corpusId={corpusId}
              snapshotId={snapshotId}
              expanded={methodsOpen}
            />
          ) : methodsOpen ? (
            <MethodButtons active={active} onChange={onChange} onPrefetchNav={onPrefetchNav} />
          ) : null}
        </div>
      </nav>

      {hidden.below ? (
        <button
          type="button"
          className="sidebar-more"
          // The hidden items are already in the tab order; this only helps a pointer.
          tabIndex={-1}
          aria-hidden="true"
          onClick={() => {
            const nav = navRef.current
            if (nav) nav.scrollTop = nav.scrollHeight
          }}
        >
          <ChevronDown size={16} />
          Ещё методы
        </button>
      ) : null}
      <div className="sidebar-bottom">
        <button
          type="button"
          aria-label="Как читать"
          aria-current={active === 'Как читать' ? 'page' : undefined}
          className={
            active === 'Как читать'
              ? 'nav-item sidebar-mode-toggle active'
              : 'nav-item sidebar-mode-toggle'
          }
          onClick={() => onChange('Как читать')}
          onMouseEnter={() => onPrefetchNav?.('Как читать')}
          onFocus={() => onPrefetchNav?.('Как читать')}
        >
          <HelpCircle aria-hidden="true" />
          <span>Как читать</span>
        </button>
        {onToggleNavMode ? (
          <button
            className="nav-item sidebar-mode-toggle"
            type="button"
            aria-pressed={navMode === 'legacy'}
            onClick={onToggleNavMode}
          >
            <Compass aria-hidden="true" />
            <span>{navMode === 'pilot' ? 'Классический режим' : 'Режим Hetaira (пилот)'}</span>
          </button>
        ) : null}
      </div>
    </aside>
  )
}
