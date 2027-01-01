import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useReducer, useState } from 'react'

import {
  createReferencePilot,
  createConversationGraphReference,
  createManualAnnotation,
  fetchAnnotationSets,
  fetchAnnotationSetStatistics,
  fetchAnnotationUnitContext,
  fetchAnnotationUnits,
  fetchConversationMessages,
  freezeAnnotationSet,
  reviewManualAnnotation,
  submitTaskJudgment,
} from '../api/client'
import type { JudgmentAnnotationDraft } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { AnnotationDesk } from './AnnotationDesk'
import { ReferenceReliabilityPanel } from './ReferenceReliabilityPanel'
import { KINDS, labelsOf, TONE_TASKS, type ToneJudgmentPayload } from './ui/annotationLabels'
import { dateTimeRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
  MethodLoading,
  MethodPage,
  RunButton,
} from './ui/MethodFrame'

const LABEL = 'Разметка'
const GRAPH_KINDS = ['reply_target', 'discourse_relation']
const NEEDS_TARGET = ['grounding', 'argumentation', ...GRAPH_KINDS]

/** The server counts codepoints, so an emoji is one sign here too. */
const signs = (text: string) => Array.from(text)

type AnnotationWorkbenchProps = {
  corpusId: string
}

type DraftState = {
  items: JudgmentAnnotationDraft[]
  error: string
  nextId: number
}

type DraftAction =
  | { type: 'add'; annotation: Omit<JudgmentAnnotationDraft, 'draft_id'> }
  | { type: 'remove'; draftId: number }
  | { type: 'error'; message: string }
  | { type: 'clear' }

function reduceDrafts(state: DraftState, action: DraftAction): DraftState {
  if (action.type === 'add') {
    return {
      items: [...state.items, { ...action.annotation, draft_id: state.nextId }],
      error: '',
      nextId: state.nextId + 1,
    }
  }
  if (action.type === 'remove') {
    return { ...state, items: state.items.filter((item) => item.draft_id !== action.draftId) }
  }
  if (action.type === 'error') return { ...state, error: action.message }
  return { items: [], error: '', nextId: state.nextId }
}

function annotationValue(
  kind: string,
  label: string,
  selectedText: string,
  holderId: string | null = null,
  sourceMessageId: string | undefined = undefined,
  sourceRevisionId: string | undefined = undefined,
  start = 0,
  end = signs(selectedText).length,
  targetMessageId: string | undefined = undefined,
) {
  if (kind === 'proposition') return { type: label || 'claim', text: selectedText }
  if (kind === 'stance') return {
    position: label || 'support',
    holder_id: holderId,
    target_type: targetMessageId ? 'message' : 'span',
    target_id: targetMessageId
      ?? (sourceRevisionId ? `${sourceRevisionId}:${start}:${end}` : undefined),
  }
  if (kind === 'epistemic_state') return {
    label: (label || 'COMMITTED').toUpperCase(),
    holder_id: holderId,
    target_type: 'span',
    target_id: sourceRevisionId ? `${sourceRevisionId}:${start}:${end}` : undefined,
  }
  if (kind === 'grounding') return {
    label: (label || 'ACKNOWLEDGED').toUpperCase(),
    target_type: 'message',
    target_id: targetMessageId,
  }
  if (kind === 'argumentation') return {
    relation_type: (label || 'SUPPORTS').toUpperCase(),
    source_type: 'span',
    source_id: sourceRevisionId ? `${sourceRevisionId}:${start}:${end}` : sourceMessageId,
    target_type: 'message',
    target_id: targetMessageId,
  }
  if (kind === 'reply_target') return {
    relation_type: 'RESPONDS_TO',
    source_message_id: sourceMessageId,
    target_message_id: targetMessageId,
  }
  if (kind === 'discourse_relation') return {
    relation_type: (label || 'ANSWERS').toUpperCase(),
    source_message_id: sourceMessageId,
    target_message_id: targetMessageId,
  }
  return { label: (label || 'ASSERT').toUpperCase() }
}

