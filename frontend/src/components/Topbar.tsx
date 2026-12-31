import { Filter, Lock, Pencil, Search, Upload, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { Corpus, CorpusSnapshotSummary, MessageItem } from '../api/types'
import { CorpusManagePopover } from './dialogs/CorpusManagePopover'
import { HetairaLogo } from './ui/HetairaLogo'

type TopbarProps = {
  corpora: Corpus[]
  corpusId: string
  query: string
  /** Incremented by parent when `query` is programmatically reset/restored. */
  querySyncKey?: number
  onCorpusChange: (id: string) => void
  onQueryChange: (value: string) => void
  onSearchSubmit: (submittedQuery?: string) => void
  onSearchClear: () => void
  filtersOpen: boolean
  activeFilterCount: number
  onToggleFilters: () => void
  searching?: boolean
  onImport: () => void
  onRenameCorpus?: (id: string, name: string) => Promise<void>
  onDeleteCorpus?: (id: string, confirm: boolean) => Promise<void>
  snapshots?: CorpusSnapshotSummary[]
  activeWorkspaceSnapshotId?: string
  activeWorkspaceManifestHash?: string
  effectiveSnapshotId?: string
  snapshotEditable?: boolean
  invalidSnapshotId?: string | null
  onSelectSnapshot?: (snapshotId: string) => void
  /** The whole snapshot; left out while only a part of it is loaded. */
  messages?: MessageItem[]
  /** Set on phones, where the header carries the logo instead of the sidebar. */
  onHome?: () => void
}

function formatCorpusOption(corpus: Corpus): string {
  const prefix = corpus.is_date_slice ? '[Срез] ' : ''
  const countPart =
    typeof corpus.message_count === 'number' && corpus.message_count > 0
      ? ` · ${corpus.message_count.toLocaleString('ru-RU')} сообщ.`
      : ''
  const rangePart =
    corpus.min_sent_at && corpus.max_sent_at
      ? ` (${corpus.min_sent_at.slice(0, 7)}..${corpus.max_sent_at.slice(0, 7)})`
      : ''
  return `${prefix}${corpus.name}${countPart}${rangePart}`
}

function formatCorpusSubline(corpus: Corpus | null): string {
  if (!corpus) return ''
  const parts: string[] = []
  if (typeof corpus.message_count === 'number' && corpus.message_count > 0) {
    parts.push(`${corpus.message_count.toLocaleString('ru-RU')} сообщ.`)
  }
  if (corpus.min_sent_at && corpus.max_sent_at) {
    parts.push(`${corpus.min_sent_at.slice(0, 7)}..${corpus.max_sent_at.slice(0, 7)}`)
  }
  return parts.join(' · ')
}

export function Topbar({
  corpora,
  corpusId,
  query,
  querySyncKey = 0,
  onCorpusChange,
  onQueryChange,
  onSearchSubmit,
  onSearchClear,
  filtersOpen,
  activeFilterCount,
  onToggleFilters,
  searching = false,
  onImport,
  onRenameCorpus,
  onDeleteCorpus,
  snapshots = [],
  activeWorkspaceSnapshotId = '',
  activeWorkspaceManifestHash = '',
  effectiveSnapshotId = '',
  snapshotEditable = false,
  invalidSnapshotId = null,
  onSelectSnapshot,
  messages,
  onHome,
}: TopbarProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [manageOpen, setManageOpen] = useState(false)
  // Local draft keeps keystrokes from re-rendering the entire root workspace on every character.
  const [draft, setDraft] = useState(query)
  const [syncedProp, setSyncedProp] = useState({ query, querySyncKey })
  if (syncedProp.query !== query || syncedProp.querySyncKey !== querySyncKey) {
    setSyncedProp({ query, querySyncKey })
    setDraft(query)
  }

  const activeCorpus = corpora.find((c) => c.id === corpusId) ?? null
  const activeCorpusSubline = formatCorpusSubline(activeCorpus)
  const canManage = Boolean(activeCorpus && (onRenameCorpus || onDeleteCorpus))

  const activeSnapObj =
    snapshots.find((s) => s.id === effectiveSnapshotId) ??
    (!effectiveSnapshotId ? snapshots.find((s) => s.is_latest) ?? null : null)
  const displaySnapId = invalidSnapshotId || effectiveSnapshotId || activeWorkspaceSnapshotId
  const displayManifest =
    activeSnapObj?.manifest_hash ||
    (!invalidSnapshotId && displaySnapId === activeWorkspaceSnapshotId
      ? activeWorkspaceManifestHash
      : '')
  const isHistoricalSnapshot = Boolean(
    !invalidSnapshotId &&
      effectiveSnapshotId &&
      activeWorkspaceSnapshotId &&
      effectiveSnapshotId !== activeWorkspaceSnapshotId,
  )
  const showSnapshotSelect = Boolean(
    !invalidSnapshotId && snapshotEditable && onSelectSnapshot && snapshots.length > 1,
  )
  const snapshotStatusWord = invalidSnapshotId
    ? 'Не найден'
    : isHistoricalSnapshot
      ? 'Исторический'
      : 'Текущий'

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
      {onHome ? (
        <button
          type="button"
          className="topbar-brand"
          aria-label="Hetaira — на главную"
          onClick={onHome}
        >
          <HetairaLogo size={26} />
        </button>
      ) : null}
      <div
        className={`hx-scope-box${isHistoricalSnapshot ? ' past' : ''}${invalidSnapshotId ? ' bad' : ''}`}
      >
        <div className="hx-scope-face co">
          <span className="hx-face-display">
            <b className="hx-ell">
              {activeCorpus?.is_date_slice ? <i className="hx-slc-tag">Срез</i> : null}
              {activeCorpus?.name ?? 'Корпус'}
            </b>
            {activeCorpusSubline ? (
              <small
                className="hx-ell"
                aria-label="Сводка выбранного корпуса"
              >
                {activeCorpus?.is_date_slice ? 'Срез · ' : ''}
                {activeCorpusSubline}
              </small>
            ) : null}
          </span>
          <select
            aria-label="Корпус"
            value={corpusId}
            title={activeCorpus ? formatCorpusOption(activeCorpus) : undefined}
            onChange={(event) => {
              setManageOpen(false)
              onCorpusChange(event.target.value)
            }}
          >
            {corpora.map((corpus) => (
              <option value={corpus.id} key={corpus.id}>
                {formatCorpusOption(corpus)}
              </option>
            ))}
          </select>
        </div>

        {canManage ? (
          <button
            type="button"
            className={manageOpen ? 'hx-scope-edit active' : 'hx-scope-edit'}
            aria-label="Управление корпусом"
            aria-expanded={manageOpen}
            title="Переименовать или удалить срез / корпус"
            onClick={() => setManageOpen((prev) => !prev)}
          >
            <Pencil aria-hidden="true" size={14} />
          </button>
        ) : null}

        {displaySnapId ? (
          showSnapshotSelect ? (
            <div className="hx-scope-face sn" aria-label="Активный снимок корпуса">
              <span className="sr-only">Снимок {displaySnapId}</span>
              <span className="hx-face-display" aria-hidden="true">
                <b>{snapshotStatusWord}</b>
                <small className="mono">{displaySnapId.slice(0, 8)}</small>
              </span>
              <select
                aria-label="Снимок корпуса"
                value={displaySnapId}
                onChange={(event) => {
                  const chosen = event.target.value
                  onSelectSnapshot?.(chosen === activeWorkspaceSnapshotId ? '' : chosen)
                }}
              >
                {snapshots.map((snap) => {
                  const dateLabel = snap.created_at
                    ? new Date(snap.created_at).toLocaleDateString('ru-RU')
                    : ''
                  return (
                    <option key={snap.id} value={snap.id}>
                      {snap.is_latest ? 'Текущий снимок' : 'Исторический'} · {snap.id.slice(0, 8)} (
                      {snap.message_count} сообщ.
                      {dateLabel ? ` · ${dateLabel}` : ''})
                    </option>
                  )
                })}
              </select>
            </div>
          ) : (
            <span
              className="hx-scope-face sn readonly"
              aria-label="Активный снимок корпуса"
              title={displayManifest ? `manifest ${displayManifest}` : undefined}
            >
              <span className="sr-only">Снимок {displaySnapId}</span>
              <span className="hx-face-display" aria-hidden="true">
                <b>{snapshotStatusWord}</b>
                <small className="mono">{displaySnapId.slice(0, 8)}</small>
              </span>
            </span>
          )
        ) : null}

        {manageOpen && activeCorpus ? (
          <CorpusManagePopover
            key={activeCorpus.id}
            corpus={activeCorpus}
            isOnly={corpora.length < 2}
            messages={messages}
            onRename={onRenameCorpus}
            onDelete={onDeleteCorpus}
            onClose={() => setManageOpen(false)}
          />
        ) : null}
      </div>

      <form
        className="search-field"
        role="search"
        onSubmit={(event) => {
          event.preventDefault()
          onSearchSubmit(draft)
        }}
      >
        <Search aria-hidden="true" size={16} />
        <label className="sr-only" htmlFor="archive-search-input">
          Поиск по архиву
        </label>
        <input
          id="archive-search-input"
          ref={inputRef}
          value={draft}
          onChange={(event) => {
            const next = event.target.value
            setDraft(next)
            onQueryChange(next)
          }}
          placeholder={onHome ? 'Поиск' : 'Поиск по всему снимку архива…'}
          autoComplete="off"
        />
        {draft ? (
          <button
            className="plain-icon"
            type="button"
            aria-label="Очистить поиск"
            onClick={() => {
              setDraft('')
              onSearchClear()
            }}
          >
            <X aria-hidden="true" size={15} />
          </button>
        ) : (
          <kbd>⌘K</kbd>
        )}
        <button
          className="search-submit-button"
          type="submit"
          aria-label="Найти в архиве"
        >
          {searching ? 'Поиск…' : 'Найти'}
        </button>
      </form>

      <button
        className={filtersOpen || activeFilterCount > 0 ? 'icon-button active' : 'icon-button'}
        type="button"
        aria-label="Фильтры"
        aria-expanded={filtersOpen}
        onClick={onToggleFilters}
      >
        <Filter aria-hidden="true" size={16} />
        {activeFilterCount > 0 ? (
          <span className="filter-badge" aria-label={`Активных фильтров: ${activeFilterCount}`}>
            {activeFilterCount}
          </span>
        ) : null}
      </button>

      <div className="privacy-state" title="Обработка только на компьютере, где запущена Hetaira">
        <Lock aria-hidden="true" size={14} />
        <span>LOCAL ONLY</span>
      </div>

      <button className="import-button" type="button" onClick={onImport}>
        <Upload aria-hidden="true" size={15} />
        Импорт
      </button>
    </header>
  )
}
