import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Search, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  createComparison,
  createEvidenceSet,
  createInterpretation,
  createSavedInvestigation,
} from '../api/client'
import type {
  ComparisonStratumInput,
  EvidenceBasketItem,
  InterpretationLens,
  MessageItem,
  SavedInvestigationRead,
} from '../api/types'
import { BasketHead, BasketQuote } from './dialogs/BasketQuote'
import { basketItemKey, basketItemName } from './dialogs/basketItem'
import { CheckField, Dialog, Field } from './dialogs/Dialog'
import { ALL_LENSES, LENS_LABELS } from './ui/lenses'

type StratumDraftRow = {
  id: string
  /** Groups with the same name before and after are compared with each other. */
  name: string
  eligible: number
  confirmed: number
  unresolved: number
}

type InvestigationComposerModalProps = {
  open: boolean
  corpusId: string
  activeSnapshotId: string
  participants: Array<{ id: string; display_name: string }>
  items: EvidenceBasketItem[]
  onUpdateItem: (
    snapshotId: string,
    messageId: string,
    revisionId: string,
    patch: Partial<Pick<EvidenceBasketItem, 'role' | 'rationale'>>,
  ) => void
  onRemoveItem: (snapshotId: string, messageId: string, revisionId: string) => void
  onClearBasket: () => void
  onClose: () => void
  onCreatedInvestigation: (
    saved: SavedInvestigationRead | null,
    targetView: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens,
  ) => void
  /** The whole snapshot, for message numbers. */
  messages?: MessageItem[]
  onFindEvidence?: () => void
}

const COUNT_COLUMNS = [
  { key: 'eligible', label: 'Всего' },
  { key: 'confirmed', label: 'Подтверждено' },
  { key: 'unresolved', label: 'Неизвестно' },
] as const

let stratumSerial = 0
function emptyStratum(): StratumDraftRow {
  stratumSerial += 1
  return { id: `stratum-${stratumSerial}`, name: '', eligible: 0, confirmed: 0, unresolved: 0 }
}

function toStratumInputs(rows: StratumDraftRow[]): ComparisonStratumInput[] {
  return rows.map(({ name, eligible, confirmed, unresolved }) => ({
    stratum_key: name.trim(),
    label: name.trim(),
    eligible,
    confirmed,
    unresolved,
  }))
}

