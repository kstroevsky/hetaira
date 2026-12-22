import {
  Beaker,
  BookOpen,
  Database,
  GitFork,
  Braces,
  GitMerge,
  Activity,
  Network,
  Calculator,
  ShieldCheck,
  TestTubeDiagonal,
  LayoutDashboard,
  Tags,
  Fingerprint,
  Users,
  Waypoints,
  ListChecks,
  Share2,
  Handshake,
  Lightbulb,
  Compass,
} from 'lucide-react'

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

const methodItems = [
  { label: 'Разметка', icon: Tags },
  { label: 'Граф диалога', icon: GitFork },
  { label: 'Лингвистика', icon: Braces },
  { label: 'Аргументы', icon: GitMerge },
  { label: 'Идентичность', icon: Fingerprint },
  { label: 'Позиции', icon: Waypoints },
  { label: 'Исходы', icon: ListChecks },
  { label: 'Потоки знаний', icon: Share2 },
  { label: 'Динамика', icon: Activity },
  { label: 'Состояния', icon: Activity },
  { label: 'Сети', icon: Network },
  { label: 'Статистика', icon: Calculator },
  { label: 'Надёжность', icon: ShieldCheck },
  { label: 'Возможности', icon: ListChecks },
  { label: 'Эксперименты', icon: TestTubeDiagonal },
]

export type NavigationMode = 'pilot' | 'legacy'

type SidebarProps = {
  active: string
  onChange: (value: string) => void
  navMode?: NavigationMode
  onToggleNavMode?: () => void
}

export function Sidebar({
  active,
  onChange,
  navMode = 'pilot',
  onToggleNavMode,
}: SidebarProps) {
  const primaryItems = navMode === 'legacy' ? legacyPrimaryItems : pilotPrimaryItems

  return (
    <aside className="sidebar" aria-label="Основная навигация">
      <div className="brand">
        <Beaker aria-hidden="true" />
        <span>Hetaira</span>
      </div>
      <nav>
        {primaryItems.map(({ label, icon: Icon }) => (
          <button
            aria-label={label}
            className={active === label ? 'nav-item active' : 'nav-item'}
            key={label}
            onClick={() => onChange(label)}
            type="button"
          >
            <Icon aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
        <div className="sidebar-section-label">Методы и проверка</div>
        {methodItems.map(({ label, icon: Icon }) => (
          <button
            aria-label={label}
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
      </nav>
      {onToggleNavMode ? (
        <div className="sidebar-bottom">
          <button
            className="nav-item sidebar-mode-toggle"
            type="button"
            aria-pressed={navMode === 'legacy'}
            onClick={onToggleNavMode}
          >
            <Compass aria-hidden="true" />
            <span>{navMode === 'pilot' ? 'Классический режим' : 'Режим Hetaira (пилот)'}</span>
          </button>
        </div>
      ) : null}
    </aside>
  )
}
