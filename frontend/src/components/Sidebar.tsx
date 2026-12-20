import {
  BarChart3,
  Beaker,
  BookOpen,
  Database,
  FlaskConical,
  GitFork,
  Braces,
  GitMerge,
  Activity,
  Network,
  Calculator,
  ShieldCheck,
  TestTubeDiagonal,
  HelpCircle,
  LayoutDashboard,
  Play,
  Tags,
  Fingerprint,
  Users,
  Waypoints,
  ListChecks,
  Share2,
} from 'lucide-react'

const items = [
  { label: 'Обзор', icon: LayoutDashboard },
  { label: 'Корпусы', icon: Database },
  { label: 'Участники', icon: Users },
  { label: 'Исследования', icon: BookOpen },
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
  { label: 'Эксперименты', icon: TestTubeDiagonal },
  { label: 'Измерения', icon: BarChart3 },
  { label: 'Гипотезы', icon: FlaskConical },
  { label: 'Запуски', icon: Play },
]

type SidebarProps = {
  active: string
  onChange: (value: string) => void
}

export function Sidebar({ active, onChange }: SidebarProps) {
  return (
    <aside className="sidebar" aria-label="Основная навигация">
      <div className="brand">
        <Beaker aria-hidden="true" />
        <span>Prometheus</span>
      </div>
      <nav>
        {items.map(({ label, icon: Icon }) => (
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
      </nav>
      <div className="sidebar-bottom">
        <button className="nav-item" type="button">
          <HelpCircle aria-hidden="true" />
          <span>Справка</span>
        </button>
      </div>
    </aside>
  )
}
