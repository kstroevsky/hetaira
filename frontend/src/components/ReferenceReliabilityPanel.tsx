import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import {
  advanceReferenceDriftProtocol,
  createChronologicalManifest,
  createFrozenTestManifest,
  createReferenceDriftProtocol,
  evaluateChronologicalManifest,
  fetchChronologicalManifests,
  fetchNextAcquisitionBlindItem,
  fetchNextBlindReferenceItem,
  fetchReferenceAcquisitionManifests,
  fetchReferenceDriftProtocols,
  fetchSnapshotRuns,
  fetchSplitUnitPolicies,
  recordMissedReferenceDriftChecks,
  snapshotInheritedSplitUnitPolicies,
} from '../api/client'
import type {
  AnnotationSet,
  BlindReferenceQueueItem,
  ChronologicalSupportFailure,
} from '../api/types'
import { MethodTip } from './MethodTip'

type ReferencePanelTab = 'splits' | 'acquisition' | 'drift' | 'chronological'

type ReferenceReliabilityPanelProps = {
  annotationSet: AnnotationSet
  annotator: string
}

function extractBlindAnchorText(item: BlindReferenceQueueItem): string {
  const messages = Array.isArray(item.messages) ? item.messages : []
  const labelable = messages.find((message) => message.labelable)
  if (labelable?.text) return labelable.text
  if (item.anchor_message_id) {
    const byAnchor = messages.find((message) => message.message_id === item.anchor_message_id)
    if (byAnchor?.text) return byAnchor.text
  }
  return '—'
}

function extractBlindTasks(item: BlindReferenceQueueItem): string {
  const judgments = Array.isArray(item.judgments) ? item.judgments : []
  const pending = judgments
    .filter((judgment) => judgment.status === 'NOT_ANNOTATED')
    .map((judgment) => judgment.task)
  const tasks = pending.length > 0 ? pending : judgments.map((judgment) => judgment.task)
  const uniqueTasks = Array.from(new Set(tasks.filter(Boolean)))
  return uniqueTasks.length > 0 ? uniqueTasks.join(', ') : '—'
}

function formatStability(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : 'н/д'
}

function formatSupportFailure(failure: ChronologicalSupportFailure): string {
  const scope = [failure.task, failure.class].filter(Boolean).join('/')
  const prefix = scope ? `${failure.dimension} (${scope})` : failure.dimension
  return `${prefix}: ${failure.observed} < ${failure.minimum}`
}

