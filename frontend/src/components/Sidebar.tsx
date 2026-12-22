import { useQuery } from '@tanstack/react-query'
import {
  Activity,
  BookOpen,
  Braces,
  Calculator,
  Compass,
  Database,
  Fingerprint,
  GitFork,
  GitMerge,
  Handshake,
  HelpCircle,
  LayoutDashboard,
  Lightbulb,
  ListChecks,
  Map,
  Moon,
  Network,
  Share2,
  ShieldCheck,
  Sun,
  Tags,
  TestTubeDiagonal,
  Users,
  Waypoints,
} from 'lucide-react'

import { fetchRecalculationStatus } from '../api/client'
import type { ThemeMode } from '../hooks/useTheme'
import { HetairaLogo } from './ui/HetairaLogo'

const pilotPrimaryItems = [
  { label: 'Обзор', icon: LayoutDashboard },
  { label: 'Участники', icon: Users },
  { label: 'Отношения', icon: Handshake },
  { label: 'Идеи и споры', icon: Lightbulb },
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
  navMode?: NavigationMode
  onToggleNavMode?: () => void
  theme?: ThemeMode
  onToggleTheme?: () => void
  corpusId?: string
  snapshotId?: string
}

function SidebarMethodList({
  active,
  onChange,
  corpusId,
  snapshotId,
}: {
  active: string
  onChange: (value: string) => void
  corpusId?: string
  snapshotId?: string
}) {
  const statusQuery = useQuery({
    queryKey: ['recalculation-status', corpusId ?? '', snapshotId || 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId!, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
  })
  const staleSet = new Set(statusQuery.data?.stale_run_types ?? [])
  const calcSet = new Set(statusQuery.data?.calculated_run_types ?? [])
  const hasStatus = Boolean(statusQuery.data)

  return (
    <>
      {METHOD_GROUPS.map(({ group, items }) => (
        <div key={group}>
          <div className="sidebar-section-label">{group}</div>
          {items.map(({ label, runType }) => {
            const isAlwaysReady = runType === 'capabilities' || runType === 'recovery-laboratory'
            const statusKind = isAlwaysReady
              ? 'ok'
              : staleSet.has(runType)
                ? 'old'
                : hasStatus && !calcSet.has(runType)
                  ? 'no'
                  : 'ok'
            const statusTitle =
              statusKind === 'old'
                ? 'Устарело'
                : statusKind === 'no'
                  ? 'Нет расчёта'
                  : 'Рассчитано'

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
                type="button"
              >
                <span>{label}</span>
                <i className={`hx-st ${statusKind}`} title={statusTitle} aria-hidden="true" />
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
  navMode = 'pilot',
  onToggleNavMode,
  theme = 'light',
  onToggleTheme,
  corpusId,
  snapshotId,
}: SidebarProps) {
  const primaryItems = navMode === 'legacy' ? legacyPrimaryItems : pilotPrimaryItems
  const homeNav = navMode === 'legacy' ? 'Корпусы' : 'Обзор'

  return (
    <aside className="sidebar" aria-label="Основная навигация">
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

      <nav>
        {primaryItems.map(({ label, icon: Icon }) => (
          <button
            aria-label={label}
            aria-current={active === label ? 'page' : undefined}
            className={active === label ? 'nav-item active' : 'nav-item'}
            key={label}
            onClick={() => onChange(label)}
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
            className={active === 'Методы и проверка' ? 'nav-item active' : 'nav-item'}
            onClick={() => onChange('Методы и проверка')}
          >
            <Map aria-hidden="true" />
            <span>Методы и проверка</span>
          </button>

          {corpusId ? (
            <SidebarMethodList
              active={active}
              onChange={onChange}
              corpusId={corpusId}
              snapshotId={snapshotId}
            />
          ) : (
            METHOD_GROUPS.map(({ group, items }) => (
              <div key={group}>
                <div className="sidebar-section-label">{group}</div>
                {items.map(({ label }) => (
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
                    type="button"
                  >
                    <span>{label}</span>
                  </button>
                ))}
              </div>
            ))
          )}
        </div>
      </nav>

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
