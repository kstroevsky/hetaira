import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  BookmarkPlus,
  ExternalLink,
  GitBranch,
  History,
  MessageSquareWarning,
  Scale,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  createEvidenceSet,
  createInterpretationChallenge,
  createSavedInvestigation,
  supersedeInterpretation,
} from '../api/client'
import type {
  ComparisonArtifactRead,
  EvidenceBasketItem,
  EvidenceSetItem,
  EvidenceSetRead,
  InterpretationChallengeRead,
  InterpretationHistoryEntry,
  InterpretationLens,
  InterpretationRevisionRead,
  SavedInvestigationLiveState,
  SavedInvestigationRead,
  SharedPlacementSummary,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'

const LENS_LABELS: Record<InterpretationLens, string> = {
  intellectual: 'Интеллектуальная',
  social: 'Социальная',
  relational: 'Отношенческая',
  cultural: 'Культурная',
  personal: 'Личная',
  historical: 'Историческая',
}

const STATUS_LABELS: Record<string, string> = {
  accepted: 'Принято',
  pending_review: 'Требует пересмотра',
  narrowed: 'Сужено',
  superseded: 'Заменено',
  rejected: 'Отклонено',
  insufficient_evidence: 'Недостаточно данных',
}

function formatPp(value: number | null | undefined): string {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${value.toFixed(1)} п.п.`
}

function formatRatePct(value: number | null | undefined): string {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—'
  return `${value.toFixed(1)}%`
}

type SharedInterpretationCardProps = {
  revision: InterpretationRevisionRead
  evidenceSet: EvidenceSetRead | null
  comparison: ComparisonArtifactRead | null
  challenges: InterpretationChallengeRead[]
  revisionHistory: InterpretationHistoryEntry[]
  liveStatus?: 'current' | 'pending_review'
  invalidationReason?: string | null
  invalidatedByEventId?: string | null
  pendingInvalidationEventIds?: string[]
  sharedPlacements?: SharedPlacementSummary[]
  participantNames?: Record<string, string>
  readOnlyPinned?: boolean
  pinnedLiveState?: SavedInvestigationLiveState
  basketItems?: EvidenceBasketItem[]
  onRemoveBasketItems?: (
    corpusId: string,
    items: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
  ) => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement?: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onOpenSavedInvestigation?: (investigation: SavedInvestigationRead) => void
}

export function SharedInterpretationCard({
  revision,
  evidenceSet,
  comparison,
  challenges,
  revisionHistory,
  liveStatus = 'current',
  invalidationReason = null,
  invalidatedByEventId = null,
  pendingInvalidationEventIds,
  sharedPlacements = [],
  participantNames = {},
  readOnlyPinned = false,
  pinnedLiveState,
  basketItems = [],
  onRemoveBasketItems,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
}: SharedInterpretationCardProps) {
  const queryClient = useQueryClient()
  const mountedRef = useRef(true)
  const activeRevisionRef = useRef(`${revision.corpus_id}:${revision.id}`)
  activeRevisionRef.current = `${revision.corpus_id}:${revision.id}`

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const [activeForm, setActiveForm] = useState<'none' | 'challenge' | 'supersede' | 'save'>('none')
  const [actionError, setActionError] = useState<string | null>(null)
  const [savedRecord, setSavedRecord] = useState<SavedInvestigationRead | null>(null)
  const [showHistory, setShowHistory] = useState(false)

  // Challenge form state
  const [challengeOutcome, setChallengeOutcome] = useState<
    'support' | 'narrower_wording' | 'changed_interpretation' | 'insufficient_evidence'
  >('narrower_wording')
  const [challengeRationale, setChallengeRationale] = useState('')
  const [challengeNextQuestion, setChallengeNextQuestion] = useState(revision.next_question)
  const [challengeAttachBasket, setChallengeAttachBasket] = useState(false)
  const [challengeSupersede, setChallengeSupersede] = useState(true)
  const [challengeClaim, setChallengeClaim] = useState(revision.claim)
  const [challengeScope, setChallengeScope] = useState(revision.scope_statement)
  const [challengeAlternative, setChallengeAlternative] = useState(
    revision.alternative_explanation,
  )
  const effectivePendingEventIds = useMemo(() => {
    if (pendingInvalidationEventIds && pendingInvalidationEventIds.length > 0) {
      return Array.from(new Set(pendingInvalidationEventIds.filter(Boolean)))
    }
    return invalidatedByEventId ? [invalidatedByEventId] : []
  }, [pendingInvalidationEventIds, invalidatedByEventId])
  const pendingEventsKey = effectivePendingEventIds.join(',')

  const [challengeAckDeps, setChallengeAckDeps] = useState(false)

  // Direct supersede form state
  const [supersedeClaim, setSupersedeClaim] = useState(revision.claim)
  const [supersedeScope, setSupersedeScope] = useState(revision.scope_statement)
  const [supersedeAlternative, setSupersedeAlternative] = useState(
    revision.alternative_explanation,
  )
  const [supersedeNextQuestion, setSupersedeNextQuestion] = useState(revision.next_question)
  const [supersedeStatus, setSupersedeStatus] = useState<
    'accepted' | 'narrowed' | 'insufficient_evidence' | 'rejected'
  >('narrowed')
  const [supersedeAckDeps, setSupersedeAckDeps] = useState(false)

  // Save investigation form state
  const [saveTitle, setSaveTitle] = useState(`Расследование: ${revision.interpretation_key}`)
  const [saveQuestion, setSaveQuestion] = useState(
    revision.next_question || `Проверка вывода «${revision.claim.slice(0, 80)}»`,
  )
  const [saveNotes, setSaveNotes] = useState('')

  // Matching basket turns bound strictly to this revision's corpus & snapshot!
  const matchingBasketItems = useMemo(
    () =>
      basketItems.filter(
        (item) =>
          item.corpus_id === revision.corpus_id && item.snapshot_id === revision.snapshot_id,
      ),
    [basketItems, revision.corpus_id, revision.snapshot_id],
  )

  // Decoupled resumable refs: Step-1 EvidenceSet reuse is keyed strictly by evidence payload
  // (including rationale!), while Step-2 challenge idempotency is keyed by challenge fields.
  const evidenceResumeRef = useRef<{ sig: string; evidenceSetId: string | null }>({
    sig: '',
    evidenceSetId: null,
  })
  const challengeIdemRef = useRef<{ sig: string; key: string }>({ sig: '', key: '' })
  const supersedeIdemRef = useRef<{ sig: string; key: string }>({ sig: '', key: '' })

  useEffect(() => {
    setActionError(null)
    setActiveForm('none')
    setSavedRecord(null)
    setChallengeRationale('')
    setChallengeNextQuestion(revision.next_question)
    setChallengeAttachBasket(false)
    setChallengeClaim(revision.claim)
    setChallengeScope(revision.scope_statement)
    setChallengeAlternative(revision.alternative_explanation)
    setChallengeAckDeps(false)
    setSupersedeClaim(revision.claim)
    setSupersedeScope(revision.scope_statement)
    setSupersedeAlternative(revision.alternative_explanation)
    setSupersedeNextQuestion(revision.next_question)
    setSupersedeAckDeps(false)
    setSaveTitle(`Расследование: ${revision.interpretation_key}`)
    setSaveQuestion(revision.next_question || `Проверка вывода «${revision.claim.slice(0, 80)}»`)
    setSaveNotes('')
    evidenceResumeRef.current = { sig: '', evidenceSetId: null }
    challengeIdemRef.current = { sig: '', key: '' }
    supersedeIdemRef.current = { sig: '', key: '' }
  }, [
    revision.id,
    revision.claim,
    revision.scope_statement,
    revision.alternative_explanation,
    revision.interpretation_key,
    revision.next_question,
    liveStatus,
  ])

  // R2-04a: Whenever background refetch changes pending invalidation events (even while
  // liveStatus stays 'pending_review'), uncheck opt-in ack boxes so unseen events require
  // explicit user confirmation without wiping typed text drafts.
  useEffect(() => {
    setChallengeAckDeps(false)
    setSupersedeAckDeps(false)
  }, [pendingEventsKey])

  const invalidateClaimConsumers = async (targetCorpusId: string) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['live-claims', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['group-portrait', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['participant-portrait', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['saved-investigations', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['saved-investigation', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['relationship-pairs', targetCorpusId] }),
      queryClient.invalidateQueries({ queryKey: ['idea-history', targetCorpusId] }),
    ])
  }

  const challengeMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      snapshotId: string
      revisionId: string
      outcome: 'support' | 'narrower_wording' | 'changed_interpretation' | 'insufficient_evidence'
      rationale: string
      nextQuestion: string
      attachBasketItems: EvidenceBasketItem[]
      createSuperseding: boolean
      updatedClaim: string
      updatedScope: string
      updatedAlternative: string
      acknowledgedInvalidationIds: string[]
    }) => {
      // Step 1: Create or reuse contrary EvidenceSet strictly by evidence content (incl. rationale)
      let contraryEvidenceSetId: string | null = null
      if (vars.attachBasketItems.length > 0) {
        const evidenceItemsPayload = vars.attachBasketItems.map((item) => ({
          message_id: item.message_id,
          revision_id: item.revision_id,
          role: (item.role === 'support' ? 'exception' : item.role) as
            | 'support'
            | 'exception'
            | 'context',
          note: item.rationale.trim(),
        }))
        const evidenceSig = JSON.stringify({
          corpusId: vars.corpusId,
          snapshotId: vars.snapshotId,
          revisionId: vars.revisionId,
          items: evidenceItemsPayload,
        })
        if (
          evidenceResumeRef.current.sig === evidenceSig &&
          evidenceResumeRef.current.evidenceSetId
        ) {
          contraryEvidenceSetId = evidenceResumeRef.current.evidenceSetId
        } else {
          const contraryEv = await createEvidenceSet(vars.corpusId, {
            snapshot_id: vars.snapshotId,
            title: `Контрпримеры к ${vars.revisionId.slice(0, 8)}`,
            items: evidenceItemsPayload,
            selection_provenance: {
              source: 'challenge_composer',
              challenged_revision_id: vars.revisionId,
            },
          })
          contraryEvidenceSetId = contraryEv.id
          evidenceResumeRef.current = { sig: evidenceSig, evidenceSetId: contraryEvidenceSetId }
        }
      }

      // Step 2: Stable idempotency key for the challenge payload
      const challengeSig = JSON.stringify({
        corpusId: vars.corpusId,
        revisionId: vars.revisionId,
        outcome: vars.outcome,
        rationale: vars.rationale,
        nextQuestion: vars.nextQuestion,
        contraryEvidenceSetId,
        createSuperseding: vars.createSuperseding,
        updatedClaim: vars.updatedClaim,
        updatedScope: vars.updatedScope,
        updatedAlternative: vars.updatedAlternative,
        acknowledgedInvalidationIds: vars.acknowledgedInvalidationIds,
      })
      const idempotencyKey =
        challengeIdemRef.current.sig === challengeSig && challengeIdemRef.current.key
          ? challengeIdemRef.current.key
          : `ch-${vars.revisionId.slice(0, 32)}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`.slice(
              0,
              120,
            )
      challengeIdemRef.current = { sig: challengeSig, key: idempotencyKey }

      return createInterpretationChallenge(vars.corpusId, vars.revisionId, {
        outcome: vars.outcome,
        rationale: vars.rationale,
        next_question: vars.nextQuestion,
        contrary_evidence_set_id: contraryEvidenceSetId,
        create_superseding_revision: vars.createSuperseding,
        updated_claim: vars.createSuperseding ? vars.updatedClaim : undefined,
        updated_scope_statement: vars.createSuperseding ? vars.updatedScope : undefined,
        updated_alternative_explanation: vars.createSuperseding
          ? vars.updatedAlternative
          : undefined,
        ...(vars.createSuperseding && vars.acknowledgedInvalidationIds.length > 0
          ? { acknowledged_invalidation_ids: vars.acknowledgedInvalidationIds }
          : {}),
        idempotency_key: idempotencyKey,
      })
    },
    onSuccess: async (_data, vars) => {
      // Remove attached basket items immediately for vars.corpusId BEFORE awaiting query
      // invalidations so superseding rev-1 -> rev-2 during refetch never skips cleanup (R2-01).
      if (vars.attachBasketItems.length > 0 && onRemoveBasketItems) {
        onRemoveBasketItems(
          vars.corpusId,
          vars.attachBasketItems.map((item) => ({
            snapshotId: item.snapshot_id,
            messageId: item.message_id,
            revisionId: item.revision_id,
          })),
        )
      }
      if (mountedRef.current && activeRevisionRef.current === `${vars.corpusId}:${vars.revisionId}`) {
        evidenceResumeRef.current = { sig: '', evidenceSetId: null }
        challengeIdemRef.current = { sig: '', key: '' }
        setActionError(null)
        setChallengeRationale('')
        setChallengeAttachBasket(false)
        setChallengeAckDeps(false)
        setActiveForm('none')
      }
      await invalidateClaimConsumers(vars.corpusId)
    },
    onError: (err, vars) => {
      if (!mountedRef.current || activeRevisionRef.current !== `${vars.corpusId}:${vars.revisionId}`) {
        return
      }
      setActionError(err instanceof Error ? err.message : String(err))
    },
  })

  const supersedeMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      revisionId: string
      interpretationKey: string
      predecessorRevisionId: string
      claim: string
      scopeStatement: string
      alternativeExplanation: string
      nextQuestion: string
      status: 'accepted' | 'narrowed' | 'insufficient_evidence' | 'rejected'
      acknowledgedInvalidationIds: string[]
    }) => {
      const sig = JSON.stringify(vars)
      const key =
        supersedeIdemRef.current.sig === sig && supersedeIdemRef.current.key
          ? supersedeIdemRef.current.key
          : `sup-${vars.predecessorRevisionId.slice(0, 32)}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`.slice(
              0,
              120,
            )
      supersedeIdemRef.current = { sig, key }
      return supersedeInterpretation(vars.corpusId, vars.interpretationKey, {
        predecessor_revision_id: vars.predecessorRevisionId,
        claim: vars.claim,
        scope_statement: vars.scopeStatement,
        alternative_explanation: vars.alternativeExplanation,
        next_question: vars.nextQuestion,
        status: vars.status,
        ...(vars.acknowledgedInvalidationIds.length > 0
          ? { acknowledged_invalidation_ids: vars.acknowledgedInvalidationIds }
          : {}),
        idempotency_key: key,
      })
    },
    onSuccess: async (_data, vars) => {
      await invalidateClaimConsumers(vars.corpusId)
      if (!mountedRef.current || activeRevisionRef.current !== `${vars.corpusId}:${vars.revisionId}`) {
        return
      }
      supersedeIdemRef.current = { sig: '', key: '' }
      setActionError(null)
      setSupersedeAckDeps(false)
      setActiveForm('none')
    },
    onError: (err, vars) => {
      if (!mountedRef.current || activeRevisionRef.current !== `${vars.corpusId}:${vars.revisionId}`) {
        return
      }
      setActionError(err instanceof Error ? err.message : String(err))
    },
  })

  const saveMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      snapshotId: string
      revisionId: string
      lens: InterpretationLens
      subjectId: string | null
      title: string
      question: string
      notes: string
    }) =>
      createSavedInvestigation(vars.corpusId, {
        title: vars.title,
        question: vars.question,
        pinned_snapshot_id: vars.snapshotId,
        pinned_interpretation_revision_ids: [vars.revisionId],
        scope: { lens: vars.lens, subject_id: vars.subjectId },
        notes: vars.notes,
      }),
    onSuccess: (created, vars) => {
      void queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] })
      if (!mountedRef.current || activeRevisionRef.current !== `${vars.corpusId}:${vars.revisionId}`) {
        return
      }
      setActionError(null)
      setSavedRecord(created)
      setActiveForm('none')
    },
    onError: (err, vars) => {
      if (!mountedRef.current || activeRevisionRef.current !== `${vars.corpusId}:${vars.revisionId}`) {
        return
      }
      setActionError(err instanceof Error ? err.message : String(err))
    },
  })

  const isMutating =
    challengeMutation.isPending || supersedeMutation.isPending || saveMutation.isPending

  const supportingItems = (evidenceSet?.items ?? []).filter(
    (item) => item.role === 'support' || item.role === 'context',
  )
  const complicatingItems = (evidenceSet?.items ?? []).filter(
    (item) => item.role === 'exception' || item.role === 'absent_search',
  )

  const handleOpenItem = (item: EvidenceSetItem) => {
    if (!item.message_id || !item.revision_id) return
    onOpenSourceAnchor({
      corpusId: revision.corpus_id,
      snapshotId: revision.snapshot_id,
      messageId: item.message_id,
      revisionId: item.revision_id,
      ...(item.start_codepoint != null && item.end_codepoint != null
        ? {
            startCodepoint: item.start_codepoint,
            endCodepoint: item.end_codepoint,
            spanHash: item.exact_text_hash,
          }
        : {}),
    })
  }

  const kit = comparison?.computed_result.kitagawa_decomposition
  const bounds = comparison?.computed_result.missingness_bounds

  return (
    <article
      className={`shared-claim-card${liveStatus === 'pending_review' ? ' pending-review' : ''}`}
      aria-label={`Вывод ${revision.interpretation_key}`}
    >
      <header className="shared-claim-header">
        <div className="shared-claim-badges">
          <span className="lens-badge">{LENS_LABELS[revision.lens] ?? revision.lens}</span>
          <span className="revision-chip">v{revision.version}</span>
          <span className="revision-chip">снимок {revision.snapshot_id.slice(0, 8)}</span>
          <span className={`claim-status-pill status-${revision.status}`}>
            {STATUS_LABELS[revision.status] ?? revision.status}
          </span>
          {readOnlyPinned ? (
            <span className="revision-chip">Закреплённая историческая ревизия</span>
          ) : null}
        </div>
        {sharedPlacements.length > 0 && onNavigatePlacement ? (
          <div className="shared-placement-links" aria-label="Связанные представления вывода">
            <span>Разделяется в:</span>
            {sharedPlacements.map((pl) => {
              let label = 'Обзор (группа)'
              if (pl.view_type === 'participant') {
                label = `Участник: ${(pl.subject_id && participantNames[pl.subject_id]) || pl.subject_id || '—'}`
              } else if (pl.view_type === 'pair') {
                const [aId, bId] = (pl.subject_id ?? '').split(':')
                const pairLabel =
                  aId && bId
                    ? `${participantNames[aId] || aId} ↔ ${participantNames[bId] || bId}`
                    : pl.subject_id || '—'
                label = `Пара: ${pairLabel}`
              } else if (pl.view_type === 'idea') {
                label = `Идея: ${pl.subject_id || '—'}`
              }
              return (
                <button
                  key={pl.placement_id}
                  type="button"
                  className="placement-jump-btn"
                  onClick={() => onNavigatePlacement(pl.view_type, pl.subject_id, pl.lens)}
                >
                  {label}
                </button>
              )
            })}
          </div>
        ) : null}
      </header>

      {!readOnlyPinned && liveStatus === 'pending_review' ? (
        <div className="search-banner partial" role="alert">
          <AlertTriangle aria-hidden="true" size={16} />
          <div>
            <strong>Требует пересмотра: изменилась зависимость.</strong>{' '}
            {invalidationReason || 'Исходные данные или карта идентичности были обновлены.'}
          </div>
        </div>
      ) : null}

      {readOnlyPinned && pinnedLiveState && (pinnedLiveState.superseded_in_live || pinnedLiveState.pending_review_in_live) ? (
        <div className="search-banner info" role="status">
          <GitBranch aria-hidden="true" size={16} />
          <div>
            <strong>Живое состояние изменилось после сохранения:</strong>{' '}
            {pinnedLiveState.superseded_in_live
              ? `в живых видах активна версия v${pinnedLiveState.latest_version} (закреплена v${revision.version}). `
              : null}
            {pinnedLiveState.pending_review_in_live
              ? `живая карточка переведена в статус «Требует пересмотра» (${pinnedLiveState.live_invalidation_reasons.join('; ') || 'обновлена зависимость'}).`
              : null}
          </div>
        </div>
      ) : null}

      <div className="shared-claim-body">
        <p className="shared-claim-text">{revision.claim}</p>
        <p className="shared-claim-meta">
          <strong>Область применимости:</strong> {revision.scope_statement}
        </p>
        {revision.alternative_explanation ? (
          <p className="shared-claim-meta">
            <strong>Альтернативное объяснение:</strong> {revision.alternative_explanation}
          </p>
        ) : null}
        {revision.next_question ? (
          <p className="shared-claim-meta">
            <strong>Следующий вопрос:</strong> {revision.next_question}
          </p>
        ) : null}
      </div>

      {comparison ? (
        <section className="comparison-block" aria-label="Количественное сравнение и разложение">
          <div className="comparison-head">
            <Scale aria-hidden="true" size={16} />
            <strong>{comparison.question}</strong>
            <span className="revision-chip">единица: {comparison.unit}</span>
          </div>
          {comparison.computed_result.status === 'unavailable' ? (
            <div className="search-banner partial">
              Сравнение недоступно ({comparison.computed_result.reason}).
            </div>
          ) : (
            <div className="comparison-metrics-grid">
              <div className="comparison-metric-card">
                <span className="metric-kicker">Наблюдаемая доля</span>
                <div className="metric-value-line">
                  {formatRatePct(comparison.computed_result.pooled_before_pp)} →{' '}
                  {formatRatePct(comparison.computed_result.pooled_after_pp)}
                </div>
                <span className="metric-sub">
                  Суммарный сдвиг: {formatPp(comparison.computed_result.total_change_pp)}
                </span>
              </div>

              {kit ? (
                <div className="comparison-metric-card">
                  <span className="metric-kicker">Разложение Китагавы (common support)</span>
                  {kit.status === 'available' ? (
                    <>
                      <div className="metric-value-line">
                        Внутри контекстов: <strong>{formatPp(kit.within_context_change_pp)}</strong>{' '}
                        · Состав: <strong>{formatPp(kit.composition_change_pp)}</strong>
                      </div>
                      <span className="metric-sub">
                        {kit.direction_reversal
                          ? 'Сдвиг состава меняет знак общего тренда (парадокс Симпсона).'
                          : `Итого на общей области: ${formatPp(kit.total_common_change_pp)}`}
                      </span>
                      {(kit.dropped_before_strata.length > 0 ||
                        kit.dropped_after_strata.length > 0) ? (
                        <span className="metric-sub">
                          Исключены непересекающиеся страты:{' '}
                          {[...kit.dropped_before_strata, ...kit.dropped_after_strata].join(', ')}
                        </span>
                      ) : null}
                    </>
                  ) : (
                    <span className="metric-sub">
                      Общая область сравнения пуста — разложение недоступно и не перенормируется.
                    </span>
                  )}
                </div>
              ) : null}

              {bounds ? (
                <div className="comparison-metric-card">
                  <span className="metric-kicker">Границы при неразрешённых случаях</span>
                  <div className="metric-value-line">
                    [{formatPp(bounds.diff_lower_pp)}, {formatPp(bounds.diff_upper_pp)}]
                  </div>
                  <span className="metric-sub">
                    Неразрешённых: {bounds.decisive_unresolved_count}
                    {bounds.direction_ambiguous
                      ? ' · интервал пересекает ноль (направление не доказано)'
                      : ''}
                  </span>
                </div>
              ) : null}
            </div>
          )}
          {comparison.limitations.length > 0 ? (
            <ul className="comparison-limitations">
              {comparison.limitations.map((lim, idx) => (
                <li key={idx}>{lim}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}

      {evidenceSet ? (
        <section className="shared-evidence-grid" aria-label="Доказательства и исключения">
          <div className="evidence-column">
            <h4>Подтверждающие обмены ({supportingItems.length})</h4>
            {supportingItems.length === 0 ? (
              <p className="muted-note">Нет отмеченных подтверждающих реплик.</p>
            ) : (
              supportingItems.map((item, idx) => (
                <div className="evidence-anchor-card" key={`${item.message_id ?? 'abs'}-${idx}`}>
                  <div className="evidence-anchor-meta">
                    <strong>{item.sender_name || 'Источник'}</strong>
                    {item.external_id ? <span>#{item.external_id}</span> : null}
                    {item.message_id && item.revision_id ? (
                      <button
                        type="button"
                        className="anchor-open-btn"
                        onClick={() => handleOpenItem(item)}
                      >
                        <ExternalLink aria-hidden="true" size={13} /> Открыть в источнике
                      </button>
                    ) : null}
                  </div>
                  <p className="evidence-anchor-quote">«{item.exact_text}»</p>
                  {item.note ? <p className="evidence-anchor-note">{item.note}</p> : null}
                </div>
              ))
            )}
          </div>
          <div className="evidence-column">
            <h4>Осложняющие примеры и исключения ({complicatingItems.length})</h4>
            {complicatingItems.length === 0 ? (
              <p className="muted-note">Исключения пока не добавлены.</p>
            ) : (
              complicatingItems.map((item, idx) => (
                <div
                  className="evidence-anchor-card exception-card"
                  key={`${item.message_id ?? 'exc'}-${idx}`}
                >
                  <div className="evidence-anchor-meta">
                    <strong>
                      {item.role === 'absent_search'
                        ? 'Подтверждённое отсутствие в поиске'
                        : item.sender_name || 'Исключение'}
                    </strong>
                    {item.external_id ? <span>#{item.external_id}</span> : null}
                    {item.message_id && item.revision_id ? (
                      <button
                        type="button"
                        className="anchor-open-btn"
                        onClick={() => handleOpenItem(item)}
                      >
                        <ExternalLink aria-hidden="true" size={13} /> Открыть в источнике
                      </button>
                    ) : null}
                  </div>
                  {item.exact_text ? <p className="evidence-anchor-quote">«{item.exact_text}»</p> : null}
                  {item.note ? <p className="evidence-anchor-note">{item.note}</p> : null}
                </div>
              ))
            )}
          </div>
        </section>
      ) : null}

      {challenges.length > 0 ? (
        <div className="challenges-strip">
          <strong>Журнал оспариваний ({challenges.length}):</strong>
          <ul>
            {challenges.map((ch) => (
              <li key={ch.id}>
                <code>{ch.outcome}</code> · {ch.rationale} ({ch.reviewer})
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {actionError ? (
        <div className="search-banner error" role="alert">
          {actionError}
        </div>
      ) : null}

      {savedRecord ? (
        <div className="search-banner info" role="status">
          Расследование «{savedRecord.title}» сохранено и закреплено за снимком{' '}
          <code>{savedRecord.pinned_snapshot_id.slice(0, 8)}</code>.{' '}
          {onOpenSavedInvestigation ? (
            <button
              type="button"
              className="secondary-small"
              onClick={() => onOpenSavedInvestigation(savedRecord)}
            >
              Открыть сохранённое расследование
            </button>
          ) : null}
        </div>
      ) : null}

      <footer className="shared-claim-actions">
        {!readOnlyPinned ? (
          <>
            <button
              type="button"
              className="secondary-small"
              disabled={isMutating}
              onClick={() => setActiveForm(activeForm === 'challenge' ? 'none' : 'challenge')}
            >
              <MessageSquareWarning aria-hidden="true" size={14} /> Оспорить / уточнить
            </button>
            <button
              type="button"
              className="secondary-small"
              disabled={isMutating}
              onClick={() => setActiveForm(activeForm === 'supersede' ? 'none' : 'supersede')}
            >
              <GitBranch aria-hidden="true" size={14} /> Новая ревизия
            </button>
            <button
              type="button"
              className="secondary-small"
              disabled={isMutating}
              onClick={() => setActiveForm(activeForm === 'save' ? 'none' : 'save')}
            >
              <BookmarkPlus aria-hidden="true" size={14} /> Сохранить расследование
            </button>
          </>
        ) : null}
        {revisionHistory.length > 1 ? (
          <button
            type="button"
            className="secondary-small"
            onClick={() => setShowHistory((open) => !open)}
          >
            <History aria-hidden="true" size={14} /> История версий ({revisionHistory.length})
          </button>
        ) : null}
      </footer>

      {showHistory ? (
        <div className="revision-history-list" aria-label="История версий вывода">
          {revisionHistory.map((entry) => (
            <div className="revision-history-row" key={entry.id}>
              <span className="revision-chip">v{entry.version}</span>
              <span>{STATUS_LABELS[entry.status] ?? entry.status}</span>
              <span className="revision-history-claim">{entry.claim}</span>
              <span className="muted-note">{entry.reviewer}</span>
            </div>
          ))}
        </div>
      ) : null}

      {activeForm === 'challenge' && !readOnlyPinned ? (
        <form
          className="inline-revision-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (isMutating) return
            challengeMutation.mutate({
              corpusId: revision.corpus_id,
              snapshotId: revision.snapshot_id,
              revisionId: revision.id,
              outcome: challengeOutcome,
              rationale: challengeRationale,
              nextQuestion: challengeNextQuestion,
              attachBasketItems: challengeAttachBasket ? matchingBasketItems : [],
              createSuperseding: challengeSupersede,
              updatedClaim: challengeClaim,
              updatedScope: challengeScope,
              updatedAlternative: challengeAlternative,
              acknowledgedInvalidationIds:
                challengeSupersede && challengeAckDeps ? effectivePendingEventIds : [],
            })
          }}
        >
          <label>
            Итог проверки
            <select
              disabled={isMutating}
              value={challengeOutcome}
              onChange={(e) =>
                setChallengeOutcome(
                  e.target.value as
                    | 'support'
                    | 'narrower_wording'
                    | 'changed_interpretation'
                    | 'insufficient_evidence',
                )
              }
            >
              <option value="narrower_wording">Сузить формулировку</option>
              <option value="changed_interpretation">Изменить интерпретацию</option>
              <option value="insufficient_evidence">Недостаточно данных</option>
              <option value="support">Подтвердить с оговоркой</option>
            </select>
          </label>
          <label>
            Обоснование
            <textarea
              required
              rows={2}
              disabled={isMutating}
              value={challengeRationale}
              onChange={(e) => setChallengeRationale(e.target.value)}
              placeholder="Какие реплики или ограничения меняют вывод?"
            />
          </label>
          <label>
            Следующий вопрос для проверки
            <input
              disabled={isMutating}
              value={challengeNextQuestion}
              onChange={(e) => setChallengeNextQuestion(e.target.value)}
              placeholder="Что ещё нужно проверить в архиве?"
            />
          </label>
          {matchingBasketItems.length > 0 ? (
            <label className="checkbox-inline">
              <input
                type="checkbox"
                disabled={isMutating}
                checked={challengeAttachBasket}
                onChange={(e) => setChallengeAttachBasket(e.target.checked)}
              />
              Прикрепить контрпримеры из корзины снимка {revision.snapshot_id.slice(0, 8)} (
              {matchingBasketItems.length})
            </label>
          ) : null}
          <label className="checkbox-inline">
            <input
              type="checkbox"
              disabled={isMutating}
              checked={challengeSupersede}
              onChange={(e) => setChallengeSupersede(e.target.checked)}
            />
            Сразу создать новую живую ревизию (обновит все связанные представления)
          </label>
          {challengeSupersede ? (
            <>
              <label>
                Новая формулировка вывода
                <textarea
                  required
                  rows={2}
                  disabled={isMutating}
                  value={challengeClaim}
                  onChange={(e) => setChallengeClaim(e.target.value)}
                />
              </label>
              <label>
                Уточнённая область применимости
                <input
                  required
                  disabled={isMutating}
                  value={challengeScope}
                  onChange={(e) => setChallengeScope(e.target.value)}
                />
              </label>
              <label>
                Обновлённое альтернативное объяснение
                <input
                  disabled={isMutating}
                  value={challengeAlternative}
                  onChange={(e) => setChallengeAlternative(e.target.value)}
                />
              </label>
              {liveStatus === 'pending_review' && effectivePendingEventIds.length > 0 ? (
                <label className="checkbox-inline">
                  <input
                    type="checkbox"
                    disabled={isMutating}
                    checked={challengeAckDeps}
                    onChange={(e) => setChallengeAckDeps(e.target.checked)}
                  />
                  Подтвердить актуальные зависимости (снять статус «Требует пересмотра»)
                </label>
              ) : null}
            </>
          ) : null}
          <div className="inline-form-actions">
            <button type="submit" className="primary-small" disabled={isMutating}>
              {challengeMutation.isPending ? 'Сохраняем…' : 'Записать оспаривание'}
            </button>
            <button
              type="button"
              className="secondary-small"
              disabled={isMutating}
              onClick={() => setActiveForm('none')}
            >
              Отмена
            </button>
          </div>
        </form>
      ) : null}

      {activeForm === 'supersede' && !readOnlyPinned ? (
        <form
          className="inline-revision-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (isMutating) return
            supersedeMutation.mutate({
              corpusId: revision.corpus_id,
              revisionId: revision.id,
              interpretationKey: revision.interpretation_key,
              predecessorRevisionId: revision.id,
              claim: supersedeClaim,
              scopeStatement: supersedeScope,
              alternativeExplanation: supersedeAlternative,
              nextQuestion: supersedeNextQuestion,
              status: supersedeStatus,
              acknowledgedInvalidationIds: supersedeAckDeps ? effectivePendingEventIds : [],
            })
          }}
        >
          <label>
            Обновлённый вывод (новая ревизия v{revision.version + 1})
            <textarea
              required
              rows={2}
              disabled={isMutating}
              value={supersedeClaim}
              onChange={(e) => setSupersedeClaim(e.target.value)}
            />
          </label>
          <label>
            Область применимости
            <input
              required
              disabled={isMutating}
              value={supersedeScope}
              onChange={(e) => setSupersedeScope(e.target.value)}
            />
          </label>
          <label>
            Альтернативное объяснение
            <input
              disabled={isMutating}
              value={supersedeAlternative}
              onChange={(e) => setSupersedeAlternative(e.target.value)}
            />
          </label>
          <label>
            Следующий вопрос
            <input
              disabled={isMutating}
              value={supersedeNextQuestion}
              onChange={(e) => setSupersedeNextQuestion(e.target.value)}
            />
          </label>
          <label>
            Статус
            <select
              disabled={isMutating}
              value={supersedeStatus}
              onChange={(e) =>
                setSupersedeStatus(
                  e.target.value as 'accepted' | 'narrowed' | 'insufficient_evidence' | 'rejected',
                )
              }
            >
              <option value="narrowed">Сужено</option>
              <option value="accepted">Принято</option>
              <option value="insufficient_evidence">Недостаточно данных</option>
              <option value="rejected">Отклонено</option>
            </select>
          </label>
          {liveStatus === 'pending_review' && effectivePendingEventIds.length > 0 ? (
            <label className="checkbox-inline">
              <input
                type="checkbox"
                disabled={isMutating}
                checked={supersedeAckDeps}
                onChange={(e) => setSupersedeAckDeps(e.target.checked)}
              />
              Подтвердить актуальные зависимости (снять статус «Требует пересмотра»)
            </label>
          ) : null}
          <div className="inline-form-actions">
            <button type="submit" className="primary-small" disabled={isMutating}>
              {supersedeMutation.isPending ? 'Обновляем…' : 'Принять новую ревизию'}
            </button>
            <button
              type="button"
              className="secondary-small"
              disabled={isMutating}
              onClick={() => setActiveForm('none')}
            >
              Отмена
            </button>
          </div>
        </form>
      ) : null}

      {activeForm === 'save' && !readOnlyPinned ? (
        <form
          className="inline-revision-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (isMutating) return
            saveMutation.mutate({
              corpusId: revision.corpus_id,
              snapshotId: revision.snapshot_id,
              revisionId: revision.id,
              lens: revision.lens,
              subjectId: revision.subject_id,
              title: saveTitle,
              question: saveQuestion,
              notes: saveNotes,
            })
          }}
        >
          <label>
            Название расследования
            <input
              required
              disabled={isMutating}
              value={saveTitle}
              onChange={(e) => setSaveTitle(e.target.value)}
            />
          </label>
          <label>
            Исследовательский вопрос
            <input
              required
              disabled={isMutating}
              value={saveQuestion}
              onChange={(e) => setSaveQuestion(e.target.value)}
            />
          </label>
          <label>
            Заметки
            <textarea
              rows={2}
              disabled={isMutating}
              value={saveNotes}
              onChange={(e) => setSaveNotes(e.target.value)}
              placeholder="Фиксирует текущую версию вывода и снимок для повторного чтения."
            />
          </label>
          <div className="inline-form-actions">
            <button type="submit" className="primary-small" disabled={isMutating}>
              {saveMutation.isPending ? 'Сохраняем…' : 'Закрепить расследование'}
            </button>
            <button
              type="button"
              className="secondary-small"
              disabled={isMutating}
              onClick={() => setActiveForm('none')}
            >
              Отмена
            </button>
          </div>
        </form>
      ) : null}
    </article>
  )
}