export function ReferenceReliabilityPanel({
  annotationSet,
  annotator,
}: ReferenceReliabilityPanelProps) {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<ReferencePanelTab>('splits')

  // Blind item display state (never displays acquisition scores or repeat/sentinel flags)
  const [blindAcquisitionItem, setBlindAcquisitionItem] = useState<BlindReferenceQueueItem | null>(
    null,
  )
  const [blindAcquisitionChecked, setBlindAcquisitionChecked] = useState(false)
  const [blindDriftItem, setBlindDriftItem] = useState<BlindReferenceQueueItem | null>(null)
  const [blindDriftChecked, setBlindDriftChecked] = useState(false)

  // Drift protocol creation form (no silent protocol defaults — operator must specify explicitly)
  const [driftSlot, setDriftSlot] = useState<'A' | 'B' | 'FINAL'>('A')
  const [driftSampleSize, setDriftSampleSize] = useState('')
  const [driftSeed, setDriftSeed] = useState('')
  const [driftWashoutHours, setDriftWashoutHours] = useState('')
  const [driftCadenceHours, setDriftCadenceHours] = useState('')
  const [driftFirstRepeatAfter, setDriftFirstRepeatAfter] = useState('')
  const [driftFormError, setDriftFormError] = useState('')
  const [activeDriftActionId, setActiveDriftActionId] = useState<string | null>(null)

  // Chronological manifest creation form (caller-frozen slice boundaries & minimum support)
  const [selectedRunId, setSelectedRunId] = useState('')
  const [sliceKey, setSliceKey] = useState('')
  const [sliceStart, setSliceStart] = useState('')
  const [sliceEnd, setSliceEnd] = useState('')
  const [minSampleUnits, setMinSampleUnits] = useState('')
  const [evalSplit, setEvalSplit] = useState<'train' | 'development' | 'test'>('test')
  const [chronoFormError, setChronoFormError] = useState('')
  const [evaluatingManifestId, setEvaluatingManifestId] = useState<string | null>(null)

  const setId = annotationSet.id

  // Clear annotator-scoped blind previews whenever the active annotator changes
  useEffect(() => {
    setBlindAcquisitionItem(null)
    setBlindAcquisitionChecked(false)
    setBlindDriftItem(null)
    setBlindDriftChecked(false)
  }, [annotator])

  const policiesQuery = useQuery({
    queryKey: ['split-unit-policies', setId],
    queryFn: () => fetchSplitUnitPolicies(setId),
  })
  const acquisitionQuery = useQuery({
    queryKey: ['reference-acquisition-manifests', setId],
    queryFn: () => fetchReferenceAcquisitionManifests(setId),
  })
  const driftQuery = useQuery({
    queryKey: ['reference-drift-protocols', setId],
    queryFn: () => fetchReferenceDriftProtocols(setId),
  })
  const chronoQuery = useQuery({
    queryKey: ['chronological-manifests', setId],
    queryFn: () => fetchChronologicalManifests(setId),
  })
  const snapshotRunsQuery = useQuery({
    queryKey: ['snapshot-runs', annotationSet.snapshot_id],
    queryFn: () => fetchSnapshotRuns(annotationSet.snapshot_id),
    enabled: Boolean(annotationSet.snapshot_id),
  })

  const completedRuns = (Array.isArray(snapshotRunsQuery.data) ? snapshotRunsQuery.data : []).filter(
    (run) =>
      run &&
      typeof run.run_type === 'string' &&
      run.status === 'completed' &&
      run.run_type !== 'human-annotation' &&
      run.run_type !== 'reference-drift-repeat',
  )
  const effectiveRunId = completedRuns.some((run) => run.id === selectedRunId)
    ? selectedRunId
    : completedRuns[0]?.id || ''
  const policies = (Array.isArray(policiesQuery.data) ? policiesQuery.data : []).filter(
    (policy) =>
      policy &&
      typeof policy.task === 'string' &&
      Array.isArray(policy.connected_groups) &&
      Array.isArray(policy.grouping_keys),
  )
  const acquisitionManifests = (
    Array.isArray(acquisitionQuery.data) ? acquisitionQuery.data : []
  ).filter(
    (manifest) =>
      manifest &&
      typeof manifest.selector === 'string' &&
      typeof manifest.population_hash === 'string',
  )
  const driftProtocols = (Array.isArray(driftQuery.data) ? driftQuery.data : []).filter(
    (protocol) =>
      protocol &&
      typeof protocol.original_codebook === 'string' &&
      typeof protocol.manifest_hash === 'string',
  )
  const chronologicalManifests = (Array.isArray(chronoQuery.data) ? chronoQuery.data : []).filter(
    (manifest) =>
      manifest &&
      typeof manifest.evaluation_version === 'string' &&
      Array.isArray(manifest.slice_spec),
  )

  const snapshotPoliciesMutation = useMutation({
    mutationFn: () => snapshotInheritedSplitUnitPolicies(setId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['split-unit-policies', setId] })
    },
  })

  const freezeTestMutation = useMutation({
    mutationFn: () => createFrozenTestManifest(setId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ['reference-acquisition-manifests', setId],
      })
    },
  })

  const nextAcquisitionMutation = useMutation({
    mutationFn: (manifestId: string) => fetchNextAcquisitionBlindItem(manifestId, annotator),
    onSuccess: (item) => {
      setBlindAcquisitionItem(item)
      setBlindAcquisitionChecked(true)
    },
  })

  const createDriftMutation = useMutation({
    mutationFn: () => {
      const sampleSize = Number(driftSampleSize)
      const washoutHours = Number(driftWashoutHours)
      const cadenceHours = Number(driftCadenceHours)
      if (!Number.isInteger(sampleSize) || sampleSize < 1) {
        throw new Error('Укажите целое число sentinel-единиц (>= 1).')
      }
      if (!driftSeed.trim()) {
        throw new Error('Укажите явный seed для заморозки выборки sentinel-единиц.')
      }
      if (!Number.isFinite(washoutHours) || washoutHours <= 0) {
        throw new Error('Укажите период washout в часах (> 0).')
      }
      if (!Number.isFinite(cadenceHours) || cadenceHours <= 0) {
        throw new Error('Укажите шаг cadence в часах (> 0).')
      }
      if (!driftFirstRepeatAfter.trim()) {
        throw new Error('Укажите дату/время первого повтора (ISO 8601).')
      }
      return createReferenceDriftProtocol(setId, {
        original_slot: driftSlot,
        sample_size: sampleSize,
        seed: driftSeed.trim(),
        washout_period_seconds: Math.round(washoutHours * 3600),
        cadence_seconds: Math.round(cadenceHours * 3600),
        first_repeat_after: driftFirstRepeatAfter.trim(),
      })
    },
    onSuccess: async () => {
      setDriftFormError('')
      await queryClient.invalidateQueries({ queryKey: ['reference-drift-protocols', setId] })
    },
    onError: (error) => {
      setDriftFormError(error instanceof Error ? error.message : String(error))
    },
  })

  const advanceDriftMutation = useMutation({
    mutationFn: (protocolId: string) => {
      setActiveDriftActionId(protocolId)
      return advanceReferenceDriftProtocol(protocolId)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['reference-drift-protocols', setId] })
    },
  })

  const missedDriftMutation = useMutation({
    mutationFn: (protocolId: string) => {
      setActiveDriftActionId(protocolId)
      return recordMissedReferenceDriftChecks(protocolId)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['reference-drift-protocols', setId] })
    },
  })

  const nextBlindDriftMutation = useMutation({
    mutationFn: () => fetchNextBlindReferenceItem(setId, annotator),
    onSuccess: (item) => {
      setBlindDriftItem(item)
      setBlindDriftChecked(true)
    },
  })

  const createChronoMutation = useMutation({
    mutationFn: () => {
      if (!effectiveRunId) {
        throw new Error('Нет завершённого AnalysisRun для текущего снимка.')
      }
      if (policies.length === 0) {
        throw new Error('Сначала зафиксируйте политики независимого разбиения (SplitUnitPolicy).')
      }
      const parsedMin = Number(minSampleUnits)
      if (!sliceKey.trim() || !sliceStart.trim() || !sliceEnd.trim()) {
        throw new Error('Укажите ключ, начало и конец хронологического среза (ISO 8601).')
      }
      if (!Number.isInteger(parsedMin) || parsedMin < 1) {
        throw new Error('Укажите минимальную поддержку единиц (>= 1).')
      }
      return createChronologicalManifest(setId, effectiveRunId, {
        split_policy_ids: policies.map((policy) => policy.id),
        slices: [
          {
            key: sliceKey.trim(),
            start_at: sliceStart.trim(),
            end_at: sliceEnd.trim(),
          },
        ],
        minimum_support: { sample_units: parsedMin },
        evaluation_splits: [evalSplit],
        uncertainty_procedure: {
          method: 'connected_group_bootstrap_percentile',
          repetitions: 40,
          confidence_level: 0.95,
          seed: 1701,
        },
        operating_policy: { threshold_retuning: 'forbidden' },
      })
    },
    onSuccess: async () => {
      setChronoFormError('')
      await queryClient.invalidateQueries({ queryKey: ['chronological-manifests', setId] })
    },
    onError: (error) => {
      setChronoFormError(error instanceof Error ? error.message : String(error))
    },
  })

  const evaluateChronoMutation = useMutation({
    mutationFn: (manifestId: string) => {
      setEvaluatingManifestId(manifestId)
      return evaluateChronologicalManifest(manifestId)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['chronological-manifests', setId] })
    },
  })

  return (
    <section
      className="reference-reliability-panel"
      aria-label="Операторские протоколы reference-надёжности"
    >
      <header className="reference-reliability-header">
        <div>
          <h2 className="method-heading">
            Протоколы разбиения, выборки, дрейфа и хронологической оценки{' '}
            <MethodTip tip="referenceReliability" />
          </h2>
          <p>
            Набор <strong>{annotationSet.name}</strong> ({annotationSet.status}) · аннотатор:{' '}
            <code>{annotator}</code>. Слепые очереди скрывают сигналы отбора и флаги повторного
            контроля.
          </p>
        </div>
        <div className="reference-reliability-tabs" role="tablist">
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'splits'}
            className={tab === 'splits' ? 'active' : ''}
            onClick={() => setTab('splits')}
          >
            Разбиение ({policies.length})
          </button>
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'acquisition'}
            className={tab === 'acquisition' ? 'active' : ''}
            onClick={() => setTab('acquisition')}
          >
            Отбор и test ({acquisitionManifests.length})
          </button>
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'drift'}
            className={tab === 'drift' ? 'active' : ''}
            onClick={() => setTab('drift')}
          >
            Дрейф REF-03 ({driftProtocols.length})
          </button>
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'chronological'}
            className={tab === 'chronological' ? 'active' : ''}
            onClick={() => setTab('chronological')}
          >
            Хронология REF-05 ({chronologicalManifests.length})
          </button>
        </div>
      </header>

      {tab === 'splits' ? (
        <div className="reference-reliability-body">
          <div className="reference-action-bar">
            <button
              type="button"
              disabled={snapshotPoliciesMutation.isPending}
              onClick={() => snapshotPoliciesMutation.mutate()}
            >
              {snapshotPoliciesMutation.isPending
                ? 'Фиксируем…'
                : 'Зафиксировать унаследованные политики (REF-04)'}
            </button>
            {snapshotPoliciesMutation.error ? (
              <span className="annotation-error">{String(snapshotPoliciesMutation.error)}</span>
            ) : null}
          </div>
          {policies.length === 0 ? (
            <p className="reference-empty-note">
              Типизированные политики разбиения ещё не зафиксированы. Новые reference-оценки и
              очереди отбора требуют замороженной SplitUnitPolicy.
            </p>
          ) : (
            <div className="reference-card-grid">
              {policies.map((policy) => (
                <article className="reference-subcard" key={policy.id}>
                  <strong>
                    {policy.task} · {policy.independence_unit}
                  </strong>
                  <div>Цель обобщения: {policy.generalization_target}</div>
                  <div>
                    Групп: {policy.connected_groups.length} · ключи:{' '}
                    {policy.grouping_keys.join(', ')}
                  </div>
                  <div>
                    Область вывода: <code>{policy.claim_scope}</code> · hash:{' '}
                    <code>{policy.manifest_hash.slice(0, 12)}</code>
                  </div>
                  {policy.limitation ? (
                    <div className="capability-badge warning">Ограничение: {policy.limitation}</div>
                  ) : null}
                </article>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {tab === 'acquisition' ? (
        <div className="reference-reliability-body">
          <div className="reference-action-bar">
            <button
              type="button"
              disabled={freezeTestMutation.isPending}
              onClick={() => freezeTestMutation.mutate()}
            >
              {freezeTestMutation.isPending
                ? 'Замораживаем…'
                : 'Заморозить контрольную выборку test (REF-01)'}
            </button>
            {freezeTestMutation.error ? (
              <span className="annotation-error">{String(freezeTestMutation.error)}</span>
            ) : null}
            {nextAcquisitionMutation.error ? (
              <span className="annotation-error">{String(nextAcquisitionMutation.error)}</span>
            ) : null}
          </div>
          {acquisitionManifests.length === 0 ? (
            <p className="reference-empty-note">
              Манифесты отбора и контрольной выборки для этого набора ещё не созданы.
            </p>
          ) : (
            <div className="reference-card-grid">
              {acquisitionManifests.map((manifest) => {
                const meta = manifest.source_lineage?.selector_metadata
                const isActiveQueue = manifest.selector === 'reference_active_learning'
                return (
                  <article className="reference-subcard" key={manifest.id}>
                    <strong>
                      {manifest.selector} · {meta?.manifest_role ?? '—'}
                    </strong>
                    <div>
                      Единиц: {manifest.population_count} · исключений: {manifest.exclusion_count}{' '}
                      · режим: <code>{meta?.selection_mode ?? '—'}</code> · политика:{' '}
                      <code>{meta?.annotator_payload_policy ?? 'signal_blind'}</code>
                    </div>
                    <div>
                      Hash: <code>{manifest.population_hash.slice(0, 12)}</code>
                    </div>
                    {isActiveQueue ? (
                      <button
                        type="button"
                        disabled={nextAcquisitionMutation.isPending}
                        onClick={() => nextAcquisitionMutation.mutate(manifest.id)}
                      >
                        Следующая слепая единица очереди
                      </button>
                    ) : null}
                  </article>
                )
              })}
            </div>
          )}
          {blindAcquisitionChecked ? (
            <div className="reference-blind-preview" aria-label="Слепая единица отбора">
              <strong>Слепой элемент очереди (без сигналов отбора):</strong>{' '}
              {blindAcquisitionItem ? (
                <span>
                  единица <code>{blindAcquisitionItem.unit_id}</code> · задачи{' '}
                  <code>{extractBlindTasks(blindAcquisitionItem)}</code> · слот{' '}
                  <code>{blindAcquisitionItem.slot ?? '—'}</code> · текст: «
                  {extractBlindAnchorText(blindAcquisitionItem)}»
                </span>
              ) : (
                <span>очередь завершена для аннотатора {annotator}.</span>
              )}
            </div>
          ) : null}
        </div>
      ) : null}

      {tab === 'drift' ? (
        <div className="reference-reliability-body">
          <form
            className="reference-inline-form"
            onSubmit={(event) => {
              event.preventDefault()
              createDriftMutation.mutate()
            }}
          >
            <label>
              Исходный слот
              <select
                aria-label="Исходный слот дрейфа"
                value={driftSlot}
                onChange={(event) => setDriftSlot(event.target.value as 'A' | 'B' | 'FINAL')}
              >
                <option value="A">A</option>
                <option value="B">B</option>
                <option value="FINAL">FINAL</option>
              </select>
            </label>
            <label>
              Sentinel-единиц
              <input
                aria-label="Число sentinel-единиц"
                value={driftSampleSize}
                onChange={(event) => setDriftSampleSize(event.target.value)}
                placeholder="напр. 5"
              />
            </label>
            <label>
              Seed
              <input
                aria-label="Seed протокола дрейфа"
                value={driftSeed}
                onChange={(event) => setDriftSeed(event.target.value)}
                placeholder="pilot-drift-seed"
              />
            </label>
            <label>
              Washout (ч)
              <input
                aria-label="Период washout (часы)"
                value={driftWashoutHours}
                onChange={(event) => setDriftWashoutHours(event.target.value)}
                placeholder="напр. 24"
              />
            </label>
            <label>
              Cadence (ч)
              <input
                aria-label="Шаг cadence (часы)"
                value={driftCadenceHours}
                onChange={(event) => setDriftCadenceHours(event.target.value)}
                placeholder="напр. 168"
              />
            </label>
            <label>
              Первый повтор (ISO)
              <input
                aria-label="Время первого повтора"
                value={driftFirstRepeatAfter}
                onChange={(event) => setDriftFirstRepeatAfter(event.target.value)}
                placeholder="2026-06-01T00:00:00Z"
              />
            </label>
            <button type="submit" disabled={createDriftMutation.isPending}>
              {createDriftMutation.isPending ? 'Создаём…' : 'Заморозить протокол дрейфа'}
            </button>
          </form>
          {driftFormError ? <p className="annotation-error">{driftFormError}</p> : null}

          <div className="reference-action-bar">
            <button
              type="button"
              disabled={nextBlindDriftMutation.isPending}
              onClick={() => nextBlindDriftMutation.mutate()}
            >
              Запросить следующую слепую единицу (без флага повтора)
            </button>
            {nextBlindDriftMutation.error ? (
              <span className="annotation-error">{String(nextBlindDriftMutation.error)}</span>
            ) : null}
          </div>

          {blindDriftChecked ? (
            <div className="reference-blind-preview" aria-label="Слепая очередь разметки">
              <strong>Обычная слепая очередь:</strong>{' '}
              {blindDriftItem ? (
                <span>
                  единица <code>{blindDriftItem.unit_id}</code> · задачи{' '}
                  <code>{extractBlindTasks(blindDriftItem)}</code> · слот{' '}
                  <code>{blindDriftItem.slot ?? '—'}</code> · текст: «
                  {extractBlindAnchorText(blindDriftItem)}»
                </span>
              ) : (
                <span>подходящих незавершённых единиц сейчас нет.</span>
              )}
            </div>
          ) : null}

          {driftProtocols.length === 0 ? (
            <p className="reference-empty-note">
              Протоколы контроля дрейфа (REF-03) для этого набора ещё не созданы.
            </p>
          ) : (
            <div className="reference-card-grid">
              {driftProtocols.map((protocol) => {
                const withinCodebook = protocol.summary?.within_annotator_within_codebook
                const codebookRevision =
                  protocol.summary?.within_annotator_before_after_codebook_revision
                const reviewerChangedCount = protocol.summary?.reviewer_changed?.count ?? 0
                return (
                  <article className="reference-subcard" key={protocol.id}>
                    <strong>
                      {protocol.original_codebook} → {protocol.repeated_codebook}
                    </strong>
                    <div>
                      Sentinel-единиц: {protocol.sentinel_unit_count} · washout:{' '}
                      {Math.round(protocol.washout_period_seconds / 3600)}ч · cadence:{' '}
                      {Math.round(protocol.cadence_seconds / 3600)}ч
                    </div>
                    {protocol.summary ? (
                      <div className="reference-drift-metrics">
                        <div>
                          Внутри аннотатора и кодбука: пригодных единиц{' '}
                          {withinCodebook?.eligible_repeated_units ?? 0} · exact:{' '}
                          {formatStability(withinCodebook?.exact_stability)} · endpoint:{' '}
                          {formatStability(withinCodebook?.endpoint_stability)}
                        </div>
                        <div>
                          До/после смены кодбука (тот же аннотатор): пригодных единиц{' '}
                          {codebookRevision?.eligible_repeated_units ?? 0} · exact:{' '}
                          {formatStability(codebookRevision?.exact_stability)} · endpoint:{' '}
                          {formatStability(codebookRevision?.endpoint_stability)}
                        </div>
                        <div>
                          Смена ревьюера (отдельно от intra-rater): {reviewerChangedCount}
                        </div>
                        <small>
                          Пропущено (INCOMPLETE): {protocol.summary.incomplete_checks ?? 0} ·
                          непригодных: {protocol.summary.ineligible_checks ?? 0} · не засчитывается
                          как независимый второй аннотатор или дополнительный gold.
                        </small>
                      </div>
                    ) : null}
                    <div className="reference-action-bar">
                      <button
                        type="button"
                        disabled={advanceDriftMutation.isPending}
                        onClick={() => advanceDriftMutation.mutate(protocol.id)}
                      >
                        Открыть цикл
                      </button>
                      <button
                        type="button"
                        disabled={missedDriftMutation.isPending}
                        onClick={() => missedDriftMutation.mutate(protocol.id)}
                      >
                        Зафиксировать пропуски
                      </button>
                    </div>
                    {activeDriftActionId === protocol.id && advanceDriftMutation.error ? (
                      <span className="annotation-error">{String(advanceDriftMutation.error)}</span>
                    ) : null}
                    {activeDriftActionId === protocol.id && missedDriftMutation.error ? (
                      <span className="annotation-error">{String(missedDriftMutation.error)}</span>
                    ) : null}
                  </article>
                )
              })}
            </div>
          )}
        </div>
      ) : null}

      {tab === 'chronological' ? (
        <div className="reference-reliability-body">
          <form
            className="reference-inline-form"
            onSubmit={(event) => {
              event.preventDefault()
              createChronoMutation.mutate()
            }}
          >
            <label>
              Запуск анализа
              <select
                aria-label="Запуск анализа для хронологической оценки"
                value={effectiveRunId}
                onChange={(event) => setSelectedRunId(event.target.value)}
              >
                {completedRuns.length === 0 ? (
                  <option value="">Нет завершённых запусков</option>
                ) : (
                  completedRuns.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.run_type} ({run.id.slice(0, 8)})
                    </option>
                  ))
                )}
              </select>
            </label>
            <label>
              Ключ среза
              <input
                aria-label="Ключ хронологического среза"
                value={sliceKey}
                onChange={(event) => setSliceKey(event.target.value)}
                placeholder="2026-Q1"
              />
            </label>
            <label>
              Начало (ISO)
              <input
                aria-label="Начало среза"
                value={sliceStart}
                onChange={(event) => setSliceStart(event.target.value)}
                placeholder="2026-01-01T00:00:00Z"
              />
            </label>
            <label>
              Конец (ISO)
              <input
                aria-label="Конец среза"
                value={sliceEnd}
                onChange={(event) => setSliceEnd(event.target.value)}
                placeholder="2026-04-01T00:00:00Z"
              />
            </label>
            <label>
              Мин. единиц
              <input
                aria-label="Минимальная поддержка единиц"
                value={minSampleUnits}
                onChange={(event) => setMinSampleUnits(event.target.value)}
                placeholder="напр. 5"
              />
            </label>
            <label>
              Сплит
              <select
                aria-label="Оцениваемый сплит"
                value={evalSplit}
                onChange={(event) =>
                  setEvalSplit(event.target.value as 'train' | 'development' | 'test')
                }
              >
                <option value="test">test</option>
                <option value="development">development</option>
                <option value="train">train</option>
              </select>
            </label>
            <button type="submit" disabled={createChronoMutation.isPending}>
              {createChronoMutation.isPending ? 'Создаём…' : 'Заморозить срез (REF-05)'}
            </button>
          </form>
          {chronoFormError ? <p className="annotation-error">{chronoFormError}</p> : null}

          {chronologicalManifests.length === 0 ? (
            <p className="reference-empty-note">
              Хронологические манифесты оценки (REF-05) для этого набора ещё не созданы.
            </p>
          ) : (
            <div className="reference-card-grid">
              {chronologicalManifests.map((manifest) => (
                <article className="reference-subcard" key={manifest.id}>
                  <strong>
                    {manifest.evaluation_version} · run{' '}
                    <code>{manifest.analysis_run_id.slice(0, 8)}</code>
                  </strong>
                  <div>
                    Срезов: {manifest.slice_spec.length} · политик разбиения:{' '}
                    {manifest.split_policy_ids.length} · hash:{' '}
                    <code>{manifest.manifest_hash.slice(0, 12)}</code>
                  </div>
                  <div className="reference-action-bar">
                    <button
                      type="button"
                      disabled={evaluateChronoMutation.isPending}
                      onClick={() => evaluateChronoMutation.mutate(manifest.id)}
                    >
                      {evaluateChronoMutation.isPending && evaluatingManifestId === manifest.id
                        ? 'Оцениваем…'
                        : 'Выполнить хронологическую оценку'}
                    </button>
                    {evaluatingManifestId === manifest.id && evaluateChronoMutation.error ? (
                      <span className="annotation-error">
                        {String(evaluateChronoMutation.error)}
                      </span>
                    ) : null}
                  </div>
                  {manifest.latest_result ? (
                    <div className="reference-chrono-results">
                      {(manifest.latest_result.report.chronological_slices ?? []).map(
                        (sliceItem, index) => {
                          const keyLabel = sliceItem.slice?.key || `slice-${index + 1}`
                          const failures = sliceItem.support?.failures ?? []
                          return (
                            <div className="reference-chrono-slice" key={keyLabel}>
                              <strong>{keyLabel}</strong>
                              <span
                                className={
                                  sliceItem.evidence_status === 'SUPPORTED'
                                    ? 'capability-badge'
                                    : 'capability-badge warning'
                                }
                              >
                                {sliceItem.evidence_status}
                              </span>
                              <span>единиц: {sliceItem.metrics?.sample_units ?? 0}</span>
                              {sliceItem.metrics?.task_macro_f1 != null ? (
                                <span>
                                  macro-F1: {Number(sliceItem.metrics.task_macro_f1).toFixed(3)}
                                </span>
                              ) : null}
                              {sliceItem.metrics?.micro_f1 != null ? (
                                <span>
                                  micro-F1: {Number(sliceItem.metrics.micro_f1).toFixed(3)}
                                </span>
                              ) : null}
                              {failures.length > 0 ? (
                                <small>
                                  Причины: {failures.map(formatSupportFailure).join('; ')}
                                </small>
                              ) : null}
                            </div>
                          )
                        },
                      )}
                      <small>
                        Ретроспективная оценка по срезам не доказывает перспективную обобщаемость и
                        не активирует научное повышение.
                      </small>
                      <details className="technical-payload-details">
                        <summary>Полный JSON отчёта REF-05</summary>
                        <pre>{JSON.stringify(manifest.latest_result.report, null, 2)}</pre>
                      </details>
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          )}
        </div>
      ) : null}
    </section>
  )
}
