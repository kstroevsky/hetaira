import {
  ArrowLeftRight,
  BookOpen,
  Compass,
  Database,
  HelpCircle,
  LayoutDashboard,
  Moon,
  MoreHorizontal,
  Split,
  Sun,
  Users,
  Workflow,
  X,
} from 'lucide-react'
import { useState } from 'react'

import type { ThemeMode } from '../hooks/useTheme'
import type { NavigationMode } from './Sidebar'

type MobileNavigationProps = {
  active: string
  navMode: NavigationMode
  theme: ThemeMode
  onNavigate: (target: string) => void
  onToggleTheme: () => void
  onToggleNavMode: () => void
}

const MOBILE_PRIMARY_TABS = [
  { key: 'Обзор', label: 'Обзор', icon: LayoutDashboard },
  { key: 'Участники', label: 'Участники', icon: Users },
  { key: 'Отношения', label: 'Отношения', icon: ArrowLeftRight },
  { key: 'Идеи и споры', label: 'Идеи', icon: Split },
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
  const isMoreActive = !MOBILE_PRIMARY_TABS.some((tab) => tab.key === active)

  const handleSelect = (target: string) => {
    setMenuOpen(false)
    onNavigate(target)
  }

  return (
    <>
      {menuOpen ? (
        <div
          className="mobile-menu-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Дополнительные разделы"
          onClick={(event) => {
            if (event.target === event.currentTarget) setMenuOpen(false)
          }}
        >
          <div className="mobile-menu-sheet">
            <div className="mobile-menu-head">
              <strong>Разделы обсерватории</strong>
              <button
                type="button"
                className="plain-icon"
                aria-label="Закрыть меню"
                onClick={() => setMenuOpen(false)}
              >
                <X aria-hidden="true" size={18} />
              </button>
            </div>
            <div className="mobile-menu-grid">
              <button
                type="button"
                className={active === 'Корпусы' ? 'mobile-menu-btn active' : 'mobile-menu-btn'}
                onClick={() => handleSelect('Корпусы')}
              >
                <Database aria-hidden="true" size={17} />
                <span>Корпусы</span>
              </button>
              <button
                type="button"
                className={active === 'Исследования' ? 'mobile-menu-btn active' : 'mobile-menu-btn'}
                onClick={() => handleSelect('Исследования')}
              >
                <BookOpen aria-hidden="true" size={17} />
                <span>Исследования</span>
              </button>
              <button
                type="button"
                className={active === 'Методы и проверка' ? 'mobile-menu-btn active' : 'mobile-menu-btn'}
                onClick={() => handleSelect('Методы и проверка')}
              >
                <Workflow aria-hidden="true" size={17} />
                <span>Методы (15)</span>
              </button>
              <button
                type="button"
                className={active === 'Как читать' ? 'mobile-menu-btn active' : 'mobile-menu-btn'}
                onClick={() => handleSelect('Как читать')}
              >
                <HelpCircle aria-hidden="true" size={17} />
                <span>Как читать</span>
              </button>
              <button
                type="button"
                className="mobile-menu-btn"
                onClick={onToggleTheme}
              >
                {theme === 'dark' ? (
                  <Sun aria-hidden="true" size={17} />
                ) : (
                  <Moon aria-hidden="true" size={17} />
                )}
                <span>{theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}</span>
              </button>
              <button
                type="button"
                className="mobile-menu-btn"
                onClick={() => {
                  setMenuOpen(false)
                  onToggleNavMode()
                }}
              >
                <Compass aria-hidden="true" size={17} />
                <span>{navMode === 'pilot' ? 'Классика' : 'Пилот'}</span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <nav className="mobile-bnav" aria-label="Нижняя навигация">
        {MOBILE_PRIMARY_TABS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            className={active === key ? 'mobile-bnav-btn active' : 'mobile-bnav-btn'}
            aria-current={active === key ? 'page' : undefined}
            onClick={() => handleSelect(key)}
          >
            <Icon aria-hidden="true" size={20} />
            <span>{label}</span>
          </button>
        ))}
        <button
          type="button"
          className={menuOpen || isMoreActive ? 'mobile-bnav-btn active' : 'mobile-bnav-btn'}
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((prev) => !prev)}
        >
          <MoreHorizontal aria-hidden="true" size={20} />
          <span>Ещё</span>
        </button>
      </nav>
    </>
  )
}
