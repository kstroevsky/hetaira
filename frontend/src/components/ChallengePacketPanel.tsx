import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'

import {
  fetchChallengePacket,
  mapToneErrorRu,
  postChallengeReview,
  utf16OffsetFromCodepoint,
  type ChallengePacket,
  type ChallengeReviewAction,
  type ChallengeSpan,
} from '../api/toneClient'

type ChallengePacketPanelProps = {
  corpusId: string
  snapshotId: string
  claimId: string
  onClose?: () => void
}

function asSpans(value: ChallengePacket['contradict']): ChallengeSpan[] {
  if (Array.isArray(value)) return value
  return Array.isArray(value?.spans) ? value.spans : []
}

function contradictCoverage(value: ChallengePacket['contradict']): number | null {
  if (Array.isArray(value)) return null
  return typeof value?.search_coverage === 'number' ? value.search_coverage : null
}

function contradictNoneFound(value: ChallengePacket['contradict']): boolean {
  if (Array.isArray(value)) return value.length === 0
  if (value?.status === 'none_found') return true
  return asSpans(value).length === 0
}

function barnumScore(packet: ChallengePacket): number | null {
  const raw = packet.barnum_specificity
  if (typeof raw === 'number') return raw
  if (raw && typeof raw === 'object' && typeof raw.score === 'number') return raw.score
  return null
}

function isBarnumGeneric(packet: ChallengePacket): boolean {
  const raw = packet.barnum_specificity
  if (raw && typeof raw === 'object' && raw.is_barnum_generic) return true
  if (packet.base_rate && typeof packet.base_rate === 'object') {
    const flag = (packet.base_rate as { is_barnum_generic?: boolean }).is_barnum_generic
    if (flag) return true
  }
  if (packet.state === 'barnum_warning') return true
  const score = barnumScore(packet)
  return score != null && score < 0.35
}

function competingText(item: ChallengePacket['competing'][number]): string {
  if (typeof item === 'string') return item
  return item.text || item.key || 'альтернативное объяснение'
}

function spanStart(span: ChallengeSpan): number {
  return span.span_start ?? span.start_codepoint ?? 0
}

function spanEnd(span: ChallengeSpan): number {
  return span.span_end ?? span.end_codepoint ?? spanStart(span)
}

