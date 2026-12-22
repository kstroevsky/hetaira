import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, BookmarkCheck, Plus, Scale, Trash2, X } from 'lucide-react'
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
  SavedInvestigationRead,
} from '../api/types'

type StratumDraftRow = {
  id: string
  stratum_key: string
  label: string
  eligible: number
  confirmed: number
  unresolved: number
}

const LENS_OPTIONS: Array<{ value: InterpretationLens; label: string }> = [
  { value: 'intellectual', label: 'Интеллектуальная' },
  { value: 'social', label: 'Социальная' },
  { value: 'relational', label: 'Отношенческая' },
  { value: 'cultural', label: 'Культурная' },
  { value: 'personal', label: 'Личная' },
  { value: 'historical', label: 'Историческая' },
]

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
}

function defaultBeforeStrata(): StratumDraftRow[] {
  return [{ id: 'b-1', stratum_key: 'main', label: '', eligible: 10, confirmed: 5, unresolved: 1 }]
}

function defaultAfterStrata(): StratumDraftRow[] {
  return [{ id: 'a-1', stratum_key: 'main', label: '', eligible: 10, confirmed: 6, unresolved: 1 }]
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
  const [comparisonUnit, setComparisonUnit] = useState('вопросы')
  const [beforeLabel, setBeforeLabel] = useState('Ранний период')
  const [afterLabel, setAfterLabel] = useState('Поздний период')
  const [beforeStrata, setBeforeStrata] = useState<StratumDraftRow[]>(defaultBeforeStrata)
  const [afterStrata, setAfterStrata] = useState<StratumDraftRow[]>(defaultAfterStrata)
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
      queryClient.invalidateQueries({ queryKey: ['group-portrait', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['participant-portrait', targetCorpusId] }),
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
      setComparisonUnit('вопросы')
      setBeforeLabel('Ранний период')
      setAfterLabel('Поздний период')
      setBeforeStrata(defaultBeforeStrata())
      setAfterStrata(defaultAfterStrata())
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

  // Close modal on Escape key only when no publish request is in flight.
  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !publishMutation.isPending) {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, publishMutation.isPending, onClose])

  if (!open) {
    return null
  }

  const safeClose = () => {
    if (publishMutation.isPending) return
    onClose()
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

  const comparisonValidationError = (() => {
    if (!includeComparison) return null
    if (question.trim().length > 500) {
      return 'Вопрос сравнения не должен превышать 500 символов.'
    }
    if (!comparisonUnit.trim()) return 'Укажите единицу анализа для сравнения.'
    if (comparisonUnit.trim().length > 80) {
      return 'Единица анализа не должна превышать 80 символов.'
    }
    if (beforeLabel.trim().length > 160 || afterLabel.trim().length > 160) {
      return 'Подписи периодов не должны превышать 160 символов.'
    }
    if (beforeStrata.length === 0 || afterStrata.length === 0) {
      return 'Нужна хотя бы одна страта в каждом периоде сравнения.'
    }
    const validateList = (rows: StratumDraftRow[], side: string): string | null => {
      const seen = new Set<string>()
      for (const row of rows) {
        const key = row.stratum_key.trim()
        if (!key) return `Пустой ключ страты (${side}).`
        if (key.length > 120) return `Ключ страты «${key.slice(0, 24)}…» превышает 120 символов.`
        if (row.label.trim().length > 240) {
          return `Подпись страты «${key}» превышает 240 символов.`
        }
        if (seen.has(key)) return `Дублирующийся ключ страты «${key}» (${side}).`
        seen.add(key)
        if (row.eligible < 0 || row.confirmed < 0 || row.unresolved < 0) {
          return `Отрицательные значения в страте «${key}» недопустимы.`
        }
        if (row.confirmed + row.unresolved > row.eligible) {
          return `В страте «${key}» (${side}) сумма confirmed + unresolved превышает eligible.`
        }
      }
      return null
    }
    return (
      validateList(beforeStrata, beforeLabel || 'До') ||
      validateList(afterStrata, afterLabel || 'После')
    )
  })()

  const canSubmit =
    !publishMutation.isPending &&
    scopedItems.length > 0 &&
    !hasSnapshotConflict &&
    !comparisonValidationError &&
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
            beforeStrata: beforeStrata.map((s) => ({
              stratum_key: s.stratum_key.trim(),
              label: s.label.trim() || s.stratum_key.trim(),
              eligible: s.eligible,
              confirmed: s.confirmed,
              unresolved: s.unresolved,
            })),
            afterStrata: afterStrata.map((s) => ({
              stratum_key: s.stratum_key.trim(),
              label: s.label.trim() || s.stratum_key.trim(),
              eligible: s.eligible,
              confirmed: s.confirmed,
              unresolved: s.unresolved,
            })),
          }
        : null,
    })
  }

  return (
    <div
      className="composer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Собрать исследование из доказательств"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          safeClose()
        }
      }}
    >
      <div className="composer-modal">
        <div className="composer-modal-head">
          <div>
            <span className="panel-kicker">КОНСТРУКТОР ИССЛЕДОВАНИЯ · P1.5</span>
            <h2>Собрать вывод и набор доказательств</h2>
          </div>
          <button
            type="button"
            className="secondary-btn"
            disabled={publishMutation.isPending}
            aria-label="Закрыть конструктор исследования"
            onClick={safeClose}
          >
            <X aria-hidden="true" size={16} /> Закрыть
          </button>
        </div>

        {hasSnapshotConflict ? (
          <div className="search-banner error" role="alert">
            <AlertTriangle aria-hidden="true" size={16} /> В корзине доказательств смешаны реплики
            из разных снимков ({distinctSnapshots.length}). Удалите лишние, чтобы набор
            доказательств был строго привязан к одному снимку.
          </div>
        ) : null}

        {scopedItems.length === 0 ? (
          <div className="search-banner info" role="status">
            Добавьте хотя бы одну реплику из поиска, источника или портрета кнопкой «В
            доказательства», чтобы зафиксировать набор исходных якорей.
          </div>
        ) : (
          <div className="composer-basket-list" aria-label="Выбранные доказательства">
            <div className="composer-basket-header">
              <strong>
                Якоря доказательств ({scopedItems.length})
                {!hasSnapshotConflict && targetSnapshotId ? (
                  <>
                    {' '}
                    · снимок <code>{targetSnapshotId.slice(0, 8)}</code>
                  </>
                ) : null}
              </strong>
              <button
                type="button"
                className="link-inline"
                disabled={publishMutation.isPending}
                onClick={onClearBasket}
              >
                Очистить корзину
              </button>
            </div>
            {scopedItems.map((item) => (
              <div
                key={`${item.snapshot_id}:${item.message_id}:${item.revision_id}`}
                className="composer-basket-item"
              >
                <div className="composer-basket-meta">
                  <strong>{item.sender_name}</strong>
                  <span className="atlas-pill">снимок {item.snapshot_id.slice(0, 8)}</span>
                  <span className="revision-chip">rev {item.revision_id.slice(0, 8)}</span>
                  <select
                    aria-label={`Роль доказательства ${item.message_id} (${item.snapshot_id.slice(0, 8)})`}
                    disabled={publishMutation.isPending}
                    value={item.role}
                    onChange={(e) =>
                      onUpdateItem(item.snapshot_id, item.message_id, item.revision_id, {
                        role: e.target.value as EvidenceBasketItem['role'],
                      })
                    }
                  >
                    <option value="support">Поддержка</option>
                    <option value="exception">Исключение / осложнение</option>
                    <option value="context">Контекст</option>
                  </select>
                  <button
                    type="button"
                    className="link-inline"
                    disabled={publishMutation.isPending}
                    aria-label={`Удалить доказательство ${item.message_id} (${item.snapshot_id.slice(0, 8)})`}
                    onClick={() =>
                      onRemoveItem(item.snapshot_id, item.message_id, item.revision_id)
                    }
                  >
                    <Trash2 aria-hidden="true" size={14} />
                  </button>
                </div>
                <p className="composer-basket-excerpt">{item.excerpt}</p>
                <input
                  type="text"
                  disabled={publishMutation.isPending}
                  aria-label={`Пояснение к доказательству ${item.message_id} (${item.snapshot_id.slice(0, 8)})`}
                  placeholder="Почему эта реплика важна (необязательно)"
                  value={item.rationale}
                  onChange={(e) =>
                    onUpdateItem(item.snapshot_id, item.message_id, item.revision_id, {
                      rationale: e.target.value,
                    })
                  }
                />
              </div>
            ))}
          </div>
        )}

        <form className="composer-form" onSubmit={handleSubmit}>
          <div className="composer-form-row">
            <label>
              Название исследования
              <input
                type="text"
                required
                placeholder="Например: Как группа объясняет локальные термины новичкам"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </label>
            <label>
              Линза анализа
              <select
                value={lens}
                onChange={(e) => setLens(e.target.value as InterpretationLens)}
              >
                {LENS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <label>
            Исследовательский вопрос
            <input
              type="text"
              required
              maxLength={500}
              placeholder="Какой конкретный вопрос проверяется этими репликами?"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
            />
          </label>

          <div className="composer-form-row">
            <label>
              Раздел размещения
              <select
                value={subjectType}
                onChange={(e) => {
                  const nextType = e.target.value as 'group' | 'participant' | 'pair' | 'idea'
                  setSubjectType(nextType)
                  setSubjectId('')
                }}
              >
                <option value="group">Обзор группы</option>
                <option value="participant">Портрет участника</option>
                <option value="pair">Отношения (пара)</option>
                <option value="idea">Идея / ветка спора</option>
              </select>
            </label>

            {subjectType === 'participant' ? (
              <label>
                Участник
                <select
                  value={effectiveParticipantId}
                  onChange={(e) => setSubjectId(e.target.value)}
                >
                  {participants.length === 0 ? (
                    <option value="">Загружаем участников…</option>
                  ) : null}
                  {participants.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.display_name}
                    </option>
                  ))}
                </select>
              </label>
            ) : subjectType === 'pair' && participants.length >= 2 ? (
              <div className="composer-form-row">
                <label>
                  Участник A
                  <select
                    aria-label="Участник A пары"
                    value={effectivePairA}
                    onChange={(e) => setPairA(e.target.value)}
                  >
                    {participants.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.display_name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Участник B
                  <select
                    aria-label="Участник B пары"
                    value={effectivePairB}
                    onChange={(e) => setPairB(e.target.value)}
                  >
                    {participants
                      .filter((p) => p.id !== effectivePairA)
                      .map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.display_name}
                        </option>
                      ))}
                  </select>
                </label>
              </div>
            ) : subjectType !== 'group' ? (
              <label>
                {subjectType === 'pair' ? 'Ключ пары (id1:id2)' : 'Ключ ветки (thread_key)'}
                <input
                  type="text"
                  required
                  value={subjectId}
                  onChange={(e) => setSubjectId(e.target.value)}
                />
              </label>
            ) : null}
          </div>

          {subjectType !== 'group' ? (
            <label className="composer-checkbox">
              <input
                type="checkbox"
                checked={alsoPlaceInGroup}
                onChange={(e) => setAlsoPlaceInGroup(e.target.checked)}
              />
              Разместить вывод также в «Обзоре» (связанная карточка в двух разделах)
            </label>
          ) : null}

          <label>
            Вывод (интерпретация)
            <textarea
              required
              rows={3}
              placeholder="Сформулируйте проверяемый вывод, опираясь строго на прикреплённые реплики"
              value={claim}
              onChange={(e) => setClaim(e.target.value)}
            />
          </label>

          <label>
            Границы применимости и ограничения
            <input
              type="text"
              required
              placeholder="Например: Только наблюдаемый период снимка; не охватывает личные сообщения"
              value={scopeStatement}
              onChange={(e) => setScopeStatement(e.target.value)}
            />
          </label>

          <div className="composer-form-row">
            <label>
              Сильнейшее альтернативное объяснение
              <input
                type="text"
                placeholder="Что ещё может объяснить эти примеры?"
                value={alternativeExplanation}
                onChange={(e) => setAlternativeExplanation(e.target.value)}
              />
            </label>
            <label>
              Следующий вопрос для проверки
              <input
                type="text"
                placeholder="Какие реплики могли бы ослабить вывод?"
                value={nextQuestion}
                onChange={(e) => setNextQuestion(e.target.value)}
              />
            </label>
          </div>

          <label className="composer-checkbox">
            <input
              type="checkbox"
              disabled={publishMutation.isPending}
              checked={includeComparison}
              onChange={(e) => setIncludeComparison(e.target.checked)}
            />
            <Scale aria-hidden="true" size={14} /> Прикрепить количественное сравнение (разложение
            Китагавы и границы при неразрешённых случаях)
          </label>

          {includeComparison ? (
            <div className="comparison-builder-box" aria-label="Конструктор сравнения Китагавы">
              <div className="composer-form-row">
                <label>
                  Тип сравнения
                  <select
                    aria-label="Тип сравнения"
                    disabled={publishMutation.isPending}
                    value={comparisonKind}
                    onChange={(e) =>
                      setComparisonKind(
                        e.target.value as 'period_rates' | 'contextual_slices' | 'pair_baseline',
                      )
                    }
                  >
                    <option value="period_rates">Сравнение периодов</option>
                    <option value="contextual_slices">Контекстные срезы</option>
                    <option value="pair_baseline">База пары</option>
                  </select>
                </label>
                <label>
                  Единица знаменателя
                  <input
                    type="text"
                    maxLength={80}
                    disabled={publishMutation.isPending}
                    value={comparisonUnit}
                    onChange={(e) => setComparisonUnit(e.target.value)}
                  />
                </label>
              </div>
              <div className="composer-form-row">
                <label>
                  Подпись периода / среза «До»
                  <input
                    type="text"
                    maxLength={160}
                    disabled={publishMutation.isPending}
                    value={beforeLabel}
                    onChange={(e) => setBeforeLabel(e.target.value)}
                  />
                </label>
                <label>
                  Подпись периода / среза «После»
                  <input
                    type="text"
                    maxLength={160}
                    disabled={publishMutation.isPending}
                    value={afterLabel}
                    onChange={(e) => setAfterLabel(e.target.value)}
                  />
                </label>
              </div>

              {(
                [
                  {
                    sideKey: 'before',
                    heading: `Страты «${beforeLabel || 'До'}»`,
                    rows: beforeStrata,
                    setter: setBeforeStrata,
                  },
                  {
                    sideKey: 'after',
                    heading: `Страты «${afterLabel || 'После'}»`,
                    rows: afterStrata,
                    setter: setAfterStrata,
                  },
                ] as const
              ).map((group) => (
                <div key={group.sideKey} className="strata-group-block">
                  <div className="composer-basket-header">
                    <strong>{group.heading}</strong>
                    <button
                      type="button"
                      className="link-inline"
                      disabled={publishMutation.isPending}
                      onClick={() =>
                        group.setter((prev) => [
                          ...prev,
                          {
                            id: `${group.sideKey}-${Date.now()}-${prev.length + 1}`,
                            stratum_key: `s${prev.length + 1}`,
                            label: '',
                            eligible: 10,
                            confirmed: 5,
                            unresolved: 0,
                          },
                        ])
                      }
                    >
                      <Plus aria-hidden="true" size={13} /> Добавить страту
                    </button>
                  </div>
                  {group.rows.map((row, idx) => (
                    <div key={row.id} className="stratum-row-grid">
                      <label>
                        Ключ
                        <input
                          type="text"
                          maxLength={120}
                          aria-label={`${group.sideKey} ключ страты ${idx + 1}`}
                          disabled={publishMutation.isPending}
                          value={row.stratum_key}
                          onChange={(e) =>
                            group.setter((prev) =>
                              prev.map((r) =>
                                r.id === row.id ? { ...r, stratum_key: e.target.value } : r,
                              ),
                            )
                          }
                        />
                      </label>
                      <label>
                        Подпись
                        <input
                          type="text"
                          maxLength={240}
                          aria-label={`${group.sideKey} подпись страты ${idx + 1}`}
                          placeholder={row.stratum_key || 'Подпись контекста'}
                          disabled={publishMutation.isPending}
                          value={row.label}
                          onChange={(e) =>
                            group.setter((prev) =>
                              prev.map((r) =>
                                r.id === row.id ? { ...r, label: e.target.value } : r,
                              ),
                            )
                          }
                        />
                      </label>
                      <label>
                        Всего (eligible)
                        <input
                          type="number"
                          min={0}
                          aria-label={`${group.sideKey} eligible страты ${idx + 1}`}
                          disabled={publishMutation.isPending}
                          value={row.eligible}
                          onChange={(e) =>
                            group.setter((prev) =>
                              prev.map((r) =>
                                r.id === row.id
                                  ? { ...r, eligible: Math.max(0, Number.parseInt(e.target.value, 10) || 0) }
                                  : r,
                              ),
                            )
                          }
                        />
                      </label>
                      <label>
                        Подтв. (confirmed)
                        <input
                          type="number"
                          min={0}
                          aria-label={`${group.sideKey} confirmed страты ${idx + 1}`}
                          disabled={publishMutation.isPending}
                          value={row.confirmed}
                          onChange={(e) =>
                            group.setter((prev) =>
                              prev.map((r) =>
                                r.id === row.id
                                  ? { ...r, confirmed: Math.max(0, Number.parseInt(e.target.value, 10) || 0) }
                                  : r,
                              ),
                            )
                          }
                        />
                      </label>
                      <label>
                        Неразр. (unresolved)
                        <input
                          type="number"
                          min={0}
                          aria-label={`${group.sideKey} unresolved страты ${idx + 1}`}
                          disabled={publishMutation.isPending}
                          value={row.unresolved}
                          onChange={(e) =>
                            group.setter((prev) =>
                              prev.map((r) =>
                                r.id === row.id
                                  ? { ...r, unresolved: Math.max(0, Number.parseInt(e.target.value, 10) || 0) }
                                  : r,
                              ),
                            )
                          }
                        />
                      </label>
                      <button
                        type="button"
                        className="link-inline"
                        disabled={publishMutation.isPending || group.rows.length <= 1}
                        aria-label={`Удалить страту ${idx + 1} (${group.sideKey})`}
                        onClick={() =>
                          group.setter((prev) => prev.filter((r) => r.id !== row.id))
                        }
                      >
                        <Trash2 aria-hidden="true" size={13} />
                      </button>
                    </div>
                  ))}
                </div>
              ))}
              {comparisonValidationError ? (
                <div className="search-banner error" role="alert">
                  {comparisonValidationError}
                </div>
              ) : null}
            </div>
          ) : null}

          <label className="composer-checkbox">
            <input
              type="checkbox"
              checked={savePinned}
              onChange={(e) => setSavePinned(e.target.checked)}
            />
            Сразу сохранить как закреплённое исследование (в разделе «Исследования»)
          </label>

          {submitError ? (
            <div className="search-banner error" role="alert">
              Не удалось опубликовать исследование: {submitError}
            </div>
          ) : null}

          <div className="composer-form-actions">
            <button
              type="button"
              className="secondary-btn"
              disabled={publishMutation.isPending}
              onClick={safeClose}
            >
              Отмена
            </button>
            <button type="submit" className="primary-btn" disabled={!canSubmit}>
              <BookmarkCheck aria-hidden="true" size={16} />{' '}
              {publishMutation.isPending ? 'Сохраняем…' : 'Опубликовать исследование'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
