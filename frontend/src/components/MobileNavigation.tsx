import {
  ArrowLeftRight,
  BookOpen,
  ChevronRight,
  Database,
  HelpCircle,
  LayoutDashboard,
  Lock,
  Moon,
  MoreHorizontal,
  Split,
  Sun,
  Users,
  Workflow,
} from 'lucide-react'
import { useState } from 'react'

import type { ThemeMode } from '../hooks/useTheme'
import { Dialog } from './dialogs/Dialog'
import { METHOD_GROUPS, type NavigationMode } from './Sidebar'

type MobileNavigationProps = {
  active: string
  navMode: NavigationMode
  theme: ThemeMode
  onNavigate: (target: string) => void
  onToggleTheme: () => void
  onToggleNavMode: () => void
}

const ARCHIVE_TABS = [
  { key: 'Корпусы', label: 'Корпусы', icon: Database },
  { key: 'Исследования', label: 'Исследования', icon: BookOpen },
]
const PILOT_TABS = [
  { key: 'Обзор', label: 'Обзор', icon: LayoutDashboard },
  { key: 'Участники', label: 'Участники', icon: Users },
  { key: 'Отношения', label: 'Отношения', icon: ArrowLeftRight },
  { key: 'Идеи и споры', label: 'Идеи', icon: Split },
]
const REFERENCE_SECTIONS = [
  { key: 'Методы и проверка', label: 'Методы и проверка', icon: Workflow },
  { key: 'Как читать', label: 'Как читать', icon: HelpCircle },
]

export function MobileNavigation({
  active,
  navMode,
  theme,
  onNavigate,
  onToggleTheme,
  onToggleNavMode,
}: MobileNavigationProps) {
  const [menuOpen, setMenuOpen] = useState(false)
  const tabs = navMode === 'legacy' ? ARCHIVE_TABS : PILOT_TABS
  const sections =
    navMode === 'legacy' ? REFERENCE_SECTIONS : [...ARCHIVE_TABS, ...REFERENCE_SECTIONS]
  const isMoreActive = !tabs.some((tab) => tab.key === active)
  const activeGroup = METHOD_GROUPS.findIndex(({ items }) =>
    items.some(({ label }) => label === active),
  )

  const handleSelect = (target: string) => {
    setMenuOpen(false)
    onNavigate(target)
  }

  return (
    <>
      {menuOpen ? (
        <Dialog
          title="Все разделы"
          size="sm"
          onClose={() => setMenuOpen(false)}
          why={
            <span className="privacy-state" title="Обработка только на компьютере, где запущена Hetaira">
              <Lock aria-hidden="true" size={14} />
              LOCAL ONLY
            </span>
          }
          actions={
            <button
              type="button"
              className="mm-mode"
              onClick={() => {
                setMenuOpen(false)
                onToggleNavMode()
              }}
            >
              {navMode === 'pilot' ? 'Классический режим' : 'Режим Hetaira (пилот)'}
            </button>
          }
        >
          <nav className="mm" aria-label="Остальные разделы">
            {sections.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                type="button"
                className="mm-item"
                aria-current={active === key ? 'page' : undefined}
                onClick={() => handleSelect(key)}
              >
                <Icon aria-hidden="true" size={20} />
                {label}
              </button>
            ))}
            <button type="button" className="mm-item" onClick={onToggleTheme}>
              {theme === 'dark' ? (
                <Sun aria-hidden="true" size={20} />
              ) : (
                <Moon aria-hidden="true" size={20} />
              )}
              {theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
            </button>
          </nav>
          {METHOD_GROUPS.map(({ group, items }, index) => (
            <details key={group} className="mm-group" open={index === (activeGroup < 0 ? 1 : activeGroup)}>
              <summary>
                <ChevronRight aria-hidden="true" size={16} />
                <span>{group}</span>
                <small>{items.length}</small>
              </summary>
              {items.map(({ label, subtitle }) => (
                <button
                  key={label}
                  type="button"
                  className="mm-method"
                  aria-label={label}
                  aria-current={active === label ? 'page' : undefined}
                  onClick={() => handleSelect(label)}
                >
                  <span>{label}</span>
                  <small>{subtitle}</small>
                </button>
              ))}
            </details>
          ))}
        </Dialog>
      ) : null}

      <nav className="mobile-bnav" aria-label="Нижняя навигация">
        {tabs.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            className={active === key ? 'mobile-bnav-btn active' : 'mobile-bnav-btn'}
            aria-current={active === key ? 'page' : undefined}
            onClick={() => handleSelect(key)}
          >
            <Icon aria-hidden="true" size={21} />
            <span>{label}</span>
          </button>
        ))}
        <button
          type="button"
          className={isMoreActive ? 'mobile-bnav-btn active' : 'mobile-bnav-btn'}
          aria-haspopup="dialog"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen(true)}
        >
          <MoreHorizontal aria-hidden="true" size={21} />
          <span>Ещё</span>
        </button>
      </nav>
    </>
  )
}
