import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, ExternalLink, Link2, Lock, X } from 'lucide-react'
import { useState } from 'react'

import { fetchUnresolvedSenders, linkUnresolvedSender } from '../api/client'
import type {
  UnresolvedSenderGroup,
  UnresolvedSenderLinkResult,
  UnresolvedSenderParticipantOption,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'

type UnresolvedSendersReviewerProps = {
  corpusId: string
  snapshotId?: string
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onClose: () => void
}

function fmtInt(value: number): string {
  return value.toLocaleString('ru-RU')
}

function UnresolvedSenderGroupRow({
  corpusId,
  snapshotId,
  group,
  allParticipants,
  onOpenSourceAnchor,
  onLinked,
}: {
  corpusId: string
  snapshotId: string
  group: UnresolvedSenderGroup
  allParticipants: UnresolvedSenderParticipantOption[]
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onLinked: (result: UnresolvedSenderLinkResult) => void
}) {
  const defaultParticipantId =
    group.suggested_participants.length === 1 ? group.suggested_participants[0].id : ''
  const [targetParticipantId, setTargetParticipantId] = useState(defaultParticipantId)
  const [reason, setReason] = useState('')

  const mutation = useMutation({
    mutationFn: () =>
      linkUnresolvedSender(corpusId, {
        source_sender_name: group.source_sender_name,
        target_participant_id: targetParticipantId,
        reason: reason.trim(),
        snapshot_id: snapshotId,
      }),
    onSuccess: (result) => {
      setReason('')
      onLinked(result)
    },
  })

  const suggestedIds = new Set(group.suggested_participants.map((p) => p.id))
  const otherParticipants = allParticipants.filter((p) => !suggestedIds.has(p.id))
  const canSubmit = Boolean(targetParticipantId && reason.trim().length > 0 && !mutation.isPending)

  return (
    <div className="unresolved-group-card">
      <div className="unresolved-group-head">
        <div>
          <strong>{group.source_sender_name || '(без имени)'}</strong>
          <span className="atlas-pill">{fmtInt(group.message_count)} сообщ.</span>
          <span className="muted-note">
            {group.first_sent_at.slice(0, 10)} .. {group.last_sent_at.slice(0, 10)}
          </span>
        </div>
        {!group.linkable ? (
          <span className="unresolved-locked-pill">
            <Lock aria-hidden="true" size={12} /> Привязка запрещена
          </span>
        ) : null}
      </div>

      {!group.linkable && group.non_linkable_reason ? (
        <p className="muted-note unresolved-guard-note">{group.non_linkable_reason}</p>
      ) : null}

      {group.sample_messages.length > 0 ? (
        <div className="unresolved-samples">
          <span className="unresolved-samples-label">
            Образцы реплик из начала, середины и конца периода (проверьте контекст до привязки):
          </span>
          <ul className="unresolved-samples-list">
            {group.sample_messages.map((sample) => (
              <li key={sample.message_id} className="unresolved-sample-item">
                <div className="unresolved-sample-body">
                  <span className="muted-note">{sample.sent_at.slice(0, 16).replace('T', ' ')}</span>
                  <span>{sample.excerpt || '(без текста)'}</span>
                </div>
                <button
                  type="button"
                  className="evidence-jump-btn"
                  onClick={() =>
                    onOpenSourceAnchor({
                      corpusId,
                      snapshotId: sample.snapshot_id,
                      messageId: sample.message_id,
                      revisionId: sample.revision_id,
                    })
                  }
                >
                  <ExternalLink aria-hidden="true" size={12} /> Открыть источник
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {group.linkable ? (
        <form
          className="unresolved-link-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (canSubmit) mutation.mutate()
          }}
        >
          <label className="unresolved-field">
            <span>Связать с участником</span>
            <select
              aria-label={`Участник для «${group.source_sender_name}»`}
              value={targetParticipantId}
              onChange={(e) => setTargetParticipantId(e.target.value)}
              disabled={mutation.isPending}
            >
              <option value="">Выберите участника…</option>
              {group.suggested_participants.length > 0 ? (
                <optgroup label="Точное совпадение имени">
                  {group.suggested_participants.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.display_name} ({fmtInt(p.snapshot_message_count)} сообщ.)
                    </option>
                  ))}
                </optgroup>
              ) : null}
              <optgroup label="Все установленные участники корпуса">
                {otherParticipants.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name} ({fmtInt(p.snapshot_message_count)} сообщ.)
                  </option>
                ))}
              </optgroup>
            </select>
          </label>
          <label className="unresolved-field unresolved-field-reason">
            <span>Обоснование (попадает в журнал аудита)</span>
            <input
              type="text"
              aria-label={`Обоснование привязки «${group.source_sender_name}»`}
              placeholder="Напр.: сверено по образцам реплик и периоду активности в чате"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              disabled={mutation.isPending}
            />
          </label>
          <button type="submit" className="primary-btn" disabled={!canSubmit}>
            <Link2 aria-hidden="true" size={14} />{' '}
            {mutation.isPending ? 'Сохранение…' : 'Подтвердить привязку'}
          </button>
          {mutation.isError ? (
            <div className="search-banner error unresolved-form-error" role="alert">
              {mutation.error instanceof Error ? mutation.error.message : String(mutation.error)}
            </div>
          ) : null}
        </form>
      ) : null}
    </div>
  )
}

