import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, GitBranch } from 'lucide-react'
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
import { CollapsibleFold } from './ui/EpistemicMarks'
import { countRu, pctFixedRu, ppRu } from './ui/formatRu'
import { LENS_LABELS } from './ui/lenses'
import { QuoteItem } from './ui/ReadingKit'

const STATUS_LABELS: Record<string, string> = {
  accepted: 'Принято',
  pending_review: 'Требует пересмотра',
  narrowed: 'Сужено',
  superseded: 'Заменено',
  rejected: 'Отклонено',
  insufficient_evidence: 'Недостаточно данных',
}

const STATUS_TONES: Record<string, string> = {
  accepted: 'ok',
  narrowed: 'warn',
  insufficient_evidence: 'warn',
  rejected: 'err',
}

const OUTCOME_LABELS: Record<string, string> = {
  support: 'Подтверждено с оговоркой',
  narrower_wording: 'Формулировка сужена',
  changed_interpretation: 'Интерпретация изменена',
  insufficient_evidence: 'Недостаточно данных',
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
  const [saveTitle, setSaveTitle] = useState(revision.claim.slice(0, 80))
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
    setSaveTitle(revision.claim.slice(0, 80))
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

  const pending = !readOnlyPinned && liveStatus === 'pending_review'
  const toggleForm = (form: 'challenge' | 'supersede' | 'save') =>
    setActiveForm(activeForm === form ? 'none' : form)
  const result = comparison?.computed_result

  const renderItems = (items: EvidenceSetItem[]) => (
    <ul className="vw-quotes open">
      {items.map((item, idx) => {
        const absent = item.role === 'absent_search'
        return item.exact_text ? (
          <QuoteItem
            key={`${item.message_id ?? 'none'}-${idx}`}
            name={item.sender_name || 'Источник'}
            meta={item.external_id ? `№ ${item.external_id}` : undefined}
            text={item.exact_text}
            note={item.note}
            onOpen={item.message_id && item.revision_id ? () => handleOpenItem(item) : undefined}
          />
        ) : (
          <li className="vw-quote" key={`${item.message_id ?? 'none'}-${idx}`}>
            <div className="vw-by">
              <b>{absent ? 'Искали и не нашли' : item.sender_name || 'Реплика без текста'}</b>
            </div>
            {item.note ? <p className="vw-quote-note">{item.note}</p> : null}
          </li>
        )
      })}
    </ul>
  )

  return (
    <article
      className={`shared-claim-card${pending ? ' review' : ''}${readOnlyPinned ? ' pinned' : ''}`}
      aria-label={`Вывод ${revision.interpretation_key}`}
    >
      <header>
        <div className="vw-chips">
          <span className="vw-chip acc">{LENS_LABELS[revision.lens] ?? revision.lens}</span>
          <span className={`vw-chip ${STATUS_TONES[revision.status] ?? ''}`}>
            {STATUS_LABELS[revision.status] ?? revision.status}
          </span>
          {readOnlyPinned ? <span className="vw-chip past">Закреплено, не меняется</span> : null}
          <span className="ov-note">
            версия {revision.version}, снимок {revision.snapshot_id.slice(0, 8)}
          </span>
        </div>
        {pending ? (
          <div className="cl-alert warn" role="alert">
            <AlertTriangle aria-hidden="true" size={17} />
            <p>
              <b>Требует пересмотра: изменилась зависимость.</b>{' '}
              {invalidationReason || 'Исходные данные или имена участников обновились.'}
            </p>
          </div>
        ) : null}
        {readOnlyPinned &&
        pinnedLiveState &&
        (pinnedLiveState.superseded_in_live || pinnedLiveState.pending_review_in_live) ? (
          <div className="cl-alert" role="status">
            <GitBranch aria-hidden="true" size={17} />
            <p>
              <b>Живой вывод изменился после сохранения.</b>{' '}
              {pinnedLiveState.superseded_in_live
                ? `Сейчас действует версия ${pinnedLiveState.latest_version}, здесь закреплена версия ${revision.version}. `
                : null}
              {pinnedLiveState.pending_review_in_live
                ? `Живой вывод требует пересмотра: ${pinnedLiveState.live_invalidation_reasons.join('; ') || 'изменилась зависимость'}.`
                : null}
            </p>
          </div>
        ) : null}
        <p className="cl-text">{revision.claim}</p>
        {sharedPlacements.length > 0 && onNavigatePlacement ? (
          <div className="vw-links" role="group" aria-label="Связанные представления вывода">
            {sharedPlacements.map((pl) => {
              let label = 'Обзор группы'
              if (pl.view_type === 'participant') {
                label = `Участник: ${(pl.subject_id && participantNames[pl.subject_id]) || pl.subject_id || '—'}`
              } else if (pl.view_type === 'pair') {
                const [aId, bId] = (pl.subject_id ?? '').split(':')
                label = `Пара: ${
                  aId && bId
                    ? `${participantNames[aId] || aId} и ${participantNames[bId] || bId}`
                    : pl.subject_id || '—'
                }`
              } else if (pl.view_type === 'idea') {
                label = `Ветка: ${pl.subject_id || '—'}`
              }
              return (
                <button
                  key={pl.placement_id}
                  type="button"
                  className="ov-link"
                  onClick={() => onNavigatePlacement(pl.view_type, pl.subject_id, pl.lens)}
                >
                  {label}
                </button>
              )
            })}
          </div>
        ) : null}
      </header>

      <div className="cl-body">
        <section aria-label="Доказательства">
          <h4>
            {supportingItems.length > 0
              ? `Опирается на ${countRu(supportingItems.length, 'реплику', 'реплики', 'реплик')}`
              : 'Реплики в опору не добавлены'}
          </h4>
          {renderItems(supportingItems)}
        </section>
        <div className="cl-frame">
          <section aria-label="Исключения">
            <h4>Осложняет вывод: {complicatingItems.length}</h4>
            {complicatingItems.length > 0 ? (
              renderItems(complicatingItems)
            ) : (
              <p className="ov-note">
                Пока ничего не добавлено. Это не значит, что контрпримеров нет: их никто не искал
                или не записал.
              </p>
            )}
          </section>
          <dl>
            <div>
              <dt>Где это верно</dt>
              <dd>{revision.scope_statement}</dd>
            </div>
            {revision.alternative_explanation ? (
              <div>
                <dt>Сильнейшее другое объяснение</dt>
                <dd>{revision.alternative_explanation}</dd>
              </div>
            ) : null}
            {revision.next_question ? (
              <div>
                <dt>Что проверить дальше</dt>
                <dd>{revision.next_question}</dd>
              </div>
            ) : null}
          </dl>
        </div>
      </div>

      {comparison && result ? (
        <section className="cl-compare" aria-label="Количественное сравнение и разложение">
          <h4>{comparison.question}</h4>
          {result.status === 'unavailable' ? (
            <p className="ov-note">Сравнение недоступно ({result.reason}).</p>
          ) : (
            <dl className="ov-dl">
              <dt>Было и стало</dt>
              <dd>
                {pctFixedRu(result.pooled_before_pp)} → {pctFixedRu(result.pooled_after_pp)},
                разница <b>{ppRu(result.total_change_pp)}</b>
              </dd>
              {kit?.status === 'available' ? (
                <>
                  <dt>Из-за поведения</dt>
                  <dd>
                    <b>{ppRu(kit.within_context_change_pp)}</b> внутри одинаковых контекстов
                  </dd>
                  <dt>Из-за состава</dt>
                  <dd>
                    <b>{ppRu(kit.composition_change_pp)}</b>
                    {kit.direction_reversal
                      ? '. Состав меняет знак общего сдвига (парадокс Симпсона).'
                      : ''}
                  </dd>
                  {kit.dropped_before_strata.length + kit.dropped_after_strata.length > 0 ? (
                    <>
                      <dt>Не сравнивали</dt>
                      <dd>
                        {[...kit.dropped_before_strata, ...kit.dropped_after_strata].join(', ')}:
                        есть только в одном из периодов
                      </dd>
                    </>
                  ) : null}
                </>
              ) : kit ? (
                <>
                  <dt>Разложение</dt>
                  <dd>Общих контекстов нет, поэтому причины сдвига не разделить.</dd>
                </>
              ) : null}
              {bounds ? (
                <>
                  <dt>С учётом неизвестных</dt>
                  <dd>
                    от {ppRu(bounds.diff_lower_pp)} до {ppRu(bounds.diff_upper_pp)}, неизвестных
                    случаев {bounds.decisive_unresolved_count}
                    {bounds.direction_ambiguous ? '. Направление не доказано.' : ''}
                  </dd>
                </>
              ) : null}
            </dl>
          )}
          {comparison.limitations.map((lim) => (
            <p className="ov-note" key={lim}>
              {lim}
            </p>
          ))}
        </section>
      ) : null}

      {challenges.length > 0 ? (
        <div className="ov-rows cl-log">
          <CollapsibleFold title={`Журнал оспариваний (${challenges.length})`}>
            <ul className="vw-rows">
              {challenges.map((ch) => (
                <li key={ch.id}>
                  <b>{OUTCOME_LABELS[ch.outcome] ?? ch.outcome}</b>
                  <p className="ov-note">
                    {ch.rationale} ({ch.reviewer})
                  </p>
                </li>
              ))}
            </ul>
          </CollapsibleFold>
        </div>
      ) : null}

      <footer>
        {actionError ? (
          <div className="search-banner error" role="alert">
            {actionError}
          </div>
        ) : null}
        {savedRecord ? (
          <p className="ov-note" role="status">
            Исследование «{savedRecord.title}» сохранено и закреплено за снимком{' '}
            {savedRecord.pinned_snapshot_id.slice(0, 8)}.{' '}
            {onOpenSavedInvestigation ? (
              <button
                type="button"
                className="ov-link"
                onClick={() => onOpenSavedInvestigation(savedRecord)}
              >
                Открыть сохранённое исследование
              </button>
            ) : null}
          </p>
        ) : null}
        <div className="vw-acts">
          {!readOnlyPinned
            ? (
                [
                  ['challenge', 'Оспорить'],
                  ['supersede', 'Новая версия'],
                  ['save', 'Сохранить исследование'],
                ] as const
              ).map(([form, label]) => (
                <button
                  key={form}
                  type="button"
                  className="vw-btn"
                  aria-expanded={activeForm === form}
                  disabled={isMutating}
                  onClick={() => toggleForm(form)}
                >
                  {label}
                </button>
              ))
            : null}
          {revisionHistory.length > 1 ? (
            <button
              type="button"
              className="ov-link"
              aria-expanded={showHistory}
              onClick={() => setShowHistory((open) => !open)}
            >
              История ({revisionHistory.length})
            </button>
          ) : null}
        </div>
        {showHistory ? (
          <ul className="vw-rows" aria-label="История версий вывода">
            {revisionHistory.map((entry) => (
              <li key={entry.id}>
                <p className="ov-note">
                  Версия {entry.version}, {(STATUS_LABELS[entry.status] ?? entry.status).toLowerCase()}, {entry.reviewer}
                </p>
                <span>{entry.claim}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </footer>

      {activeForm === 'challenge' && !readOnlyPinned ? (
        <form
          className="vw-form cl-form"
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
          <h4>Оспорить вывод</h4>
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
              className="vw-in"
              required
              rows={2}
              disabled={isMutating}
              value={challengeRationale}
              onChange={(e) => setChallengeRationale(e.target.value)}
              placeholder="Какие реплики или ограничения меняют вывод?"
            />
          </label>
          <label>
            Что проверить дальше
            <input
              className="vw-in"
              disabled={isMutating}
              value={challengeNextQuestion}
              onChange={(e) => setChallengeNextQuestion(e.target.value)}
              placeholder="Что ещё нужно проверить в архиве?"
            />
          </label>
          {matchingBasketItems.length > 0 ? (
            <label className="cl-check">
              <input
                type="checkbox"
                disabled={isMutating}
                checked={challengeAttachBasket}
                onChange={(e) => setChallengeAttachBasket(e.target.checked)}
              />
              Прикрепить контрпримеры из корзины (
              {matchingBasketItems.length})
            </label>
          ) : null}
          <label className="cl-check">
            <input
              type="checkbox"
              disabled={isMutating}
              checked={challengeSupersede}
              onChange={(e) => setChallengeSupersede(e.target.checked)}
            />
            Сразу создать новую версию: она появится везде, где показан этот вывод
          </label>
          {challengeSupersede ? (
            <>
              <label>
                Новая формулировка вывода
                <textarea
                  className="vw-in"
                  required
                  rows={2}
                  disabled={isMutating}
                  value={challengeClaim}
                  onChange={(e) => setChallengeClaim(e.target.value)}
                />
              </label>
              <label>
                Где это верно
                <input
                  className="vw-in"
                  required
                  disabled={isMutating}
                  value={challengeScope}
                  onChange={(e) => setChallengeScope(e.target.value)}
                />
              </label>
              <label>
                Другое объяснение
                <input
                  className="vw-in"
                  disabled={isMutating}
                  value={challengeAlternative}
                  onChange={(e) => setChallengeAlternative(e.target.value)}
                />
              </label>
              {liveStatus === 'pending_review' && effectivePendingEventIds.length > 0 ? (
                <label className="cl-check">
                  <input
                    type="checkbox"
                    disabled={isMutating}
                    checked={challengeAckDeps}
                    onChange={(e) => setChallengeAckDeps(e.target.checked)}
                  />
                  Зависимости проверены: снять отметку «Требует пересмотра»
                </label>
              ) : null}
            </>
          ) : null}
          <div className="vw-acts">
            <button type="submit" className="vw-btn primary" disabled={isMutating}>
              {challengeMutation.isPending ? 'Сохраняем…' : 'Записать оспаривание'}
            </button>
            <button
              type="button"
              className="vw-btn"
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
          className="vw-form cl-form"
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
          <h4>Новая версия {revision.version + 1}</h4>
          <label>
            Обновлённый вывод
            <textarea
              className="vw-in"
              required
              rows={2}
              disabled={isMutating}
              value={supersedeClaim}
              onChange={(e) => setSupersedeClaim(e.target.value)}
            />
          </label>
          <label>
            Где это верно
            <input
              className="vw-in"
              required
              disabled={isMutating}
              value={supersedeScope}
              onChange={(e) => setSupersedeScope(e.target.value)}
            />
          </label>
          <label>
            Другое объяснение
            <input
              className="vw-in"
              disabled={isMutating}
              value={supersedeAlternative}
              onChange={(e) => setSupersedeAlternative(e.target.value)}
            />
          </label>
          <label>
            Что проверить дальше
            <input
              className="vw-in"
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
            <label className="cl-check">
              <input
                type="checkbox"
                disabled={isMutating}
                checked={supersedeAckDeps}
                onChange={(e) => setSupersedeAckDeps(e.target.checked)}
              />
              Зависимости проверены: снять отметку «Требует пересмотра»
            </label>
          ) : null}
          <div className="vw-acts">
            <button type="submit" className="vw-btn primary" disabled={isMutating}>
              {supersedeMutation.isPending ? 'Обновляем…' : 'Принять новую версию'}
            </button>
            <button
              type="button"
              className="vw-btn"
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
          className="vw-form cl-form"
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
          <h4>Закрепить как исследование</h4>
          <label>
            Название исследования
            <input
              className="vw-in"
              required
              disabled={isMutating}
              value={saveTitle}
              onChange={(e) => setSaveTitle(e.target.value)}
            />
          </label>
          <label>
            Исследовательский вопрос
            <input
              className="vw-in"
              required
              disabled={isMutating}
              value={saveQuestion}
              onChange={(e) => setSaveQuestion(e.target.value)}
            />
          </label>
          <label>
            Заметки
            <textarea
              className="vw-in"
              rows={2}
              disabled={isMutating}
              value={saveNotes}
              onChange={(e) => setSaveNotes(e.target.value)}
              placeholder="Фиксирует текущую версию вывода и снимок для повторного чтения."
            />
          </label>
          <div className="vw-acts">
            <button type="submit" className="vw-btn primary" disabled={isMutating}>
              {saveMutation.isPending ? 'Сохраняем…' : 'Закрепить исследование'}
            </button>
            <button
              type="button"
              className="vw-btn"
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