function SpanList({
  title,
  spans,
  empty,
}: {
  title: string
  spans: ChallengeSpan[]
  empty: string
}) {
  return (
    <section className="ov-sec" aria-label={title}>
      <h3>{title}</h3>
      {spans.length === 0 ? (
        <p>{empty}</p>
      ) : (
        <ul>
          {spans.map((span, index) => {
            const start = spanStart(span)
            const end = spanEnd(span)
            const text = typeof (span as ChallengeSpan & { text?: string }).text === 'string'
              ? (span as ChallengeSpan & { text?: string }).text
              : ''
            const utf16Start = text ? utf16OffsetFromCodepoint(text, start) : null
            const utf16End = text ? utf16OffsetFromCodepoint(text, end) : null
            return (
              <li key={`${span.message_id}-${span.revision_id}-${start}-${end}-${index}`}>
                сообщение {span.message_id}, ревизия {span.revision_id}, кодовые точки {start}–
                {end}
                {utf16Start != null && utf16End != null
                  ? ` (UTF-16 ${utf16Start}–${utf16End})`
                  : ''}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function formatSplitHalf(value: unknown): string {
  if (value == null) return 'нет данных'
  if (typeof value !== 'object') return String(value)
  const record = value as Record<string, unknown>
  if (record.redacted) return 'скрыто'
  const parts: string[] = []
  if (typeof record.stable === 'boolean') {
    parts.push(record.stable ? 'половины согласуются' : 'половины расходятся')
  }
  if (typeof record.score === 'number') parts.push(`оценка ${record.score}`)
  if (typeof record.n_early === 'number' || typeof record.n_late === 'number') {
    parts.push(`ранняя половина ${record.n_early ?? 'нет'}, поздняя ${record.n_late ?? 'нет'}`)
  }
  return parts.join('; ') || 'см. пакет проверки'
}

function formatBaseRate(value: unknown): string {
  if (value == null) return 'нет данных'
  if (typeof value !== 'object') return String(value)
  const record = value as Record<string, unknown>
  if (record.redacted) return 'скрыто'
  const parts: string[] = []
  if (typeof record.rate === 'number') parts.push(`доля ${record.rate}`)
  if (typeof record.n_fit === 'number' && typeof record.n_active === 'number') {
    parts.push(`${record.n_fit} из ${record.n_active}`)
  }
  if (typeof record.reason === 'string') parts.push(record.reason)
  return parts.join('; ') || 'см. пакет проверки'
}

function suppressionReason(packet: ChallengePacket): string {
  const fromContradict =
    packet.contradict && !Array.isArray(packet.contradict) ? packet.contradict.reason : undefined
  const fromBase =
    packet.base_rate && typeof packet.base_rate === 'object'
      ? (packet.base_rate as { suppress_reason?: string }).suppress_reason
      : undefined
  const reason = fromContradict || fromBase
  if (reason === 'profile_off') return 'Профиль участника выключен, поэтому утверждение скрыто.'
  if (reason === 'reserved') return 'Утверждение зарезервировано и скрыто.'
  if (reason) return `Утверждение скрыто: ${reason}.`
  return 'Утверждение скрыто для этого снимка.'
}

function isLittleData(packet: ChallengePacket): boolean {
  if (packet.state === 'little_data') return true
  if (packet.state === 'weak_evidence') return true
  const halves = packet.split_half
  if (halves && typeof halves === 'object' && (halves as { little_data?: boolean }).little_data) {
    return true
  }
  return false
}

export function ChallengePacketPanel({
  corpusId,
  snapshotId,
  claimId,
  onClose,
}: ChallengePacketPanelProps) {
  const queryClient = useQueryClient()
  const [viewedContradictions, setViewedContradictions] = useState(false)
  const [consideredCompeting, setConsideredCompeting] = useState(false)
  const [rationale, setRationale] = useState('')
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [submitted, setSubmitted] = useState(false)

  const packetQuery = useQuery({
    queryKey: ['tone-challenge-packet', corpusId, snapshotId, claimId],
    queryFn: ({ signal }) => fetchChallengePacket(corpusId, snapshotId, claimId, signal),
    enabled: Boolean(corpusId && snapshotId && claimId),
  })

  const packet = packetQuery.data
  const contradictSpans = packet ? asSpans(packet.contradict) : []
  const needsRationale = Boolean(
    packet && (isBarnumGeneric(packet) || contradictSpans.length > 0),
  )
  const suppressed = packet?.state === 'suppressed'
  const littleData = Boolean(packet && isLittleData(packet))
  const acceptEnabled = Boolean(
    packet &&
      !suppressed &&
      viewedContradictions &&
      consideredCompeting &&
      (!needsRationale || rationale.trim().length > 0),
  )

  const reviewMutation = useMutation({
    mutationFn: (action: ChallengeReviewAction) => {
      if (!packet) throw new Error('пакет ещё не загружен')
      return postChallengeReview(corpusId, packet.packet_id, {
        snapshot_id: snapshotId,
        action,
        contradictions_viewed: viewedContradictions,
        competing_considered: consideredCompeting,
        rationale: rationale.trim() ? rationale.trim() : null,
      })
    },
    onSuccess: () => {
      setSubmitError(null)
      setSubmitted(true)
      void queryClient.invalidateQueries({
        queryKey: ['tone-challenge-packet', corpusId, snapshotId, claimId],
      })
    },
    onError: (error: Error) => {
      setSubmitError(mapToneErrorRu(error) || 'Не удалось записать решение.')
    },
  })

  useEffect(() => {
    setViewedContradictions(false)
    setConsideredCompeting(false)
    setRationale('')
    setSubmitError(null)
    setSubmitted(false)
    reviewMutation.reset()
    // Reset local forcing state whenever the packet identity changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [corpusId, claimId, snapshotId])

  useEffect(() => {
    if (!onClose) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (reviewMutation.isPending) return
      onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose, reviewMutation.isPending])

  const competing = useMemo(() => packet?.competing ?? [], [packet])

  if (packetQuery.isLoading) {
    return (
      <aside className="ov-sec" aria-busy="true" aria-label="Пакет оспаривания">
        <p>Загружаем пакет оспаривания…</p>
      </aside>
    )
  }

  if (packetQuery.isError || !packet) {
    return (
      <aside className="ov-sec" role="alert" aria-label="Пакет оспаривания">
        <p>Пакет оспаривания недоступен для этого снимка.</p>
        {onClose ? (
          <button type="button" className="vw-btn" onClick={onClose}>
            Закрыть
          </button>
        ) : null}
      </aside>
    )
  }

  const coverage = contradictCoverage(packet.contradict)
  const noneFound = contradictNoneFound(packet.contradict)

  return (
    <aside
      className="ov-sec"
      role="dialog"
      aria-modal="true"
      aria-label="Оспорить этот вывод"
      style={{ maxWidth: 'calc(100vw - 32px)', maxHeight: '90vh', overflowY: 'auto' }}
    >
      <header className="ov-sec-head">
        <h2>Оспорить этот вывод</h2>
        {onClose ? (
          <button type="button" className="vw-btn" onClick={onClose}>
            Закрыть
          </button>
        ) : null}
      </header>

      {suppressed ? (
        <p className="hx-chip warn" role="status">
          {suppressionReason(packet)}
        </p>
      ) : null}

      {littleData && !suppressed ? (
        <p role="status">Мало данных для устойчивого вывода: половины или опора ещё не держат утверждение.</p>
      ) : null}

      {!suppressed && isBarnumGeneric(packet) ? (
        <p className="hx-chip warn" role="status">
          Так выглядит почти весь чат: утверждение слишком общее, чтобы принимать его без проверки.
        </p>
      ) : null}

      {suppressed ? null : (
        <p>
          Специфичность Барнума:{' '}
          {barnumScore(packet) == null ? 'не оценена' : String(barnumScore(packet))}
        </p>
      )}

      {suppressed ? null : (
        <SpanList
          title="Опора"
          spans={packet.support ?? []}
          empty="Опорных фрагментов нет."
        />
      )}

      {suppressed ? null : (
        <section className="ov-sec" aria-label="Контрпримеры">
          <h3>Контрпримеры</h3>
          {noneFound ? (
            <p>
              Контрпримеров не найдено
              {coverage != null ? ` (просмотрено единиц: ${coverage})` : ''}.
            </p>
          ) : (
            <SpanList title="Найденные контрпримеры" spans={contradictSpans} empty="" />
          )}
        </section>
      )}

      {suppressed ? null : (
        <section className="ov-sec" aria-label="Альтернативные объяснения">
          <h3>Альтернативные объяснения</h3>
          {competing.length === 0 ? (
            <p>Альтернативные объяснения не переданы.</p>
          ) : (
            <ul>
              {competing.map((item, index) => (
                <li key={`${competingText(item)}-${index}`}>{competingText(item)}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      {suppressed ? null : (
        <>
          <p>Половины выборки: {formatSplitHalf(packet.split_half)}</p>
          <p>Базовая частота: {formatBaseRate(packet.base_rate)}</p>
        </>
      )}

      <fieldset>
        <legend>Проверка перед решением</legend>
        <label>
          <input
            type="checkbox"
            checked={viewedContradictions}
            onChange={(event) => setViewedContradictions(event.target.checked)}
          />{' '}
          Я просмотрел(а) контрпримеры
        </label>
        <label>
          <input
            type="checkbox"
            checked={consideredCompeting}
            onChange={(event) => setConsideredCompeting(event.target.checked)}
          />{' '}
          Я учёл(а) альтернативные объяснения
        </label>
        <label>
          Обоснование
          <textarea
            value={rationale}
            onChange={(event) => setRationale(event.target.value)}
            rows={3}
          />
        </label>
      </fieldset>

      {needsRationale && !rationale.trim() ? (
        <p>Чтобы принять общее утверждение или вывод с контрпримерами, нужно обоснование.</p>
      ) : null}

      <div>
        <button
          type="button"
          className="primary-btn"
          disabled={!acceptEnabled || reviewMutation.isPending || suppressed}
          onClick={() => reviewMutation.mutate('accept')}
        >
          Принять утверждение
        </button>
        <button
          type="button"
          className="vw-btn"
          disabled={reviewMutation.isPending}
          onClick={() => reviewMutation.mutate('downgrade')}
        >
          Сузить / понизить
        </button>
        <button
          type="button"
          className="vw-btn"
          disabled={reviewMutation.isPending}
          onClick={() => reviewMutation.mutate('reject')}
        >
          Отклонить
        </button>
        <button
          type="button"
          className="vw-btn"
          disabled={reviewMutation.isPending}
          onClick={() => reviewMutation.mutate('needs_more_evidence')}
        >
          Нужно больше данных
        </button>
      </div>

      {submitted ? <p>Решение записано.</p> : null}
      {submitError ? <p role="alert">{submitError}</p> : null}
    </aside>
  )
}