export function UnresolvedSendersReviewer({
  corpusId,
  snapshotId,
  onOpenSourceAnchor,
  onClose,
}: UnresolvedSendersReviewerProps) {
  const queryClient = useQueryClient()
  const [lastResult, setLastResult] = useState<UnresolvedSenderLinkResult | null>(null)

  const query = useQuery({
    queryKey: ['unresolved-senders', corpusId, snapshotId ?? 'latest'],
    queryFn: ({ signal }) => fetchUnresolvedSenders(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId),
  })

  const handleLinked = (result: UnresolvedSenderLinkResult) => {
    setLastResult(result)
    void queryClient.invalidateQueries({ queryKey: ['unresolved-senders', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['live-claims', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['workspace'] })
    void queryClient.invalidateQueries({ queryKey: ['observatory', corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] })
  }

  return (
    <section
      className="unresolved-reviewer-panel"
      aria-label="Сверка и привязка неразрешённых отправителей"
    >
      <div className="unresolved-reviewer-head">
        <div>
          <span className="panel-kicker">АУДИРУЕМАЯ СВЕРКА АВТОРОВ</span>
          <h3>Неразрешённые отправители в снимке</h3>
        </div>
        <button
          type="button"
          className="secondary-btn"
          onClick={onClose}
          aria-label="Закрыть панель сверки авторов"
        >
          <X aria-hidden="true" size={14} /> Закрыть
        </button>
      </div>

      <p className="muted-note unresolved-reviewer-intro">
        Автоматическое слияние по одному только имени запрещено: сначала проверьте образцы реплик в
        исходном контексте. Каждое подтверждение записывает неизменяемое событие аудита
        (DependencyInvalidation) и переводит затронутые живые выводы в статус перепроверки.
      </p>

      {lastResult ? (
        <div className="search-banner info unresolved-success-banner" role="status">
          <CheckCircle2 aria-hidden="true" size={15} /> Привязано{' '}
          <strong>{fmtInt(lastResult.linked_message_count)}</strong> сообщений («
          {lastResult.source_sender_name}») к участнику{' '}
          <strong>{lastResult.target_participant.display_name}</strong>. Переведено на перепроверку
          живых выводов: {fmtInt(lastResult.affected_placement_count)}. Портрет и списки обновлены;
          при необходимости пересчитайте «Многомерный обзор».
        </div>
      ) : null}

      {query.isLoading ? (
        <p className="muted-note">Загружаем группы неразрешённых отправителей…</p>
      ) : null}

      {query.isError ? (
        <div className="search-banner error" role="alert">
          <AlertTriangle aria-hidden="true" size={15} /> Не удалось загрузить список неразрешённых
          отправителей:{' '}
          {query.error instanceof Error ? query.error.message : String(query.error)}
        </div>
      ) : null}

      {query.data ? (
        <>
          <div className="unresolved-summary-strip">
            <span>
              Всего без автора: <strong>{fmtInt(query.data.total_unresolved_messages)}</strong>
            </span>
            <span>
              Доступно для ручной сверки:{' '}
              <strong>{fmtInt(query.data.linkable_unresolved_messages)}</strong>
            </span>
            {query.data.non_message_unresolved_count > 0 ? (
              <span>
                Служебных/системных:{' '}
                <strong>{fmtInt(query.data.non_message_unresolved_count)}</strong>
              </span>
            ) : null}
          </div>

          {query.data.groups.length === 0 ? (
            <p className="muted-note">
              В этом снимке не осталось обычных сообщений с неразрешённым отправителем.
            </p>
          ) : (
            <div className="unresolved-groups-list">
              {query.data.groups.map((group) => (
                <UnresolvedSenderGroupRow
                  key={`${query.data.snapshot_id}:${group.source_sender_name}`}
                  corpusId={corpusId}
                  snapshotId={query.data.snapshot_id}
                  group={group}
                  allParticipants={query.data.participants}
                  onOpenSourceAnchor={onOpenSourceAnchor}
                  onLinked={handleLinked}
                />
              ))}
            </div>
          )}
        </>
      ) : null}
    </section>
  )
}
