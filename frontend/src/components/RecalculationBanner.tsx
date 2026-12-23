import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock, RefreshCw } from 'lucide-react'
import { useEffect, useRef } from 'react'

import { fetchRecalculationStatus, triggerCorpusRecalculation } from '../api/client'
import { invalidateAfterRecalculation, LIVE_COORDINATION_QUERY } from '../api/queryOptions'

function invalidateRecalculationCaches(
  queryClient: ReturnType<typeof useQueryClient>,
  corpusId: string,
) {
  void invalidateAfterRecalculation(queryClient, corpusId)
}

const RUN_TYPE_LABELS: Record<string, string> = {
  'deterministic-foundation': 'Базовый разбор',
  'linguistic-analysis': 'Лингвистика',
  'conversation-graph': 'Граф диалога',
  'observatory-overview': 'Многомерный обзор',
  'reasoning-graph': 'Аргументы',
  'semantic-identity': 'Идентичность',
  'stance-trajectories': 'Позиции',
  'outcome-events': 'Исходы',
  'knowledge-flow': 'Потоки знаний',
  'interaction-dynamics': 'Динамика',
  'semantic-state-dynamics': 'Состояния',
  'network-sequence-dynamics': 'Сети',
  'statistical-synthesis': 'Статистика',
  'experimental-information-affect': 'Эксперименты',
}

function labelRunType(rt: string): string {
  return RUN_TYPE_LABELS[rt] ?? rt
}

function pluralizeCalculations(count: number): string {
  const mod10 = count % 10
  const mod100 = count % 100
  if (mod10 === 1 && mod100 !== 11) return `${count} расчёт`
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} расчёта`
  return `${count} расчётов`
}

type RecalculationBannerProps = {
  corpusId: string
  snapshotId?: string
}

export function RecalculationBanner({ corpusId, snapshotId }: RecalculationBannerProps) {
  const queryClient = useQueryClient()
  const prevStatusByCorpusRef = useRef<Map<string, string>>(new Map())
  const lastFinishedAtByCorpusRef = useRef<Map<string, string | null>>(new Map())
  const lastInvalidatedTokenByCorpusRef = useRef<Map<string, string>>(new Map())

  const statusQuery = useQuery({
    queryKey: ['recalculation-status', corpusId, snapshotId || 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
    ...LIVE_COORDINATION_QUERY,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 1500 : false),
  })

  const data = statusQuery.data

  useEffect(() => {
    if (!data || data.corpus_id !== corpusId) return
    const currStatus = data.status
    const currFinishedAt = data.finished_at ?? null
    const prevStatus = prevStatusByCorpusRef.current.get(corpusId)
    const hasPriorFinished = lastFinishedAtByCorpusRef.current.has(corpusId)
    const prevFinishedAt = lastFinishedAtByCorpusRef.current.get(corpusId) ?? null
    const completionToken = currFinishedAt ? `finished:${currFinishedAt}` : `status:${currStatus}`
    const alreadyInvalidated =
      lastInvalidatedTokenByCorpusRef.current.get(corpusId) === completionToken

    const observedRunningFinish = prevStatus === 'running' && currStatus !== 'running'
    const observedNewFinishTimestamp =
      hasPriorFinished && Boolean(currFinishedAt) && currFinishedAt !== prevFinishedAt

    if ((observedRunningFinish || observedNewFinishTimestamp) && !alreadyInvalidated) {
      lastInvalidatedTokenByCorpusRef.current.set(corpusId, completionToken)
      invalidateRecalculationCaches(queryClient, corpusId)
    }
    prevStatusByCorpusRef.current.set(corpusId, currStatus)
    lastFinishedAtByCorpusRef.current.set(corpusId, currFinishedAt)
  }, [corpusId, data, queryClient])

  const triggerMutation = useMutation({
    mutationFn: (vars: { targetCorpusId: string; targetSnapshotId: string | null }) =>
      triggerCorpusRecalculation(vars.targetCorpusId, {
        snapshot_id: vars.targetSnapshotId,
        sync: false,
        reason: 'manual_stale_refresh',
      }),
    onSuccess: (result, vars) => {
      const targetCorpusId = vars.targetCorpusId
      queryClient.setQueryData(
        ['recalculation-status', targetCorpusId, vars.targetSnapshotId || 'latest'],
        result,
      )
      if (result.status !== 'running') {
        const completionToken = result.finished_at
          ? `finished:${result.finished_at}`
          : `status:${result.status}`
        if (lastInvalidatedTokenByCorpusRef.current.get(targetCorpusId) !== completionToken) {
          lastInvalidatedTokenByCorpusRef.current.set(targetCorpusId, completionToken)
          invalidateRecalculationCaches(queryClient, targetCorpusId)
        }
        prevStatusByCorpusRef.current.set(targetCorpusId, result.status)
        lastFinishedAtByCorpusRef.current.set(targetCorpusId, result.finished_at ?? null)
      }
      void queryClient.invalidateQueries({ queryKey: ['recalculation-status', targetCorpusId] })
    },
  })

  if (!data) return null

  const isRunning = data.status === 'running'
  const hasStale = !isRunning && data.stale_run_types.length > 0

  if (!isRunning && !hasStale) return null

  if (isRunning) {
    const done = data.completed_run_types.length
    const total = Math.max(data.queued_run_types.length, 1)
    return (
      <div className="recalc-banner running" role="status" aria-live="polite">
        <RefreshCw aria-hidden="true" size={14} className="spin-icon" />
        <span className="recalc-text">
          <strong>Идёт пересчёт ({done}/{total})</strong>
          {data.current_run_type ? ` · сейчас: ${labelRunType(data.current_run_type)}` : ''}. Данные
          обновятся автоматически.
        </span>
      </div>
    )
  }

  const staleCount = data.stale_run_types.length
  return (
    <div className="recalc-banner stale" role="status">
      <Clock aria-hidden="true" size={15} />
      <span className="recalc-text">
        <strong>{pluralizeCalculations(staleCount)} старше последней правки авторства.</strong>{' '}
        Цифры на экране относятся к прежним связям.
      </span>
      <details className="hx-stale-tip">
        <summary>Что устарело</summary>
        <div className="hx-stale-popover">
          <strong>Нужно пересчитать</strong>
          <p>{data.stale_run_types.map(labelRunType).join(', ')}.</p>
          <span>Исходные сообщения и сохранённые исследования не изменились.</span>
        </div>
      </details>
      <button
        type="button"
        className="secondary-small"
        disabled={triggerMutation.isPending}
        onClick={() =>
          triggerMutation.mutate({
            targetCorpusId: corpusId,
            targetSnapshotId: snapshotId ?? null,
          })
        }
      >
        <RefreshCw aria-hidden="true" size={12} />{' '}
        {triggerMutation.isPending ? 'Запуск…' : 'Пересчитать всё'}
      </button>
    </div>
  )
}
