import { AlertTriangle, RefreshCw } from 'lucide-react'

import type { SavedInvestigationDiff, SavedInvestigationDiffClaim } from '../../api/types'
import { countRu } from '../ui/formatRu'

const CHANGE: Record<SavedInvestigationDiffClaim['change_status'], [string, string]> = {
  unchanged: ['Без изменений', ''],
  strengthened: ['Усилено', 'ok'],
  weakened: ['Ослаблено или сужено', 'warn'],
  superseded: ['Есть новая версия', 'acc'],
  invalidated_pending_review: ['Требует пересмотра', 'warn'],
  snapshot_expanded: ['Изменился только архив', 'past'],
}

const CAUSE: Record<SavedInvestigationDiffClaim['cause_category'], string | null> = {
  none: null,
  human_review: 'проверка человеком',
  new_snapshot: 'новый снимок архива',
  both: 'проверка человеком и новый снимок архива',
}

/** What changed since the study was pinned, and the copy that can be made from it. */
export function StudyUpdate({
  diff,
  pending,
  error,
  canRefreshPinned,
  onRefresh,
  onOpenComposer,
}: {
  diff: SavedInvestigationDiff
  pending: boolean
  error: string | null
  /** Conclusions got newer versions on the pinned snapshot itself. */
  canRefreshPinned: boolean
  onRefresh: (targetSnapshotId: string) => void
  onOpenComposer?: () => void
}) {
  const target = diff.target_snapshot_id.slice(0, 8)
  const notReady = diff.claims.filter((claim) => !claim.ready_for_target_snapshot).length
  const blocked = diff.snapshot_changed && notReady > 0
  const nothingNew = !diff.has_changes

  return (
    <>
      <ul className="st-changes">
        {diff.claims.map((claim) => {
          const [label, tone] = CHANGE[claim.change_status] ?? [claim.change_status, '']
          const edited = claim.edited_anchor_message_ids.length
          const missing = claim.missing_anchor_message_ids.length
          const facts = [
            CAUSE[claim.cause_category] ? `Причина: ${CAUSE[claim.cause_category]}` : null,
            claim.latest_version !== claim.pinned_version
              ? `версия ${claim.pinned_version} → ${claim.latest_version}`
              : null,
            edited > 0 ? `изменился текст доказательств: ${edited}` : null,
            missing > 0 ? `доказательств нет в новом снимке: ${missing}` : null,
          ].filter(Boolean)
          return (
            <li key={claim.interpretation_key}>
              <div className="vw-chips">
                <span className={`vw-chip ${tone}`}>{label}</span>
                {!claim.ready_for_target_snapshot ? (
                  <span className="vw-chip dash">нет версии на снимке {target}</span>
                ) : null}
              </div>
              <p>{claim.pinned_claim}</p>
              {claim.latest_claim !== claim.pinned_claim ? (
                <p>
                  <b>Сейчас:</b> {claim.latest_claim}
                </p>
              ) : null}
              {facts.length > 0 ? <p className="ov-note">{facts.join(', ')}</p> : null}
              {claim.change_status === 'invalidated_pending_review' ? (
                <p className="ov-note">{claim.explanation}</p>
              ) : null}
            </li>
          )
        })}
      </ul>

      {blocked ? (
        <div className="cl-alert warn" role="status">
          <AlertTriangle aria-hidden="true" size={17} />
          <p>
            <b>Копию на новом снимке пока не создать.</b> Версии на снимке {target} нет у{' '}
            {countRu(notReady, 'вывода', 'выводов', 'выводов')}, а перенести её отсюда нельзя.
            {onOpenComposer
              ? ' Можно собрать новое исследование: оно закрепит текущий снимок.'
              : ''}
          </p>
        </div>
      ) : null}
      {error ? (
        <div className="search-banner error" role="alert">
          Не удалось создать копию. {error}
        </div>
      ) : null}

      {nothingNew ? (
        <p>Выводы, доказательства и снимок не изменились. Обновлять нечего.</p>
      ) : (
        <div className="vw-acts">
          <button
            type="button"
            className="vw-btn primary"
            disabled={pending || blocked}
            onClick={() => onRefresh(diff.target_snapshot_id)}
          >
            <RefreshCw aria-hidden="true" size={16} />
            {pending
              ? 'Создаём копию…'
              : diff.snapshot_changed
                ? 'Создать копию на новом снимке'
                : 'Создать обновлённую копию'}
          </button>
          {blocked && canRefreshPinned ? (
            <button
              type="button"
              className="vw-btn"
              disabled={pending}
              onClick={() => onRefresh(diff.pinned_snapshot_id)}
            >
              Обновить выводы, снимок оставить
            </button>
          ) : null}
          {blocked && onOpenComposer ? (
            <button type="button" className="vw-btn" disabled={pending} onClick={onOpenComposer}>
              Собрать новое исследование
            </button>
          ) : null}
        </div>
      )}
    </>
  )
}
