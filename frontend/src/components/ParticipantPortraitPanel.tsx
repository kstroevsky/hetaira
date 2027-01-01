import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Fingerprint } from 'lucide-react'
import { type ReactNode, useEffect, useRef, useState } from 'react'

import {
  correctParticipantIdentity,
  fetchParticipantPortrait,
  fetchParticipantSliceCompare,
} from '../api/client'
import {
  IMMUTABLE_SNAPSHOT_QUERY,
  invalidateAfterIdentityMutation,
  keepSameScopePlaceholder,
} from '../api/queryOptions'
import type {
  EvidenceBasketItem,
  InterpretationLens,
  ParticipantIdentityCorrectionResult,
  ParticipantSliceDimension,
  PortraitTurnCard,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { LazyChallengePacketPanel, LazyParticipantProfileSections } from '../lazyViews'
import { ParticipantAccountLinksCard } from './ParticipantAccountLinksCard'
import { ParticipantSliceComparison, TurnQuotes } from './ParticipantSliceComparison'
import { CollapsibleFold } from './ui/EpistemicMarks'
import { LazyViewBoundary } from './ui/LazyViewBoundary'
import { countRu, intRu, shareRu } from './ui/formatRu'
import {
  MeanTickComparison,
  PartnerReplyWings,
} from './ui/ParticipantScoreSvg'
import { Skel, SkeletonBox, SkeletonDetail } from './ui/Skeleton'
import { ParticipantScorePaged } from './ParticipantScorePaged'

type ParticipantPortraitPanelProps = {
  corpusId: string
  participantId: string
  /** Known before the portrait loads; the heading never waits for it. */
  participantName?: string
  snapshotId?: string
  lens: InterpretationLens | ''
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  onMarkAsMe?: () => void
  /** Goes below the portrait and waits for it, so that it is not pushed down later. */
  children?: ReactNode
}

const DIMENSION_LABELS: Record<ParticipantSliceDimension, string> = {
  purpose: 'Вопросы и утверждения',
  period: 'Раньше и позже',
  partner: 'По собеседнику',
  topic: 'По теме',
}

const DIMENSIONS: ParticipantSliceDimension[] = ['purpose', 'period', 'partner', 'topic']

function outOf(low: number, high: number, total: number): string {
  if (total > 0 && low === total) return 'все'
  return `${low === high ? intRu(low) : `${intRu(low)}–${intRu(high)}`} из ${intRu(total)}`
}

export function ParticipantPortraitPanel({
  corpusId,
  participantId,
  participantName,
  snapshotId,
  lens,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onPinEvidence,
  onMarkAsMe,
  children,
}: ParticipantPortraitPanelProps) {
  const queryClient = useQueryClient()
  const scopeKey = `${corpusId}:${participantId}`
  const mountedRef = useRef(true)
  const activeScopeRef = useRef(scopeKey)
  activeScopeRef.current = scopeKey

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const [profileOpenScope, setProfileOpenScope] = useState<string | null>(null)
  const [challengeTarget, setChallengeTarget] = useState<{
    scopeKey: string
    claimId: string
  } | null>(null)
  const [identityOpen, setIdentityOpen] = useState(false)
  const [newDisplayName, setNewDisplayName] = useState('')
  const [correctionReason, setCorrectionReason] = useState('')
  const [correctionError, setCorrectionError] = useState<string | null>(null)
  const [correctionNotice, setCorrectionNotice] =
    useState<ParticipantIdentityCorrectionResult | null>(null)
  const correctionIdemRef = useRef<{ sig: string; key: string }>({ sig: '', key: '' })

  useEffect(() => {
    setIdentityOpen(false)
    setNewDisplayName('')
    setCorrectionReason('')
    setCorrectionError(null)
    setCorrectionNotice(null)
    correctionIdemRef.current = { sig: '', key: '' }
    setProfileOpenScope(null)
    setChallengeTarget(null)
  }, [scopeKey])

  const identityCorrectionMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      participantId: string
      displayName: string
      reason: string
      scope: string
    }) => {
      const sig = JSON.stringify(vars)
      const key =
        correctionIdemRef.current.sig === sig && correctionIdemRef.current.key
          ? correctionIdemRef.current.key
          : `idcorr-${vars.participantId.slice(0, 32)}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`.slice(
              0,
              120,
            )
      correctionIdemRef.current = { sig, key }
      return correctParticipantIdentity(vars.corpusId, vars.participantId, {
        display_name: vars.displayName,
        reason: vars.reason,
        actor: 'operator',
        idempotency_key: key,
      })
    },
    onSuccess: async (result, vars) => {
      await invalidateAfterIdentityMutation(queryClient, vars.corpusId, vars.participantId)
      if (!mountedRef.current || activeScopeRef.current !== vars.scope) {
        return
      }
      correctionIdemRef.current = { sig: '', key: '' }
      setCorrectionError(null)
      setCorrectionNotice(result)
      setIdentityOpen(false)
      setCorrectionReason('')
    },
    onError: (err, vars) => {
      if (!mountedRef.current || activeScopeRef.current !== vars.scope) {
        return
      }
      setCorrectionError(err instanceof Error ? err.message : String(err))
    },
  })

  const [compareState, setCompareState] = useState<{
    scopeKey: string
    dimension: ParticipantSliceDimension
    sliceA: string
    sliceB: string
  }>({
    scopeKey,
    dimension: 'purpose',
    sliceA: '',
    sliceB: '',
  })

  const dimension: ParticipantSliceDimension =
    compareState.scopeKey === scopeKey ? compareState.dimension : 'purpose'
  const selectedSliceA = compareState.scopeKey === scopeKey ? compareState.sliceA : ''
  const selectedSliceB = compareState.scopeKey === scopeKey ? compareState.sliceB : ''

  const [clusterModeScope, setClusterModeScope] = useState<string | null>(null)
  const includeLinkedAccounts = clusterModeScope === scopeKey

  const portraitQuery = useQuery({
    queryKey: [
      'participant-portrait',
      corpusId,
      participantId,
      snapshotId ?? 'latest',
      includeLinkedAccounts ? 'cluster' : 'single',
    ],
    queryFn: ({ signal }) =>
      fetchParticipantPortrait(
        corpusId,
        participantId,
        {
          ...(snapshotId ? { snapshotId } : {}),
          ...(includeLinkedAccounts ? { includeLinkedAccounts: true } : {}),
        },
        signal,
      ),
    enabled: Boolean(corpusId && participantId),
    placeholderData: (prev, prevQuery) =>
      keepSameScopePlaceholder(prev, prevQuery, {
        corpusId,
        enabled: Boolean(corpusId && participantId),
        scopeKeyIndex: 3,
        scopeKey: snapshotId ?? 'latest',
        predicate: (p) => p.participant.id === participantId,
      }),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const data = portraitQuery.data
  const portraitScopeKey = `${corpusId}:${participantId}:${snapshotId ?? data?.snapshot_id ?? 'latest'}`
  const profileOpen = profileOpenScope === portraitScopeKey
  const challengeClaimId =
    challengeTarget && challengeTarget.scopeKey === portraitScopeKey ? challengeTarget.claimId : null

  const partners = data?.coverage.available_partners ?? []
  const threads = data?.coverage.available_threads ?? []

  // Resolve valid default slice_a for partner/topic/period dimensions
  const effectiveSliceA =
    dimension === 'partner'
      ? partners.some((p) => p.participant_id === selectedSliceA)
        ? selectedSliceA
        : (partners[0]?.participant_id ?? '')
      : dimension === 'topic'
        ? threads.some((t) => t.thread_key === selectedSliceA)
          ? selectedSliceA
          : (threads[0]?.thread_key ?? '')
        : dimension === 'period' && selectedSliceA
          ? `${selectedSliceA}T00:00:00Z`
          : ''

  const effectiveSliceB =
    dimension === 'partner'
      ? partners.some(
          (p) => p.participant_id === selectedSliceB && p.participant_id !== effectiveSliceA,
        )
        ? selectedSliceB
        : ''
      : dimension === 'topic'
        ? threads.some((t) => t.thread_key === selectedSliceB && t.thread_key !== effectiveSliceA)
          ? selectedSliceB
          : ''
        : ''

  // Run `purpose` and `period` slice comparisons immediately in parallel with `portraitQuery`
  // instead of waiting for `portraitQuery.data` (breaking the 2-step participant waterfall).
  const canRunCompare = Boolean(
    corpusId &&
      participantId &&
      (dimension === 'purpose' ||
        dimension === 'period' ||
        (data &&
          ((dimension === 'partner' && effectiveSliceA) ||
            (dimension === 'topic' && effectiveSliceA)))),
  )

  const compareQuery = useQuery({
    queryKey: [
      'participant-slice-compare',
      corpusId,
      participantId,
      snapshotId ?? 'latest',
      dimension,
      effectiveSliceA,
      effectiveSliceB,
      includeLinkedAccounts ? 'cluster' : 'single',
    ],
    queryFn: ({ signal }) =>
      fetchParticipantSliceCompare(
        corpusId,
        participantId,
        {
          dimension,
          ...(snapshotId ? { snapshotId } : {}),
          ...(effectiveSliceA ? { sliceA: effectiveSliceA } : {}),
          ...(effectiveSliceB ? { sliceB: effectiveSliceB } : {}),
          ...(includeLinkedAccounts ? { includeLinkedAccounts: true } : {}),
        },
        signal,
      ),
    enabled: canRunCompare,
    placeholderData: (prev, prevQuery) =>
      keepSameScopePlaceholder(prev, prevQuery, {
        corpusId,
        enabled: canRunCompare,
        scopeKeyIndex: 3,
        scopeKey: snapshotId ?? 'latest',
        predicate: (p) => p.participant.id === participantId,
      }),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  if (!data) {
    return (
      <section className="portrait-panel" aria-label="Двусторонний портрет участника">
        {participantName ? (
          <header className="vw-head">
            <div>
              <h1>{participantName}</h1>
            </div>
            {onMarkAsMe ? (
              <div className="vw-head-side">
                <button type="button" className="vw-btn" onClick={onMarkAsMe}>
                  Это я
                </button>
              </div>
            ) : null}
          </header>
        ) : null}
        {portraitQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить портрет участника:{' '}
            {portraitQuery.error instanceof Error
              ? portraitQuery.error.message
              : String(portraitQuery.error)}
          </div>
        ) : portraitQuery.isLoading ? (
          <SkeletonDetail label="Загружаем портрет…" title={!participantName} />
        ) : null}
        {portraitQuery.isLoading ? null : children}
      </section>
    )
  }

  const out = data.outgoing_contributions
  const inc = data.incoming_reception
  const align = inc.expressed_alignment_received
  const name = data.participant.display_name
  const unresolved = data.coverage.snapshot_unresolved_sender_messages

  const openTurn = (turn: PortraitTurnCard) => {
    onOpenSourceAnchor({
      corpusId: turn.source_anchor.corpus_id,
      snapshotId: turn.source_anchor.snapshot_id,
      messageId: turn.source_anchor.message_id,
      revisionId: turn.source_anchor.revision_id,
    })
  }
  const pickSlices = (sliceA: string, sliceB = '') =>
    setCompareState({ scopeKey, dimension, sliceA, sliceB })

  // Rows whose rate was not measured are left out: an unknown rate is not zero.
  const rate = inc.incoming_reply_rate_confirmed
  const rateHigh =
    inc.unresolved_outcome_messages > 0 ? (inc.incoming_reply_rate_upper_bound ?? rate) : rate
  const eligible = inc.eligible_messages_for_reply_rate
  const others = inc.group_baseline_reply_rate_confirmed
  const baseline = out.group_baseline.available ? out.group_baseline : null
  const toPct = (value: number | null | undefined) =>
    value === null || value === undefined ? null : value * 100
  const rows = [
    ...(rate !== null && rateHigh !== null && eligible > 0
      ? [
          {
            label: 'Реплики с ответом',
            valueLowPct: rate * 100,
            valueHighPct: rateHigh * 100,
            baselinePct: toPct(others),
            countText: outOf(
              Math.round(rate * eligible),
              Math.round(rateHigh * eligible),
              eligible,
            ),
          },
        ]
      : []),
    ...(out.question_rate !== null
      ? [
          {
            label: 'Вопросы',
            sublabel: 'и просьбы о совете',
            valueLowPct: out.question_rate * 100,
            valueHighPct: out.question_rate * 100,
            baselinePct: toPct(baseline?.question_rate),
            countText: outOf(out.questions_asked, out.questions_asked, out.own_messages),
          },
        ]
      : []),
    ...(out.substantive_rate !== null
      ? [
          {
            label: 'Развёрнутые реплики',
            sublabel: 'от 60 символов',
            valueLowPct: out.substantive_rate * 100,
            valueHighPct: out.substantive_rate * 100,
            baselinePct: toPct(baseline?.substantive_rate),
            countText: outOf(
              out.substantive_messages_count,
              out.substantive_messages_count,
              out.own_messages,
            ),
          },
        ]
      : []),
  ]
  // The direction is named only when the replies of unknown authors cannot reverse it.
  const rateTitle =
    rate === null || rateHigh === null || others === null
      ? 'Реплики участника в числах'
      : rate > others + 0.02
        ? 'Получает ответ чаще обычного'
        : rateHigh < others - 0.02
          ? 'Получает ответ реже обычного'
          : 'Получает ответ как обычно в этом чате'

  const renaming = identityCorrectionMutation.isPending
  const affected = correctionNotice?.affected_placement_count ?? 0

  return (
    <section className="portrait-panel" aria-label="Двусторонний портрет участника">
      <header className="vw-head">
        <div>
          <h1>{name}</h1>
          <p className="vw-lead">
            {countRu(out.messages_sent, 'реплика', 'реплики', 'реплик')}
            {out.share_of_resolved_messages !== null
              ? `, ${shareRu(out.share_of_resolved_messages)} от всех реплик с установленным автором`
              : ''}
            .{' '}
            {partners.length > 0
              ? countRu(partners.length, 'собеседник', 'собеседника', 'собеседников')
              : 'Собеседников нет'}
            ,{' '}
            {threads.length > 0
              ? `участие в ${countRu(threads.length, 'ветке', 'ветках', 'ветках')} споров`
              : 'в ветках споров не участвует'}
            .
          </p>
          <p className="ov-note">
            Портрет описывает поведение в этом снимке.
            {unresolved > 0
              ? ` ${countRu(unresolved, 'реплика без автора не приписана', 'реплики без автора не приписаны', 'реплик без автора не приписаны')} никому.`
              : ''}
          </p>
        </div>
        <div className="vw-head-side">
          {onMarkAsMe ? (
            <button type="button" className="vw-btn" onClick={onMarkAsMe}>
              Это я
            </button>
          ) : null}
          <button
            type="button"
            className="vw-btn"
            aria-expanded={identityOpen}
            disabled={renaming}
            onClick={() => {
              setCorrectionError(null)
              if (!identityOpen) setNewDisplayName(name)
              setIdentityOpen((prev) => !prev)
            }}
          >
            <Fingerprint aria-hidden="true" size={16} /> Уточнить имя
          </button>
          {(data.linked_accounts_count ?? 0) > 0 ? (
            <div className="vw-seg" role="group" aria-label="Режим отображения связанных аккаунтов">
              <button
                type="button"
                aria-pressed={!includeLinkedAccounts}
                onClick={() => setClusterModeScope(null)}
              >
                Только этот аккаунт
              </button>
              <button
                type="button"
                aria-pressed={includeLinkedAccounts}
                onClick={() => setClusterModeScope(scopeKey)}
              >
                Вся связка, только чтение
              </button>
            </div>
          ) : null}
        </div>
      </header>

      {data.scope_mode === 'linked_cluster' && data.included_accounts ? (
        <p className="ov-note" role="status">
          Показаны вместе: {data.included_accounts.map((acc) => acc.display_name).join(', ')}.
          Сообщения аккаунтов не слиты.
        </p>
      ) : null}

      {correctionNotice ? (
        <div className="vw-box" role="status">
          <h3>
            <CheckCircle2 aria-hidden="true" size={17} /> Имя обновлено → «
            {correctionNotice.participant.display_name}»
          </h3>
          <p>
            {affected > 0
              ? `Требуют пересмотра: ${countRu(affected, 'живой вывод', 'живых вывода', 'живых выводов')}. `
              : 'Живых выводов, которые зависят от этого имени, нет. '}
            Закреплённые исследования и исторические цитаты не изменились.
          </p>
        </div>
      ) : null}

      {identityOpen ? (
        <section className="vw-box strong vw-wide" aria-label="Уточнить имя">
          <form
            className="vw-form"
            aria-label="Коррекция имени участника"
            onSubmit={(event) => {
              event.preventDefault()
              const trimmedName = newDisplayName.trim()
              const trimmedReason = correctionReason.trim()
              if (!trimmedName || !trimmedReason) return
              setCorrectionError(null)
              identityCorrectionMutation.mutate({
                corpusId,
                participantId,
                displayName: trimmedName,
                reason: trimmedReason,
                scope: scopeKey,
              })
            }}
          >
            <h3>Уточнить имя</h3>
            <p>Имя изменится у участника. Исходные сообщения останутся прежними.</p>
            <label>
              Новое отображаемое имя
              <input
                className="vw-in"
                type="text"
                required
                maxLength={240}
                disabled={renaming}
                value={newDisplayName}
                onChange={(e) => setNewDisplayName(e.target.value)}
              />
            </label>
            <label>
              Основание правки
              <input
                className="vw-in"
                type="text"
                required
                maxLength={1000}
                disabled={renaming}
                aria-describedby="identity-reason-hint"
                value={correctionReason}
                onChange={(e) => setCorrectionReason(e.target.value)}
              />
            </label>
            <p className="ov-note" id="identity-reason-hint">
              Попадёт в журнал правок.
            </p>
            {correctionError ? (
              <div className="search-banner error" role="alert">
                {correctionError}
              </div>
            ) : null}
            <div className="vw-acts">
              <button
                type="submit"
                className="vw-btn primary"
                disabled={
                  renaming ||
                  !newDisplayName.trim() ||
                  newDisplayName.trim() === name ||
                  !correctionReason.trim()
                }
              >
                {renaming ? 'Сохраняем…' : 'Сохранить правку'}
              </button>
              <button
                type="button"
                className="vw-btn"
                disabled={renaming}
                onClick={() => setIdentityOpen(false)}
              >
                Отмена
              </button>
              {!renaming && newDisplayName.trim() === name ? (
                <span className="ov-note">Введите новое имя.</span>
              ) : !renaming && !correctionReason.trim() ? (
                <span className="ov-note">Укажите основание.</span>
              ) : null}
            </div>
          </form>
          <div>
            <h3>Что будет помечено «Требует пересмотра»</h3>
            <p>
              Все живые выводы, которые опираются на этого автора: в портрете, в парах, в ветках и
              в обзоре. Они меняются одновременно.
            </p>
            <p>Закреплённые исследования не меняются.</p>
          </div>
        </section>
      ) : null}

      <ParticipantScorePaged
        key={`${scopeKey}:${data.snapshot_id}:${includeLinkedAccounts}`}
        corpusId={corpusId}
        snapshotId={data.snapshot_id}
        includeLinkedAccounts={includeLinkedAccounts}
        participantId={participantId}
        participantName={name}
        latest={data.score}
        topPartners={data.top_partners}
        onOpenMessage={(message) =>
          onOpenSourceAnchor({
            corpusId,
            snapshotId: data.snapshot_id,
            messageId: message.message_id,
            revisionId: message.revision_id,
          })
        }
      />

      <div className="vw-two">
        <MeanTickComparison
          title={rateTitle}
          subtitle={
            baseline
              ? `Черта — медиана: у половины из ${countRu(baseline.people, 'другого участника', 'других участников', 'других участников')} значение меньше, у половины больше. Считаем тех, кто сам написал от ${intRu(baseline.min_own_messages)} реплик.`
              : 'Сравнить не с кем: слишком мало других участников с достаточным числом реплик.'
          }
          rows={rows}
          footnote={`Ответов ${intRu(out.explicit_replies_sent)}, начатых разговоров ${intRu(out.unsolicited_or_opening_messages)}.${
            out.median_message_chars !== null
              ? ` Обычная длина реплики ${countRu(out.median_message_chars, 'символ', 'символа', 'символов')}.`
              : ''
          }${
            out.forwarded_messages > 0
              ? ` Пересланных сообщений ${intRu(out.forwarded_messages)}: в вопросы и длину они не входят.`
              : ''
          }`}
        />
        <PartnerReplyWings
          participantName={name}
          partners={data.top_partners}
          onSelectPair={(pairKey) => onNavigatePlacement('pair', pairKey, lens)}
          footnote={`Получено ответов ${intRu(inc.explicit_replies_received)}, вопросов ${intRu(inc.questions_received_from_others)}. ${
            align.available
              ? `Среди них согласие ${align.agreeing_count}, несогласие ${align.disagreeing_count}, уточнение ${align.uncertain_or_repair_count}.`
              : (align.unavailable_reason ?? 'Согласие и несогласие ещё не считали.')
          }`}
        />
      </div>

      {data.top_threads.length > 0 ? (
        <section className="ov-sec vw-rule" aria-label="Ветки споров участника">
          <h2>Ветки споров</h2>
          <div className="vw-links">
            {data.top_threads.map((thread) => (
              <button
                key={thread.thread_key}
                type="button"
                className="ov-link"
                onClick={() => onNavigatePlacement('idea', thread.thread_key, lens)}
              >
                {thread.title} ({intRu(thread.participant_message_count)})
              </button>
            ))}
          </div>
        </section>
      ) : null}

      <section className="ov-sec vw-rule" aria-label="Контекстное сравнение срезов участника">
        <h2>Меняется ли отклик в разных контекстах</h2>
        <div className="vw-seg" role="group" aria-label="Измерение сравнения">
          {DIMENSIONS.map((dim) => (
            <button
              key={dim}
              type="button"
              aria-pressed={dimension === dim}
              onClick={() => setCompareState({ scopeKey, dimension: dim, sliceA: '', sliceB: '' })}
            >
              {DIMENSION_LABELS[dim]}
            </button>
          ))}
        </div>

        {dimension === 'period' ? (
          <div className="vw-pickers">
            <label>
              Граница периодов
              <input
                className="vw-in"
                type="date"
                value={selectedSliceA}
                onChange={(e) => {
                  const nextVal = e.target.value
                  if (
                    nextVal === '' ||
                    /^(19|20)\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/.test(nextVal)
                  ) {
                    pickSlices(nextVal)
                  }
                }}
              />
            </label>
            {selectedSliceA ? (
              <button type="button" className="vw-btn" onClick={() => pickSlices('')}>
                Поставить посередине
              </button>
            ) : (
              <p className="ov-note">Сейчас граница стоит посередине.</p>
            )}
          </div>
        ) : dimension === 'partner' ? (
          partners.length === 0 ? (
            <p className="ov-note" role="status">
              Сравнить не с кем: прямых обменов с другими участниками пока нет.
            </p>
          ) : (
            <div className="vw-pickers">
              <label>
                Собеседник
                <select
                  value={effectiveSliceA}
                  onChange={(e) =>
                    pickSlices(
                      e.target.value,
                      effectiveSliceB === e.target.value ? '' : effectiveSliceB,
                    )
                  }
                >
                  {partners.map((p) => (
                    <option key={p.participant_id} value={p.participant_id}>
                      {p.display_name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                С кем сравнить
                <select
                  value={effectiveSliceB}
                  onChange={(e) => pickSlices(effectiveSliceA, e.target.value)}
                >
                  <option value="">Остальные собеседники</option>
                  {partners
                    .filter((p) => p.participant_id !== effectiveSliceA)
                    .map((p) => (
                      <option key={p.participant_id} value={p.participant_id}>
                        {p.display_name}
                      </option>
                    ))}
                </select>
              </label>
            </div>
          )
        ) : dimension === 'topic' ? (
          threads.length === 0 ? (
            <p className="ov-note" role="status">
              Сравнить нечего: реплик этого участника в ветках споров пока нет.
            </p>
          ) : (
            <div className="vw-pickers">
              <label>
                Ветка
                <select
                  value={effectiveSliceA}
                  onChange={(e) =>
                    pickSlices(
                      e.target.value,
                      effectiveSliceB === e.target.value ? '' : effectiveSliceB,
                    )
                  }
                >
                  {threads.map((t) => (
                    <option key={t.thread_key} value={t.thread_key}>
                      {t.title}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                С чем сравнить
                <select
                  value={effectiveSliceB}
                  onChange={(e) => pickSlices(effectiveSliceA, e.target.value)}
                >
                  <option value="">Всё, что вне этой ветки</option>
                  {threads
                    .filter((t) => t.thread_key !== effectiveSliceA)
                    .map((t) => (
                      <option key={t.thread_key} value={t.thread_key}>
                        {t.title}
                      </option>
                    ))}
                </select>
              </label>
            </div>
          )
        ) : null}

        {compareQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось выполнить сравнение:{' '}
            {compareQuery.error instanceof Error
              ? compareQuery.error.message
              : String(compareQuery.error)}
          </div>
        ) : compareQuery.isLoading ? (
          <SkeletonBox label="Сравниваем…">
            <Skel h={132} r={8} />
          </SkeletonBox>
        ) : compareQuery.data ? (
          <ParticipantSliceComparison
            compare={compareQuery.data}
            onOpenTurn={openTurn}
            onPin={onPinEvidence}
          />
        ) : null}
      </section>

      <section className="ov-sec vw-rule" aria-label="Прочитать самому">
        <h2>Прочитать самому</h2>
        <div className="vw-two">
          {(
            [
              ['Показательные', out.representative_turns, 'support'],
              ['Контрастные', out.atypical_or_exception_turns, 'exception'],
            ] as const
          ).map(([title, turns, role]) => (
            <div key={title}>
              <h3>{title}</h3>
              {turns.length > 0 ? (
                <TurnQuotes turns={turns} role={role} onOpen={openTurn} onPin={onPinEvidence} />
              ) : (
                <p className="ov-note">Таких реплик в снимке не нашлось.</p>
              )}
            </div>
          ))}
        </div>
        {inc.incoming_examples.length > 0 ? (
          <div className="ov-rows">
            <CollapsibleFold
              title="Как к участнику обращаются"
              takeaway={countRu(inc.incoming_examples.length, 'пример', 'примера', 'примеров')}
            >
              <TurnQuotes
                turns={inc.incoming_examples.map((ex) => ex.incoming_turn)}
                role="context"
                onOpen={openTurn}
                onPin={onPinEvidence}
              />
            </CollapsibleFold>
          </div>
        ) : null}
      </section>

      <ParticipantAccountLinksCard
        corpusId={corpusId}
        participantId={participantId}
        snapshotId={data.snapshot_id}
        onSelectParticipant={(nextParticipantId) =>
          onNavigatePlacement('participant', nextParticipantId, lens)
        }
      />

      <section className="ov-sec" aria-label="Профиль участника">
        <h2>Профиль участника</h2>
        <p className="ov-note">
          Привычки, факты и наблюдаемые линии открываются отдельно от краткого портрета.
        </p>
        <button
          type="button"
          className="vw-btn"
          aria-expanded={profileOpen}
          onClick={() =>
            setProfileOpenScope((openScope) =>
              openScope === portraitScopeKey ? null : portraitScopeKey,
            )
          }
        >
          {profileOpen ? 'Скрыть профиль участника' : 'Открыть профиль участника'}
        </button>
        {profileOpen ? (
          <LazyViewBoundary resetKey={`${corpusId}:${participantId}:${data.snapshot_id}:profile`}>
            <LazyParticipantProfileSections
              corpusId={corpusId}
              participantId={participantId}
              snapshotId={data.snapshot_id}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onChallengeClaim={(claimId) => {
                if (claimId.trim()) {
                  setChallengeTarget({ scopeKey: portraitScopeKey, claimId })
                }
              }}
            />
          </LazyViewBoundary>
        ) : null}
        {challengeClaimId ? (
          <LazyViewBoundary resetKey={`${corpusId}:${data.snapshot_id}:${challengeClaimId}:challenge`}>
            <LazyChallengePacketPanel
              corpusId={corpusId}
              snapshotId={data.snapshot_id}
              claimId={challengeClaimId}
              onClose={() => setChallengeTarget(null)}
            />
          </LazyViewBoundary>
        ) : null}
      </section>

      {children}
    </section>
  )
}
