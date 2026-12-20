import { Filter, Search, ShieldCheck, Upload, X } from 'lucide-react'
import { useEffect, useRef } from 'react'

import type { Corpus } from '../api/types'

type TopbarProps = {
  corpora: Corpus[]
  corpusId: string
  query: string
  onCorpusChange: (id: string) => void
  onQueryChange: (value: string) => void
  onSearchSubmit: () => void
  onSearchClear: () => void
  filtersOpen: boolean
  activeFilterCount: number
  onToggleFilters: () => void
  searching?: boolean
  onImport: () => void
}

export function Topbar({
  corpora,
  corpusId,
  query,
  onCorpusChange,
  onQueryChange,
  onSearchSubmit,
  onSearchClear,
  filtersOpen,
  activeFilterCount,
  onToggleFilters,
  searching = false,
  onImport,
}: TopbarProps) {
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        inputRef.current?.focus()
        inputRef.current?.select()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  return (
    <header className="topbar">
      <label className="corpus-selector">
        <span className="sr-only">Корпус</span>
        <select value={corpusId} onChange={(event) => onCorpusChange(event.target.value)}>
          {corpora.map((corpus) => (
            <option value={corpus.id} key={corpus.id}>
              {corpus.name}
            </option>
          ))}
        </select>
      </label>
      <form
        className="search-field"
        role="search"
        onSubmit={(event) => {
          event.preventDefault()
          onSearchSubmit()
        }}
      >
        <Search aria-hidden="true" />
        <label className="sr-only" htmlFor="archive-search-input">
          Поиск по архиву
        </label>
        <input
          id="archive-search-input"
          ref={inputRef}
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder="Поиск по всему снимку архива…"
          autoComplete="off"
        />
        {query ? (
          <button
            className="plain-icon"
            type="button"
            aria-label="Очистить поиск"
            onClick={onSearchClear}
          >
            <X aria-hidden="true" />
          </button>
        ) : null}
        <button
          className="search-submit-button"
          type="submit"
          aria-label="Найти в архиве"
        >
          {searching ? 'Поиск…' : 'Найти'}
        </button>
        <kbd>⌘K</kbd>
      </form>
      <button
        className={filtersOpen || activeFilterCount > 0 ? 'icon-button active' : 'icon-button'}
        type="button"
        aria-label="Фильтры"
        aria-expanded={filtersOpen}
        onClick={onToggleFilters}
      >
        <Filter aria-hidden="true" />
        {activeFilterCount > 0 ? (
          <span className="filter-badge" aria-label={`Активных фильтров: ${activeFilterCount}`}>
            {activeFilterCount}
          </span>
        ) : null}
      </button>
      <div className="topbar-spacer" />
      <div className="privacy-state">
        <ShieldCheck aria-hidden="true" />
        <span>LOCAL ONLY</span>
      </div>
      <button className="import-button" type="button" onClick={onImport}>
        <Upload aria-hidden="true" />
        Импорт
      </button>
      <div className="profile" aria-label="Профиль пользователя">
        AK
      </div>
    </header>
  )
}
