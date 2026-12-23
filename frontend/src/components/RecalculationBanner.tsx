import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock, RefreshCw } from 'lucide-react'
import { useEffect, useRef } from 'react'

import { fetchRecalculationStatus, triggerCorpusRecalculation } from '../api/client'
import { LIVE_COORDINATION_QUERY } from '../api/queryOptions'

function invalidateRecalculationCaches(queryClient: QueryClient, corpusId: string) {
  void queryClient.invalidateQueries({ queryKey: ['observatory', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['continuing-threads', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['idea-history', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['archive-search-facets', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['scoped-source', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['microscope'] })
  void queryClient.invalidateQueries({ queryKey: ['conversation-graph', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['linguistic-analysis', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['reasoning-graph', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['stance-trajectories', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['outcomes', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['knowledge-flow', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['interaction-dynamics', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['semantic-state', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['network-sequence', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['statistical-synthesis', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['experimental-dynamics', corpusId] })
  void queryClient.invalidateQueries({ queryKey: ['workspace', corpusId] })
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
  const prevStatusRef = useRef<string | null>(null)
  const lastFinishedAtRef = useRef<string | null | undefined>(undefined)

  const statusQuery = useQuery({
    queryKey: ['recalculation-status', corpusId, snapshotId || 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
    ...LIVE_COORDINATION_QUERY,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 1500 : false),
  })

  const data = statusQuery.data

  useEffect(() => {
    const currStatus = data?.status ?? null
    const currFinishedAt = data?.finished_at ?? null
    const observedRunningFinish =
      prevStatusRef.current === 'running' && Boolean(currStatus) && currStatus !== 'running'
    const observedNewFinishTimestamp =
      lastFinishedAtRef.current !== undefined &&
      Boolean(currFinishedAt) &&
      currFinishedAt !== lastFinishedAtRef.current
    if (observedRunningFinish || observedNewFinishTimestamp) {
      invalidateRecalculationCaches(queryClient, corpusId)
    }
    prevStatusRef.current = currStatus
    if (data !== undefined) {
      lastFinishedAtRef.current = currFinishedAt
    }
  }, [corpusId, data, queryClient])

  const triggerMutation = useMutation({
    mutationFn: () =>
      triggerCorpusRecalculation(corpusId, {
        snapshot_id: snapshotId ?? null,
        sync: false,
        reason: 'manual_stale_refresh',
      }),
    onSuccess: (result) => {
      if (result.status !== 'running') {
        invalidateRecalculationCaches(queryClient, corpusId)
      }
      void queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] })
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
        onClick={() => triggerMutation.mutate()}
      >
        <RefreshCw aria-hidden="true" size={12} />{' '}
        {triggerMutation.isPending ? 'Запуск…' : 'Пересчитать всё'}
      </button>
    </div>
  )
}
