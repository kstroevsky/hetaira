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
    items: [
      { label: 'Разметка', icon: Tags },
      { label: 'Граф диалога', icon: GitFork },
      { label: 'Лингвистика', icon: Braces },
      { label: 'Идентичность', icon: Fingerprint },
    ],
  },
  {
    group: 'Позиции и аргументы',
    items: [
      { label: 'Аргументы', icon: GitMerge },
      { label: 'Позиции', icon: Waypoints },
      { label: 'Исходы', icon: ListChecks },
      { label: 'Потоки знаний', icon: Share2 },
    ],
  },
  {
    group: 'Динамика и сети',
    items: [
      { label: 'Динамика', icon: Activity },
      { label: 'Состояния', icon: Activity },
      { label: 'Сети', icon: Network },
      { label: 'Статистика', icon: Calculator },
    ],
  },
  {
    group: 'Проверка и надёжность',
    items: [
      { label: 'Надёжность', icon: ShieldCheck },
      { label: 'Возможности', icon: ListChecks },
      { label: 'Эксперименты', icon: TestTubeDiagonal },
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
}

export function Sidebar({
  active,
  onChange,
  navMode = 'pilot',
  onToggleNavMode,
  theme = 'light',
  onToggleTheme,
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

          {METHOD_GROUPS.map(({ group, items }) => (
            <div key={group}>
              <div className="sidebar-section-label">{group}</div>
              {items.map(({ label, icon: Icon }) => (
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
                  <Icon aria-hidden="true" />
                  <span>{label}</span>
                </button>
              ))}
            </div>
          ))}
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