function slugKey(title: string): string {
  const base = title
    .toLowerCase()
    .replace(/[^a-z0-9а-яё]+/gi, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
  const suffix = Math.random().toString(36).slice(2, 8)
  return `inv-${base || 'claim'}-${suffix}`
}

function canonicalPairKey(a: string, b: string): string {
  const left = a.trim()
  const right = b.trim()
  if (!left || !right || left === right) return ''
  return left < right ? `${left}:${right}` : `${right}:${left}`
}

export function InvestigationComposerModal({
  open,
  corpusId,
  activeSnapshotId,
  participants,
  items,
  onUpdateItem,
  onRemoveItem,
  onClearBasket,
  onClose,
  onCreatedInvestigation,
  messages,
  onFindEvidence,
}: InvestigationComposerModalProps) {
  const queryClient = useQueryClient()
  const mountedRef = useRef(true)
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const [title, setTitle] = useState('')
  const [question, setQuestion] = useState('')
  const [lens, setLens] = useState<InterpretationLens>('intellectual')
  const [subjectType, setSubjectType] = useState<'group' | 'participant' | 'pair' | 'idea'>('group')
  const [subjectId, setSubjectId] = useState('')
  const [pairA, setPairA] = useState('')
  const [pairB, setPairB] = useState('')
  const [alsoPlaceInGroup, setAlsoPlaceInGroup] = useState(true)
  const [claim, setClaim] = useState('')
  const [scopeStatement, setScopeStatement] = useState('')
  const [alternativeExplanation, setAlternativeExplanation] = useState('')
  const [nextQuestion, setNextQuestion] = useState('')
  const [savePinned, setSavePinned] = useState(true)
  const [includeComparison, setIncludeComparison] = useState(false)
  const [comparisonKind, setComparisonKind] = useState<
    'period_rates' | 'contextual_slices' | 'pair_baseline'
  >('period_rates')
  const [comparisonUnit, setComparisonUnit] = useState('')
  const [beforeLabel, setBeforeLabel] = useState('Ранний период')
  const [afterLabel, setAfterLabel] = useState('Поздний период')
  const [beforeStrata, setBeforeStrata] = useState<StratumDraftRow[]>(() => [emptyStratum()])
  const [afterStrata, setAfterStrata] = useState<StratumDraftRow[]>(() => [emptyStratum()])
  const [submitErrorState, setSubmitErrorState] = useState<{
    corpusId: string
    message: string
  } | null>(null)

  // Resumable publish state so retrying after a partial failure never creates duplicate
  // EvidenceSets, Comparisons, or live InterpretationRevisions.
  const publishResumeRef = useRef<{
    evidenceSig: string
    evidenceSetId: string | null
    comparisonSig: string
    comparisonId: string | null
    interpSig: string
    interpretationKey: string | null
    interpretationIdempotencyKey: string | null
    interpretationRevisionId: string | null
    saveIdempotencyKey: string | null
  }>({
    evidenceSig: '',
    evidenceSetId: null,
    comparisonSig: '',
    comparisonId: null,
    interpSig: '',
    interpretationKey: null,
    interpretationIdempotencyKey: null,
    interpretationRevisionId: null,
    saveIdempotencyKey: null,
  })

  const submitError =
    submitErrorState?.corpusId === corpusId ? submitErrorState.message : null

  // All basket items must belong to the same corpus and snapshot!
  const scopedItems = useMemo(
    () => items.filter((item) => item.corpus_id === corpusId),
    [items, corpusId],
  )
  const distinctSnapshots = useMemo(
    () => Array.from(new Set(scopedItems.map((item) => item.snapshot_id))),
    [scopedItems],
  )
  const hasSnapshotConflict = distinctSnapshots.length > 1
  const targetSnapshotId = distinctSnapshots[0] ?? activeSnapshotId

  const invalidateAllViews = async (targetCorpusId: string) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['live-claims', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['corpus-participants', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['group-portrait', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['participant-portrait', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['relationship-pairs', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['idea-history', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['saved-investigations', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['saved-investigation', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', targetCorpusId] }),
    ])
  }

  const publishMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      snapshotId: string
      title: string
      question: string
      lens: InterpretationLens
      subjectType: 'group' | 'participant' | 'pair' | 'idea'
      subjectId: string | null
      alsoPlaceInGroup: boolean
      claim: string
      scopeStatement: string
      alternativeExplanation: string
      nextQuestion: string
      savePinned: boolean
      items: EvidenceBasketItem[]
      comparison: {
        kind: 'period_rates' | 'contextual_slices' | 'pair_baseline'
        unit: string
        beforeLabel: string
        afterLabel: string
        beforeStrata: ComparisonStratumInput[]
        afterStrata: ComparisonStratumInput[]
      } | null
    }) => {
      const evidencePayload = {
        snapshot_id: vars.snapshotId,
        title: vars.title,
        items: vars.items.map((item) => ({
          message_id: item.message_id,
          revision_id: item.revision_id,
          role: item.role,
          note: item.rationale.trim(),
        })),
        selection_provenance: {
          source: 'investigation_composer',
          question: vars.question,
        },
      }
      const evidenceSig = JSON.stringify({ corpusId: vars.corpusId, ...evidencePayload })

      // Step 1: Create or reuse EvidenceSet for unchanged evidence payload
      let evidenceSetId =
        publishResumeRef.current.evidenceSig === evidenceSig
          ? publishResumeRef.current.evidenceSetId
          : null

      if (!evidenceSetId) {
        const ev = await createEvidenceSet(vars.corpusId, evidencePayload)
        evidenceSetId = ev.id
        publishResumeRef.current = {
          evidenceSig,
          evidenceSetId,
          comparisonSig: '',
          comparisonId: null,
          interpSig: '',
          interpretationKey: null,
          interpretationIdempotencyKey: null,
          interpretationRevisionId: null,
          saveIdempotencyKey: null,
        }
      }

      // Step 1b: Optionally create or reuse Comparison artifact (Kitagawa + missingness bounds)
      let comparisonId: string | null = null
      if (vars.comparison) {
        const compPayload = {
          snapshot_id: vars.snapshotId,
          evidence_set_id: evidenceSetId,
          question: vars.question,
          comparison_kind: vars.comparison.kind,
          unit: vars.comparison.unit,
          before_label: vars.comparison.beforeLabel,
          after_label: vars.comparison.afterLabel,
          before_strata: vars.comparison.beforeStrata,
          after_strata: vars.comparison.afterStrata,
        }
        const comparisonSig = JSON.stringify({ corpusId: vars.corpusId, ...compPayload })
        comparisonId =
          publishResumeRef.current.comparisonSig === comparisonSig
            ? publishResumeRef.current.comparisonId
            : null
        if (!comparisonId) {
          const cmp = await createComparison(vars.corpusId, compPayload)
          comparisonId = cmp.id
          publishResumeRef.current = {
            ...publishResumeRef.current,
            comparisonSig,
            comparisonId,
            interpSig: '',
            interpretationKey: null,
            interpretationIdempotencyKey: null,
            interpretationRevisionId: null,
            saveIdempotencyKey: null,
          }
        }
      }

      const placements: Array<{
        view_type: 'group' | 'participant' | 'pair' | 'idea'
        subject_id: string | null
        lens: InterpretationLens
      }> = [
        {
          view_type: vars.subjectType,
          subject_id: vars.subjectType === 'group' ? null : vars.subjectId,
          lens: vars.lens,
        },
      ]
      if (vars.subjectType !== 'group' && vars.alsoPlaceInGroup) {
        placements.push({ view_type: 'group', subject_id: null, lens: vars.lens })
      }

      const interpSig = JSON.stringify({
        corpusId: vars.corpusId,
        snapshotId: vars.snapshotId,
        evidenceSetId,
        comparisonId,
        lens: vars.lens,
        subjectType: vars.subjectType,
        subjectId: vars.subjectType === 'group' ? null : vars.subjectId,
        claim: vars.claim,
        scopeStatement: vars.scopeStatement,
        alternativeExplanation: vars.alternativeExplanation.trim(),
        nextQuestion: vars.nextQuestion.trim(),
        placements,
      })

      // Step 2: Create or reuse InterpretationRevision with stable idempotency key
      let interpretationRevisionId =
        publishResumeRef.current.interpSig === interpSig
          ? publishResumeRef.current.interpretationRevisionId
          : null

      if (!interpretationRevisionId) {
        const interpretationKey =
          publishResumeRef.current.interpSig === interpSig &&
          publishResumeRef.current.interpretationKey
            ? publishResumeRef.current.interpretationKey
            : slugKey(vars.title)
        const interpretationIdempotencyKey =
          publishResumeRef.current.interpSig === interpSig &&
          publishResumeRef.current.interpretationIdempotencyKey
            ? publishResumeRef.current.interpretationIdempotencyKey
            : `composer-interp-${interpretationKey}`.slice(0, 120)

        publishResumeRef.current = {
          ...publishResumeRef.current,
          interpSig,
          interpretationKey,
          interpretationIdempotencyKey,
          interpretationRevisionId: null,
          saveIdempotencyKey: null,
        }

        const interp = await createInterpretation(vars.corpusId, {
          interpretation_key: interpretationKey,
          snapshot_id: vars.snapshotId,
          evidence_set_id: evidenceSetId,
          comparison_id: comparisonId,
          lens: vars.lens,
          subject_type: vars.subjectType,
          subject_id: vars.subjectType === 'group' ? null : vars.subjectId,
          claim: vars.claim,
          scope_statement: vars.scopeStatement,
          ...(vars.alternativeExplanation.trim()
            ? { alternative_explanation: vars.alternativeExplanation.trim() }
            : {}),
          ...(vars.nextQuestion.trim() ? { next_question: vars.nextQuestion.trim() } : {}),
          reviewer: 'pilot-author',
          placements,
          idempotency_key: interpretationIdempotencyKey,
        })
        interpretationRevisionId = interp.revision.id
        publishResumeRef.current = {
          ...publishResumeRef.current,
          interpretationRevisionId,
          saveIdempotencyKey: `composer-save-${interpretationKey}`.slice(0, 120),
        }
      }

      // Step 3: Optionally save pinned investigation; invalidate live views even if Step 3 fails
      // because Step 2 already published a live interpretation revision!
      let saved: SavedInvestigationRead | null = null
      if (vars.savePinned) {
        try {
          saved = await createSavedInvestigation(vars.corpusId, {
            title: vars.title,
            question: vars.question,
            pinned_snapshot_id: vars.snapshotId,
            pinned_interpretation_revision_ids: [interpretationRevisionId],
            ...(comparisonId ? { pinned_comparison_ids: [comparisonId] } : {}),
            scope: {
              lens: vars.lens,
              subject_type: vars.subjectType,
              subject_id: vars.subjectType === 'group' ? null : vars.subjectId,
            },
            idempotency_key: publishResumeRef.current.saveIdempotencyKey ?? undefined,
          })
        } catch (saveErr) {
          await invalidateAllViews(vars.corpusId)
          throw saveErr
        }
      }

      return { saved, vars }
    },
    onSuccess: async ({ saved, vars }) => {
      publishResumeRef.current = {
        evidenceSig: '',
        evidenceSetId: null,
        comparisonSig: '',
        comparisonId: null,
        interpSig: '',
        interpretationKey: null,
        interpretationIdempotencyKey: null,
        interpretationRevisionId: null,
        saveIdempotencyKey: null,
      }
      await invalidateAllViews(vars.corpusId)
      if (!mountedRef.current || activeCorpusRef.current !== vars.corpusId) {
        return
      }
      setSubmitErrorState(null)
      setTitle('')
      setQuestion('')
      setClaim('')
      setScopeStatement('')
      setAlternativeExplanation('')
      setNextQuestion('')
      setIncludeComparison(false)
      setComparisonKind('period_rates')
      setComparisonUnit('')
      setBeforeLabel('Ранний период')
      setAfterLabel('Поздний период')
      setBeforeStrata([emptyStratum()])
      setAfterStrata([emptyStratum()])
      onClearBasket()
      onClose()
      onCreatedInvestigation(saved, vars.subjectType, vars.subjectId, vars.lens)
    },
    onError: (err, vars) => {
      if (!mountedRef.current || activeCorpusRef.current !== vars.corpusId) {
        return
      }
      setSubmitErrorState({
        corpusId: vars.corpusId,
        message: err instanceof Error ? err.message : String(err),
      })
    },
  })

  if (!open) {
    return null
  }

  // Strictly validate participant IDs against current corpus roster so stale IDs never slip in.
  const effectiveParticipantId = participants.some((p) => p.id === subjectId)
    ? subjectId
    : (participants[0]?.id ?? '')

  const effectivePairA = participants.some((p) => p.id === pairA)
    ? pairA
    : (participants[0]?.id ?? '')
  const effectivePairB = participants.some((p) => p.id === pairB && p.id !== effectivePairA)
    ? pairB
    : (participants.find((p) => p.id !== effectivePairA)?.id ?? '')

  const effectiveSubjectId =
    subjectType === 'group'
      ? null
      : subjectType === 'participant'
        ? effectiveParticipantId
        : subjectType === 'pair'
          ? participants.length >= 2
            ? canonicalPairKey(effectivePairA, effectivePairB)
            : (() => {
                const parts = subjectId.split(':').map((s) => s.trim())
                return parts.length === 2 ? canonicalPairKey(parts[0], parts[1]) : ''
              })()
          : subjectId.trim()

  // What is still empty goes to the footer; what contradicts itself is shown as an error.
  const comparisonGap = (() => {
    if (!includeComparison) return null
    if (!comparisonUnit.trim()) return 'Напишите, что считает сравнение.'
    for (const rows of [beforeStrata, afterStrata]) {
      if (rows.some((row) => !row.name.trim())) return 'Назовите группы в обеих таблицах сравнения.'
      if (rows.every((row) => row.eligible === 0)) {
        return 'Впишите «всего» в обеих таблицах сравнения.'
      }
    }
    return null
  })()

  const comparisonError = (() => {
    if (!includeComparison) return null
    const check = (rows: StratumDraftRow[], side: string): string | null => {
      const seen = new Set<string>()
      for (const row of rows) {
        const name = row.name.trim()
        if (name && seen.has(name)) return `Группа «${name}» записана дважды (${side}).`
        seen.add(name)
        if (row.confirmed + row.unresolved > row.eligible) {
          return `${name ? `Группа «${name}»` : 'Группа без названия'} (${side}): подтверждённых и неизвестных вместе больше, чем «всего».`
        }
      }
      return null
    }
    return check(beforeStrata, beforeLabel || 'до') ?? check(afterStrata, afterLabel || 'после')
  })()

  const canSubmit =
    !publishMutation.isPending &&
    scopedItems.length > 0 &&
    !hasSnapshotConflict &&
    !comparisonGap &&
    !comparisonError &&
    Boolean(targetSnapshotId) &&
    Boolean(title.trim()) &&
    Boolean(question.trim()) &&
    Boolean(claim.trim()) &&
    Boolean(scopeStatement.trim()) &&
    (subjectType === 'group' || Boolean(effectiveSubjectId))

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!canSubmit) return
    setSubmitErrorState(null)
    publishMutation.mutate({
      corpusId,
      snapshotId: targetSnapshotId,
      title: title.trim(),
      question: question.trim(),
      lens,
      subjectType,
      subjectId: effectiveSubjectId,
      alsoPlaceInGroup,
      claim: claim.trim(),
      scopeStatement: scopeStatement.trim(),
      alternativeExplanation,
      nextQuestion,
      savePinned,
      items: scopedItems,
      comparison: includeComparison
        ? {
            kind: comparisonKind,
            unit: comparisonUnit.trim(),
            beforeLabel: beforeLabel.trim() || 'Ранний период',
            afterLabel: afterLabel.trim() || 'Поздний период',
            beforeStrata: toStratumInputs(beforeStrata),
            afterStrata: toStratumInputs(afterStrata),
          }
        : null,
    })
  }

  const busy = publishMutation.isPending
  const missing = [
    title.trim() ? '' : 'название',
    question.trim() ? '' : 'вопрос',
    claim.trim() ? '' : 'вывод',
    scopeStatement.trim() ? '' : 'границы',
  ].filter(Boolean)
  const why = busy
    ? 'Окно можно будет закрыть после сохранения.'
    : scopedItems.length === 0
      ? 'Нужна хотя бы одна реплика-доказательство.'
      : hasSnapshotConflict
        ? 'Оставьте реплики только из одного снимка.'
        : missing.length
          ? `Осталось заполнить: ${missing.join(', ')}.`
          : subjectType !== 'group' && !effectiveSubjectId
            ? 'Укажите, к кому или к чему относится вывод.'
            : (comparisonGap ?? (comparisonError ? 'Исправьте числа в сравнении.' : null))

  return (
    <Dialog
      title="Собрать исследование"
      subtitle="Вывод, доказательства и условия, при которых он может оказаться неверным."
      size="lg"
      busy={busy}
      why={why}
      onClose={onClose}
      onSubmit={handleSubmit}
      actions={
        <>
          <button type="button" className="vw-btn" disabled={busy} onClick={onClose}>
            Отмена
          </button>
          <button type="submit" className="vw-btn primary" disabled={!canSubmit}>
            {busy ? 'Сохраняем…' : 'Опубликовать исследование'}
          </button>
        </>
      }
    >
      {hasSnapshotConflict ? (
        <p className="dl-error" role="alert">
          В корзине смешаны реплики из разных снимков ({distinctSnapshots.length}). Уберите лишние:
          вывод опирается на один снимок.
        </p>
      ) : null}

      {scopedItems.length === 0 ? (
        <div className="dl-none">
          <h3>Доказательств пока нет</h3>
          <p>
            Вывод нельзя опубликовать без реплик. Добавьте хотя бы одну кнопкой «В доказательства» в
            поиске, источнике или портрете.
          </p>
          {onFindEvidence ? (
            <button type="button" className="vw-btn sm" onClick={onFindEvidence}>
              <Search aria-hidden="true" size={15} /> Найти реплики
            </button>
          ) : null}
        </div>
      ) : (
        <section className="dl-stack" aria-label="Выбранные доказательства">
          <BasketHead
            label="Доказательства"
            count={scopedItems.length}
            snapshotId={hasSnapshotConflict ? '' : targetSnapshotId}
            disabled={busy}
            onClear={onClearBasket}
          />
          <ul className="dl-basket">
            {scopedItems.map((item) => {
              const name = basketItemName(item, messages)
              const who = hasSnapshotConflict
                ? `${name}, снимок ${item.snapshot_id.slice(0, 8)}`
                : name
              return (
                <li key={basketItemKey(item)}>
                  <BasketQuote
                    item={item}
                    number={name === item.message_id ? '' : name}
                    showSnapshot={hasSnapshotConflict}
                  />
                  <div className="dl-evidence">
                    <select
                      aria-label={`Роль реплики ${who}`}
                      disabled={busy}
                      value={item.role}
                      onChange={(e) =>
                        onUpdateItem(item.snapshot_id, item.message_id, item.revision_id, {
                          role: e.target.value as EvidenceBasketItem['role'],
                        })
                      }
                    >
                      <option value="support">Поддержка</option>
                      <option value="exception">Исключение или осложнение</option>
                      <option value="context">Контекст</option>
                    </select>
                    <input
                      type="text"
                      disabled={busy}
                      aria-label={`Чем важна реплика ${who}`}
                      placeholder="Чем важна (необязательно)"
                      value={item.rationale}
                      onChange={(e) =>
                        onUpdateItem(item.snapshot_id, item.message_id, item.revision_id, {
                          rationale: e.target.value,
                        })
                      }
                    />
                    <button
                      type="button"
                      className="dl-icon"
                      disabled={busy}
                      aria-label={`Убрать реплику ${who}`}
                      onClick={() =>
                        onRemoveItem(item.snapshot_id, item.message_id, item.revision_id)
                      }
                    >
                      <Trash2 aria-hidden="true" size={16} />
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        </section>
      )}

      <div className="dl-fields">
        <Field label="Название исследования">
          <input
            type="text"
            placeholder="Например: как группа вводит термины"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        <Field label="Раздел размещения">
          <select
            value={subjectType}
            onChange={(e) => {
              setSubjectType(e.target.value as typeof subjectType)
              setSubjectId('')
            }}
          >
            <option value="group">Обзор группы</option>
            <option value="participant">Портрет участника</option>
            <option value="pair">Отношения (пара)</option>
            <option value="idea">Идея или ветка спора</option>
          </select>
        </Field>

        {subjectType === 'participant' ? (
          <Field label="Участник" full>
            <select value={effectiveParticipantId} onChange={(e) => setSubjectId(e.target.value)}>
              {participants.length === 0 ? <option value="">Загружаем участников…</option> : null}
              <ParticipantOptions participants={participants} />
            </select>
          </Field>
        ) : subjectType === 'pair' && participants.length >= 2 ? (
          <>
            <Field label="Первый участник пары">
              <select value={effectivePairA} onChange={(e) => setPairA(e.target.value)}>
                <ParticipantOptions participants={participants} />
              </select>
            </Field>
            <Field label="Второй участник пары">
              <select value={effectivePairB} onChange={(e) => setPairB(e.target.value)}>
                <ParticipantOptions
                  participants={participants.filter((p) => p.id !== effectivePairA)}
                />
              </select>
            </Field>
          </>
        ) : subjectType !== 'group' ? (
          <Field
            label={subjectType === 'pair' ? 'Ключ пары' : 'Ключ ветки'}
            hint={
              subjectType === 'pair'
                ? 'Два номера участников через двоеточие, id1:id2.'
                : 'Тот же ключ, с которым ветка сохранена в «Идеях и спорах».'
            }
            full
          >
            <input type="text" value={subjectId} onChange={(e) => setSubjectId(e.target.value)} />
          </Field>
        ) : null}
        {subjectType !== 'group' ? (
          <div className="full">
            <CheckField
              label="Показать вывод и в «Обзоре»"
              note="Это одна карточка в двух разделах, а не копия."
              checked={alsoPlaceInGroup}
              onChange={setAlsoPlaceInGroup}
            />
          </div>
        ) : null}

        <Field label="Исследовательский вопрос" full>
          <input
            type="text"
            maxLength={500}
            placeholder="Какой конкретный вопрос проверяется этими репликами?"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
        </Field>
        <Field label="Вывод" full>
          <textarea
            rows={2}
            placeholder="Сформулируйте проверяемый вывод, опираясь строго на прикреплённые реплики"
            value={claim}
            onChange={(e) => setClaim(e.target.value)}
          />
        </Field>
        <Field label="Границы применимости">
          <textarea
            rows={2}
            placeholder="Например: только период снимка, без личных сообщений"
            value={scopeStatement}
            onChange={(e) => setScopeStatement(e.target.value)}
          />
        </Field>
        <Field label="Сильнейшее другое объяснение">
          <textarea
            rows={2}
            placeholder="Что ещё может объяснить эти примеры?"
            value={alternativeExplanation}
            onChange={(e) => setAlternativeExplanation(e.target.value)}
          />
        </Field>
        <Field label="Что проверить дальше">
          <input
            type="text"
            placeholder="Какие реплики могли бы ослабить вывод?"
            value={nextQuestion}
            onChange={(e) => setNextQuestion(e.target.value)}
          />
        </Field>
        <Field label="Линза анализа">
          <select value={lens} onChange={(e) => setLens(e.target.value as InterpretationLens)}>
            {ALL_LENSES.map((id) => (
              <option key={id} value={id}>
                {LENS_LABELS[id]}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <CheckField
        label="Прикрепить количественное сравнение"
        note="Разложение Китагавы и границы для неизвестных случаев"
        checked={includeComparison}
        disabled={busy}
        onChange={setIncludeComparison}
      />
      {includeComparison ? (
        <section className="dl-compare" aria-label="Количественное сравнение">
          <div className="dl-fields four">
            <Field label="Тип сравнения">
              <select
                disabled={busy}
                value={comparisonKind}
                onChange={(e) => setComparisonKind(e.target.value as typeof comparisonKind)}
              >
                <option value="period_rates">Сравнение периодов</option>
                <option value="contextual_slices">Контекстные срезы</option>
                <option value="pair_baseline">База пары</option>
              </select>
            </Field>
            <Field label="Что считаем">
              <input
                type="text"
                maxLength={80}
                placeholder="Например: вопросы"
                disabled={busy}
                value={comparisonUnit}
                onChange={(e) => setComparisonUnit(e.target.value)}
              />
            </Field>
            <Field label="Подпись «до»">
              <input
                type="text"
                maxLength={160}
                disabled={busy}
                value={beforeLabel}
                onChange={(e) => setBeforeLabel(e.target.value)}
              />
            </Field>
            <Field label="Подпись «после»">
              <input
                type="text"
                maxLength={160}
                disabled={busy}
                value={afterLabel}
                onChange={(e) => setAfterLabel(e.target.value)}
              />
            </Field>
          </div>
          <div className="dl-tables">
            <StrataTable
              side="До"
              heading={beforeLabel || 'До'}
              rows={beforeStrata}
              disabled={busy}
              onChange={setBeforeStrata}
            />
            <StrataTable
              side="После"
              heading={afterLabel || 'После'}
              rows={afterStrata}
              disabled={busy}
              onChange={setAfterStrata}
            />
          </div>
          {comparisonError ? (
            <p className="dl-error" role="alert">
              {comparisonError}
            </p>
          ) : null}
          <p className="dl-note">
            Группы с одинаковым названием сравниваются между собой. Подтверждённые и неизвестные
            вместе не могут превышать «всего». Неизвестные расширяют границы, а не считаются
            отказами.
          </p>
        </section>
      ) : null}

      <CheckField
        label="Сразу закрепить в «Исследованиях»"
        note="Снимок и версия вывода останутся неизменными"
        checked={savePinned}
        onChange={setSavePinned}
      />

      {submitError ? (
        <p className="dl-error" role="alert">
          Не удалось опубликовать исследование: {submitError}
        </p>
      ) : null}
    </Dialog>
  )
}

function ParticipantOptions({
  participants,
}: {
  participants: Array<{ id: string; display_name: string }>
}) {
  return participants.map((p) => (
    <option key={p.id} value={p.id}>
      {p.display_name}
    </option>
  ))
}

function StrataTable({
  side,
  heading,
  rows,
  disabled,
  onChange,
}: {
  side: 'До' | 'После'
  heading: string
  rows: StratumDraftRow[]
  disabled: boolean
  onChange: (rows: StratumDraftRow[]) => void
}) {
  const patch = (id: string, change: Partial<StratumDraftRow>) =>
    onChange(rows.map((row) => (row.id === id ? { ...row, ...change } : row)))
  return (
    <div className="dl-stack">
      <h3>{heading}</h3>
      <table>
        <thead>
          <tr>
            <th scope="col">Группа</th>
            {COUNT_COLUMNS.map((column) => (
              <th key={column.key} scope="col">
                {column.label}
              </th>
            ))}
            <td />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={row.id}>
              <td>
                <input
                  type="text"
                  maxLength={120}
                  aria-label={`${side}, группа ${index + 1}: название`}
                  placeholder="Название"
                  disabled={disabled}
                  value={row.name}
                  onChange={(e) => patch(row.id, { name: e.target.value })}
                />
              </td>
              {COUNT_COLUMNS.map((column) => (
                <td key={column.key} data-label={column.label}>
                  <input
                    type="number"
                    min={0}
                    aria-label={`${side}, группа ${index + 1}: ${column.label.toLowerCase()}`}
                    placeholder="0"
                    disabled={disabled}
                    value={row[column.key] || ''}
                    onChange={(e) =>
                      patch(row.id, {
                        [column.key]: Math.max(0, Number.parseInt(e.target.value, 10) || 0),
                      })
                    }
                  />
                </td>
              ))}
              <td>
                <button
                  type="button"
                  className="dl-icon"
                  disabled={disabled || rows.length <= 1}
                  aria-label={`${side}: убрать группу ${index + 1}`}
                  onClick={() => onChange(rows.filter((other) => other.id !== row.id))}
                >
                  <Trash2 aria-hidden="true" size={15} />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button
        type="button"
        className="ov-link"
        disabled={disabled}
        aria-label={`Добавить группу, ${side.toLowerCase()}`}
        onClick={() => onChange([...rows, emptyStratum()])}
      >
        <Plus aria-hidden="true" size={15} /> Добавить группу
      </button>
    </div>
  )
}
