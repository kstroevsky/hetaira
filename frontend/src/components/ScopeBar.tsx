import { ArrowLeft, ChevronRight, History, X } from 'lucide-react'

import type { CorpusSnapshotSummary, InterpretationLens } from '../api/types'

const LENS_LABELS: Record<InterpretationLens, string> = {
  intellectual: 'Интеллектуальная',
  social: 'Социальная',
  relational: 'Отношенческая',
  cultural: 'Культурная',
  personal: 'Личная',
  historical: 'Историческая',
}

type ScopeBarProps = {
  corpusName: string
  snapshots: CorpusSnapshotSummary[]
  activeWorkspaceSnapshotId: string
  activeWorkspaceManifestHash: string
  effectiveSnapshotId: string
  snapshotEditable?: boolean
  invalidSnapshotId?: string | null
  onSelectSnapshot: (snapshotId: string) => void
  activeNav: string
  subjectLabel?: string | null
  lens: InterpretationLens | ''
  onClearLens?: () => void
  onJumpHome?: () => void
  originNotice?: { label: string; onReturn: () => void } | null
  basketCount: number
  onOpenComposer: () => void
  onOpenThreadComposer: () => void
  hideBasketActions?: boolean
  hideSnapshotSelect?: boolean
}

export function ScopeBar({
  corpusName,
  snapshots,
  activeWorkspaceSnapshotId,
  activeWorkspaceManifestHash,
  effectiveSnapshotId,
  snapshotEditable = true,
  invalidSnapshotId = null,
  onSelectSnapshot,
  activeNav,
  subjectLabel = null,
  lens,
  onClearLens,
  onJumpHome,
  originNotice = null,
  basketCount,
  onOpenComposer,
  onOpenThreadComposer,
  hideBasketActions = false,
  hideSnapshotSelect = false,
}: ScopeBarProps) {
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

  return (
    <div className="snapshot-strip scope-bar" aria-label="Активный снимок корпуса">
      <div className="scope-bar-left">
        <div className="scope-snapshot-control">
          {invalidSnapshotId ? (
            <>
              <span className="scope-historical-pill" role="alert">
                Снимок недоступен: {invalidSnapshotId.slice(0, 12)}
              </span>
              <button
                type="button"
                className="link-inline"
                onClick={() => onSelectSnapshot('')}
              >
                К текущему снимку
              </button>
            </>
          ) : !hideSnapshotSelect && snapshotEditable && snapshots.length > 1 ? (
            <label className="scope-snapshot-select-label">
              <span className="sr-only">Снимок корпуса</span>
              <History aria-hidden="true" size={14} />
              <select
                aria-label="Снимок корпуса"
                value={displaySnapId}
                onChange={(event) => {
                  const chosen = event.target.value
                  onSelectSnapshot(chosen === activeWorkspaceSnapshotId ? '' : chosen)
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
            </label>
          ) : (
            <span className="scope-snapshot-chip" title={displayManifest ? `manifest ${displayManifest}` : undefined}>
              <span className="scope-snapshot-id">Снимок {displaySnapId.slice(0, 8)}</span>
              {displayManifest ? (
                <span className="scope-manifest-hint"> · manifest {displayManifest.slice(0, 12)}…</span>
              ) : null}
            </span>
          )}
          {isHistoricalSnapshot ? (
            <>
              <span className="scope-historical-pill" role="status">
                Исторический снимок
              </span>
              {snapshotEditable ? (
                <button
                  type="button"
                  className="link-inline"
                  onClick={() => onSelectSnapshot('')}
                >
                  К текущему снимку
                </button>
              ) : null}
            </>
          ) : null}
        </div>

        <nav className="scope-breadcrumbs" aria-label="Область анализа">
          {onJumpHome ? (
            <button type="button" className="scope-crumb-btn" onClick={onJumpHome}>
              {corpusName}
            </button>
          ) : (
            <span className="scope-crumb-text">{corpusName}</span>
          )}
          <ChevronRight aria-hidden="true" size={13} />
          <span className="scope-crumb-current">{activeNav}</span>
          {subjectLabel ? (
            <>
              <ChevronRight aria-hidden="true" size={13} />
              <span className="scope-crumb-subject">{subjectLabel}</span>
            </>
          ) : null}
          {lens ? (
            <>
              <ChevronRight aria-hidden="true" size={13} />
              <span className="scope-lens-chip">
                Линза: {LENS_LABELS[lens] ?? lens}
                {onClearLens ? (
                  <button
                    type="button"
                    className="scope-lens-clear"
                    aria-label="Сбросить фильтр линзы"
                    onClick={onClearLens}
                  >
                    <X aria-hidden="true" size={12} />
                  </button>
                ) : null}
              </span>
            </>
          ) : null}
        </nav>

        {originNotice ? (
          <button
            type="button"
            className="scope-return-btn"
            onClick={originNotice.onReturn}
          >
            <ArrowLeft aria-hidden="true" size={13} /> Вернуться: {originNotice.label}
          </button>
        ) : null}
      </div>

      {!hideBasketActions && basketCount > 0 ? (
        <div className="basket-strip-actions">
          <button type="button" className="basket-strip-btn" onClick={onOpenComposer}>
            Корзина доказательств ({basketCount}) · Собрать исследование
          </button>
          <button type="button" className="basket-strip-btn" onClick={onOpenThreadComposer}>
            Собрать ветку спора
          </button>
        </div>
      ) : null}
    </div>
  )
}