function mergeTonePayload(
  value: Record<string, unknown>,
  payload: ToneJudgmentPayload | undefined,
): Record<string, unknown> {
  if (!payload) return value
  const next: Record<string, unknown> = { ...value }
  next.target_start = payload.target_start
  next.target_end = payload.target_end
  if (payload.target_start != null && payload.target_end != null) {
    const span = { start_codepoint: payload.target_start, end_codepoint: payload.target_end }
    next.target_span = span
    next.codepoint_span = span
  }
  return next
}

export function AnnotationWorkbench({ corpusId }: AnnotationWorkbenchProps) {
  const queryClient = useQueryClient()
  const [selectedSetId, setSelectedSetId] = useState('')
  const [selectedUnitId, setSelectedUnitId] = useState('')
  const [chosenKind, setKind] = useState('dialogue_act')
  const [chosenLabel, setLabel] = useState('ASSERT')
  const [start, setStart] = useState(0)
  const [end, setEnd] = useState(0)
  const [annotator, setAnnotator] = useState('local-annotator')
  const [reviewer, setReviewer] = useState('local-reviewer')
  const [slot, setSlot] = useState<'A' | 'B' | 'FINAL'>('A')
  const [judgmentStatus, setJudgmentStatus] = useState<'PRESENT' | 'ABSENT' | 'ABSTAIN'>(
    'PRESENT',
  )
  const [targetQuery, setTargetQuery] = useState('')
  const [targetMessageId, setTargetMessageId] = useState('')
  const [drafts, dispatchDraft] = useReducer(reduceDrafts, { items: [], error: '', nextId: 1 })

  const setsQuery = useQuery({
    queryKey: ['annotation-sets', corpusId],
    queryFn: () => fetchAnnotationSets(corpusId),
  })
  const activeSetId = selectedSetId || setsQuery.data?.[0]?.id || ''
  const activeSet = setsQuery.data?.find((item) => item.id === activeSetId)
  const unitsQuery = useQuery({
    queryKey: ['annotation-units', activeSetId],
    queryFn: () => fetchAnnotationUnits(activeSetId),
    enabled: Boolean(activeSetId),
  })
  const statisticsQuery = useQuery({
    queryKey: ['annotation-set-statistics', activeSetId],
    queryFn: () => fetchAnnotationSetStatistics(activeSetId),
    enabled: Boolean(activeSetId),
  })
  const selectedUnit =
    unitsQuery.data?.find((unit) => unit.id === selectedUnitId) ?? unitsQuery.data?.[0]
  const protocol = activeSet?.sampling_spec.judgment_protocol
  const singleFinal = protocol === 'single_final_reference_v1'
  const census = protocol === 'single_reader_census_v1'
  const usesTaskJudgments = protocol === 'blind_ab_final_v1' || singleFinal || census
  const effectiveSlot = singleFinal || census ? 'FINAL' : slot
  /* Offer only the tasks this set asks for and the labels its codebook knows */
  const required = activeSet?.sampling_spec.required_tasks
  const known = Array.isArray(required) ? required.filter((item) => item in KINDS) : []
  const tasks: string[] = known.length
    ? known
    : census
      ? [...TONE_TASKS]
      : singleFinal
        ? GRAPH_KINDS
        : Object.keys(KINDS)
  const kind = tasks.includes(chosenKind) ? chosenKind : tasks[0]
  const label = labelsOf(kind).some(([code]) => code === chosenLabel)
    ? chosenLabel
    : (labelsOf(kind)[0]?.[0] ?? '')
  const contextQuery = useQuery({
    queryKey: ['annotation-unit-context', selectedUnit?.id, effectiveSlot],
    queryFn: () => fetchAnnotationUnitContext(selectedUnit!.id, effectiveSlot),
    enabled: Boolean(selectedUnit && usesTaskJudgments),
  })
  const conversationMessagesQuery = useQuery({
    queryKey: [
      'conversation-reference-messages',
      corpusId,
      contextQuery.data?.anchor_conversation_id,
      contextQuery.data?.anchor_message_id,
      targetQuery,
    ],
    queryFn: () => fetchConversationMessages(
      corpusId,
      contextQuery.data!.anchor_conversation_id,
      targetQuery,
      contextQuery.data!.anchor_message_id,
    ),
    enabled: Boolean(singleFinal && contextQuery.data?.anchor_conversation_id),
  })
  useEffect(() => {
    setTargetMessageId('')
  }, [activeSetId, selectedUnit?.id])

  const buildCurrentAnnotation = (): Omit<JudgmentAnnotationDraft, 'draft_id'> => {
    if (!selectedUnit) throw new Error('Выберите реплику')
    const safeEnd = end || signs(selectedUnit.text).length
    const anchor = contextQuery.data?.messages.find((message) => message.labelable)
    const replyTarget = contextQuery.data?.messages.find(
      (message) => message.context_role === 'reply_target',
    )
    const resolvedTargetMessageId = targetMessageId || replyTarget?.message_id
    if (
      NEEDS_TARGET.includes(kind)
      && !resolvedTargetMessageId
    ) {
      throw new Error(
        'Неизвестно, на какую реплику это указывает. Выберите её или ответ «Не могу решить».',
      )
    }
    return {
      kind,
      value: annotationValue(
        kind,
        label,
        signs(selectedUnit.text).slice(start, safeEnd).join(''),
        anchor?.sender_id ?? selectedUnit.sender_id,
        anchor?.message_id,
        contextQuery.data?.anchor_revision_id,
        start,
        safeEnd,
        resolvedTargetMessageId,
      ),
      spans: [{ start_codepoint: start, end_codepoint: safeEnd }],
    }
  }

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['annotation-sets', corpusId] }),
      queryClient.invalidateQueries({ queryKey: ['annotation-units', activeSetId] }),
      queryClient.invalidateQueries({ queryKey: ['annotation-set-statistics', activeSetId] }),
      queryClient.invalidateQueries({ queryKey: ['annotation-unit-context', selectedUnit?.id] }),
    ])
  }
  const createSet = useMutation({
    mutationFn: () => createReferencePilot(corpusId),
    onSuccess: async (created) => {
      setSelectedSetId(created.id)
      await refresh()
    },
  })
  const createGraphSet = useMutation({
    mutationFn: () => createConversationGraphReference(corpusId),
    onSuccess: async (created) => {
      setSelectedSetId(created.id)
      await refresh()
    },
  })
  const annotate = useMutation({
    mutationFn: async (tonePayload?: ToneJudgmentPayload) => {
      if (!selectedUnit) throw new Error('Выберите реплику')
      const safeEnd = end || signs(selectedUnit.text).length
      if (usesTaskJudgments) {
        const annotations = judgmentStatus === 'PRESENT'
          ? (drafts.items.length
              ? drafts.items.map((draft) => ({
                  kind: draft.kind,
                  value: mergeTonePayload(draft.value, tonePayload),
                  spans: draft.spans,
                }))
              : [{
                  ...buildCurrentAnnotation(),
                  value: mergeTonePayload(buildCurrentAnnotation().value, tonePayload),
                }])
          : []
        return submitTaskJudgment(selectedUnit.id, kind, effectiveSlot, {
          status: judgmentStatus,
          annotator: effectiveSlot === 'FINAL' ? reviewer : annotator,
          annotations,
        })
      }
      return createManualAnnotation(selectedUnit.id, {
        kind,
        value: annotationValue(kind, label, signs(selectedUnit.text).slice(start, safeEnd).join('')),
        spans: [{ start_codepoint: start, end_codepoint: safeEnd }],
        annotator,
      })
    },
    onSuccess: async () => {
      dispatchDraft({ type: 'clear' })
      await refresh()
    },
  })
  const review = useMutation({
    mutationFn: ({
      annotationId,
      decision,
    }: {
      annotationId: string
      decision: 'confirmed' | 'disputed' | 'rejected'
    }) => reviewManualAnnotation(annotationId, decision, reviewer),
    onSuccess: refresh,
  })
  const freeze = useMutation({
    mutationFn: () => freezeAnnotationSet(activeSetId),
    onSuccess: refresh,
  })

  const targetPicker = singleFinal ? (
    <section className="ov-sec an-target" aria-label="На какую реплику отвечает">
      <h3>На какую реплику отвечает</h3>
      <input
        className="vw-in"
        type="search"
        aria-label="Найти в разговоре"
        placeholder="Слова из реплики"
        value={targetQuery}
        onChange={(event) => setTargetQuery(event.target.value)}
      />
      {conversationMessagesQuery.error ? (
        <p className="mt-error" role="alert">
          Реплики не загрузились: {conversationMessagesQuery.error.message}
        </p>
      ) : null}
      <div className="vw-picks">
        {(conversationMessagesQuery.data?.items ?? []).map((message) => (
          <button
            key={message.message_id}
            type="button"
            aria-pressed={targetMessageId === message.message_id}
            onClick={() => setTargetMessageId(message.message_id)}
          >
            <span className="vw-pick-text">
              <span className="mt-serif">{message.text || 'Без текста'}</span>
              <small>
                {message.sender_name}, № {message.external_id}
              </small>
            </span>
          </button>
        ))}
      </div>
    </section>
  ) : null

  const graphSetButton = (
    <button
      type="button"
      className="vw-btn"
      onClick={() => createGraphSet.mutate()}
      disabled={createSet.isPending || createGraphSet.isPending}
    >
      {createGraphSet.isPending ? 'Создаём…' : 'Создать эталон для графа'}
    </button>
  )
  const createError = createSet.error ?? createGraphSet.error
  const createAlert = createError ? (
    <p className="mt-error" role="alert">
      Набор не создан: {createError.message}
    </p>
  ) : null

  if (setsQuery.isLoading) return <MethodLoading label={LABEL}>Загружаем наборы…</MethodLoading>
  if (!setsQuery.data?.length)
    return (
      <MethodEmpty
        label={LABEL}
        title={setsQuery.error ? 'Наборы не загрузились' : 'Эталонной разметки ещё нет'}
        text="Программа выберет до 80 реплик. Сессии целиком уйдут в обучение, настройку или проверку, а часть реплик независимо разметят двое."
        kind="annotations"
        caption="Реплика слева, независимые решения A и B справа."
        action={
          <div className="vw-acts">
            <RunButton
              primary
              pending={createSet.isPending}
              blocked={createGraphSet.isPending}
              pendingLabel="Создаём…"
              onRun={() => createSet.mutate()}
            >
              Создать пилотный набор
            </RunButton>
            {graphSetButton}
          </div>
        }
      >
        {createAlert}
        {setsQuery.error ? (
          <p className="mt-error" role="alert">
            {setsQuery.error.message}
          </p>
        ) : null}
        <AnalysisPreflight corpusId={corpusId} runType="human-annotation" selectedMessages={80} />
      </MethodEmpty>
    )

  const units = unitsQuery.data ?? []
  return (
    <MethodPage
      label={LABEL}
      title="Разметка"
      lead="Человек читает реплику и решает, что в ней есть. Чужие решения и итог скрыты до конца."
    >
      {unitsQuery.error ? (
        <p className="mt-error" role="alert">
          Реплики набора не загрузились: {unitsQuery.error.message}
        </p>
      ) : null}
      <AnnotationDesk
        sets={setsQuery.data}
        activeSetId={activeSetId}
        activeSet={activeSet}
        statistics={statisticsQuery.data}
        usesTaskJudgments={usesTaskJudgments}
        singleFinal={singleFinal || census}
        unitContext={contextQuery.data}
        units={units}
        unitsLoading={unitsQuery.isLoading}
        selectedUnit={selectedUnit}
        tasks={tasks}
        kind={kind}
        label={label}
        start={start}
        end={end}
        annotator={annotator}
        reviewer={reviewer}
        slot={effectiveSlot}
        judgmentStatus={judgmentStatus}
        draftAnnotations={drafts.items}
        draftError={drafts.error}
        freezePending={freeze.isPending}
        annotatePending={annotate.isPending || (usesTaskJudgments && contextQuery.isLoading)}
        reviewPending={review.isPending}
        freezeError={freeze.error}
        contextError={contextQuery.error}
        annotateError={annotate.error}
        reviewError={review.error}
        targetPicker={targetPicker}
        onSetChange={(value) => {
          setSelectedSetId(value)
          setSelectedUnitId('')
          setStart(0)
          setEnd(0)
          setSlot('A')
          dispatchDraft({ type: 'clear' })
          annotate.reset()
          freeze.reset()
        }}
        onUnitSelect={(unit) => {
          setSelectedUnitId(unit.id)
          setStart(0)
          setEnd(signs(unit.text).length)
          setSlot('A')
          dispatchDraft({ type: 'clear' })
          annotate.reset()
        }}
        onKindChange={(value) => {
          setKind(value)
          dispatchDraft({ type: 'clear' })
          annotate.reset()
        }}
        onLabelChange={setLabel}
        onStartChange={setStart}
        onEndChange={setEnd}
        onAnnotatorChange={setAnnotator}
        onReviewerChange={setReviewer}
        onSlotChange={(value) => {
          setSlot(value)
          dispatchDraft({ type: 'clear' })
          annotate.reset()
        }}
        onJudgmentStatusChange={(value) => {
          setJudgmentStatus(value)
          if (value !== 'PRESENT') dispatchDraft({ type: 'clear' })
        }}
        onAddDraft={() => {
          try {
            dispatchDraft({ type: 'add', annotation: buildCurrentAnnotation() })
          } catch (error) {
            dispatchDraft({
              type: 'error',
              message: error instanceof Error ? error.message : String(error),
            })
          }
        }}
        onRemoveDraft={(draftId) => dispatchDraft({ type: 'remove', draftId })}
        onAnnotate={(payload) => annotate.mutate(payload)}
        onReview={(annotationId, decision) => review.mutate({ annotationId, decision })}
        onFreeze={() => freeze.mutate()}
      />
      {activeSet ? (
        <ReferenceReliabilityPanel
          key={activeSet.id}
          annotationSet={activeSet}
          annotator={annotator}
          units={units}
          totalUnits={statisticsQuery.data?.total_units ?? units.length}
        />
      ) : null}
      <Fold title="Ещё один набор и технические сведения">
        <p>Эталон для графа проверяет, на какую реплику отвечает каждая из выбранных.</p>
        {graphSetButton}
        {createAlert}
        <AnalysisPreflight corpusId={corpusId} runType="human-annotation" selectedMessages={80} />
        {activeSet ? (
          <dl className="ov-dl">
            {(
              [
                ['Кодбук', `${activeSet.codebook_key}@${activeSet.codebook_version}`],
                ['Набор создан', dateTimeRu(activeSet.created_at)],
                ['Состояние набора', activeSet.manifest_hash?.slice(0, 12) ?? 'не заморожен'],
                ['Версия реплики', selectedUnit?.revision_id.slice(0, 12) ?? '—'],
                ['Хеш текста реплики', selectedUnit?.text_hash.slice(0, 12) ?? '—'],
              ] as const
            ).map(([name, text]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </Fold>
    </MethodPage>
  )
}
