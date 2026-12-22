import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  BookmarkPlus,
  CheckCircle2,
  Fingerprint,
  GitBranch,
  Scale,
  Users,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import {
  correctParticipantIdentity,
  fetchParticipantPortrait,
  fetchParticipantSliceCompare,
} from '../api/client'
import type {
  EvidenceBasketItem,
  InterpretationLens,
  MessageItem,
  ParticipantIdentityCorrectionResult,
  ParticipantSliceDimension,
  ParticipantSliceSummary,
  PortraitTurnCard,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { ParticipantAccountLinksCard } from './ParticipantAccountLinksCard'
import {
  MeanTickComparison,
  ParticipantScoreSvg,
  PartnerReplyWings,
} from './ui/ParticipantScoreSvg'

type ParticipantPortraitPanelProps = {
  corpusId: string
  participantId: string
  snapshotId?: string
  lens: InterpretationLens | ''
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  messages?: MessageItem[]
  onOpenMessage?: (messageId: string) => void
}

const DIMENSION_LABELS: Record<ParticipantSliceDimension, string> = {
  purpose: 'Вопросы vs утверждения',
  period: 'Ранний vs поздний период',
  partner: 'По собеседнику',
  topic: 'По теме / ветке',
}

function fmtPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function fmtPp(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${value >= 0 ? '+' : ''}${value.toFixed(1)} п.п.`
}

function toBasketItem(
  turn: PortraitTurnCard,
  role: 'support' | 'exception' | 'context' = 'support',
): EvidenceBasketItem {
  return {
    corpus_id: turn.source_anchor.corpus_id,
    snapshot_id: turn.source_anchor.snapshot_id,
    message_id: turn.message_id,
    revision_id: turn.revision_id,
    sender_name: turn.sender_name,
    sent_at: turn.sent_at,
    excerpt: turn.excerpt,
    role,
    rationale: turn.role_note ?? '',
  }
}

function SliceColumn({
  slice,
  onOpenTurn,
  onPinEvidence,
}: {
  slice: ParticipantSliceSummary
  onOpenTurn: (turn: PortraitTurnCard) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
}) {
  return (
    <div className="slice-column">
      <div className="slice-column-head">
        <h4>{slice.label}</h4>
        <span className="atlas-pill">n = {slice.eligible_messages}</span>
      </div>
      {slice.sparse_warning ? (
        <p className="portrait-warn-badge">
          <AlertTriangle aria-hidden="true" size={13} /> Разреженный срез (&lt; 5 реплик)
        </p>
      ) : null}
      <dl className="slice-dl">
        <div>
          <dt>Доля отклика</dt>
          <dd>
            {fmtPct(slice.reply_rate_confirmed)}
            {slice.unresolved_replied_to > 0
              ? ` .. ${fmtPct(slice.reply_rate_upper_bound)}`
              : ''}
          </dd>
        </div>
        <div>
          <dt>Вопросы</dt>
          <dd>
            {slice.questions_count} ({fmtPct(slice.question_rate)})
          </dd>
        </div>
        <div>
          <dt>Развёрнутые (≥60 симв.)</dt>
          <dd>
            {slice.substantive_count} ({fmtPct(slice.substantive_rate)})
          </dd>
        </div>
        <div>
          <dt>Медианная длина</dt>
          <dd>{slice.median_chars !== null ? `${slice.median_chars} симв.` : '—'}</dd>
        </div>
        <div>
          <dt>Выраженное согласие / спор</dt>
          <dd>
            {slice.expressed_alignment.available
              ? `согласие: ${slice.expressed_alignment.agreeing_count} · несогласие: ${slice.expressed_alignment.disagreeing_count} · уточн.: ${slice.expressed_alignment.uncertain_or_repair_count}`
              : 'нет разметки (ответы ≠ согласие)'}
          </dd>
        </div>
      </dl>

      {slice.representative_turns.length > 0 ? (
        <div className="slice-examples">
          <strong>Показательные примеры:</strong>
          {slice.representative_turns.map((turn) => (
            <div key={turn.message_id} className="portrait-turn-snippet">
              <p>{turn.excerpt}</p>
              <div className="portrait-turn-actions">
                <button
                  type="button"
                  className="evidence-jump-btn"
                  onClick={() => onOpenTurn(turn)}
                >
                  Источник
                </button>
                {onPinEvidence ? (
                  <button
                    type="button"
                    className="pin-evidence-btn"
                    onClick={() => onPinEvidence(toBasketItem(turn, 'support'))}
                  >
                    <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
                  </button>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {slice.complicating_turns.length > 0 ? (
        <div className="slice-examples">
          <strong>Контрастные / осложняющие примеры:</strong>
          {slice.complicating_turns.map((turn) => (
            <div key={turn.message_id} className="portrait-turn-snippet">
              <p>{turn.excerpt}</p>
              <div className="portrait-turn-actions">
                <button
                  type="button"
                  className="evidence-jump-btn"
                  onClick={() => onOpenTurn(turn)}
                >
                  Источник
                </button>
                {onPinEvidence ? (
                  <button
                    type="button"
                    className="pin-evidence-btn"
                    onClick={() => onPinEvidence(toBasketItem(turn, 'exception'))}
                  >
                    <BookmarkPlus aria-hidden="true" size={13} /> В исключения
                  </button>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}

export function ParticipantPortraitPanel({
  corpusId,
  participantId,
  snapshotId,
  lens,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onPinEvidence,
  messages,
  onOpenMessage,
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
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['participant-portrait', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['recalculation-status', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['group-portrait', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['live-claims', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['relationship-pairs', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['idea-history', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['workspace', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['archive-search-facets', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['participant-identity', vars.participantId] }),
      ])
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
  })

  const data = portraitQuery.data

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

  const canRunCompare = Boolean(
    data &&
      (dimension === 'purpose' ||
        dimension === 'period' ||
        (dimension === 'partner' && effectiveSliceA) ||
        (dimension === 'topic' && effectiveSliceA)),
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
        },
        signal,
      ),
    enabled: canRunCompare,
  })

  if (portraitQuery.isError) {
    return (
      <section className="portrait-panel" aria-label="Двусторонний портрет участника">
        <div className="search-banner error" role="alert">
          Не удалось загрузить портрет участника:{' '}
          {portraitQuery.error instanceof Error
            ? portraitQuery.error.message
            : String(portraitQuery.error)}
        </div>
      </section>
    )
  }

  if (portraitQuery.isLoading && !data) {
    return (
      <section className="portrait-panel" aria-label="Двусторонний портрет участника">
        <div className="search-banner info" role="status">
          Загружаем двусторонний портрет участника…
        </div>
      </section>
    )
  }

  if (!data) {
    return null
  }

  const out = data.outgoing_contributions
  const inc = data.incoming_reception
  const align = inc.expressed_alignment_received

  const openTurn = (turn: PortraitTurnCard) => {
    onOpenSourceAnchor({
      corpusId: turn.source_anchor.corpus_id,
      snapshotId: turn.source_anchor.snapshot_id,
      messageId: turn.source_anchor.message_id,
      revisionId: turn.source_anchor.revision_id,
    })
  }

  const cmp = compareQuery.data

  return (
    <section className="portrait-panel" aria-label="Двусторонний портрет участника">
      <div className="portrait-coverage-strip">
        <span>
          Сообщений участника: <strong>{out.messages_sent}</strong> (
          {fmtPct(out.share_of_resolved_messages)} от установленных авторов)
        </span>
        <span>
          Собеседников: <strong>{data.top_partners.length}</strong>
        </span>
        <span>
          Веток: <strong>{data.top_threads.length}</strong>
        </span>
        {data.coverage.snapshot_unresolved_sender_messages > 0 ? (
          <span className="portrait-warn-badge">
            <AlertTriangle aria-hidden="true" size={13} /> Неразрешённых авторов в снимке:{' '}
            {data.coverage.snapshot_unresolved_sender_messages} (исключены)
          </span>
        ) : null}
        <button
          type="button"
          className="secondary-small"
          disabled={identityCorrectionMutation.isPending}
          onClick={() => {
            setCorrectionError(null)
            if (!identityOpen) {
              setNewDisplayName(data.participant.display_name)
            }
            setIdentityOpen((prev) => !prev)
          }}
        >
          <Fingerprint aria-hidden="true" size={13} /> Уточнить имя / идентичность
        </button>
      </div>
      <p className="muted-note portrait-archive-note">{data.coverage.archive_bounded_note}</p>

      {(data.linked_accounts_count ?? 0) > 0 ? (
        <div className="cluster-mode-bar" role="group" aria-label="Режим отображения связанных аккаунтов">
          <button
            type="button"
            className={!includeLinkedAccounts ? 'lens-pill active' : 'lens-pill'}
            onClick={() => setClusterModeScope(null)}
          >
            Только этот аккаунт
          </button>
          <button
            type="button"
            className={includeLinkedAccounts ? 'lens-pill active' : 'lens-pill'}
            onClick={() => setClusterModeScope(scopeKey)}
          >
            Вся связка (+{data.linked_accounts_count} акк., только чтение)
          </button>
          {data.scope_mode === 'linked_cluster' && data.included_accounts ? (
            <span className="muted-note">
              Объединённый просмотр без слияния L0:{' '}
              {data.included_accounts.map((acc) => acc.display_name).join(' + ')}
            </span>
          ) : null}
        </div>
      ) : null}

      <ParticipantAccountLinksCard
        corpusId={corpusId}
        participantId={participantId}
        snapshotId={data.snapshot_id}
        onSelectParticipant={(nextParticipantId) =>
          onNavigatePlacement('participant', nextParticipantId, lens)
        }
      />

      {correctionNotice ? (
        <div className="merge-result-summary" role="status">
          <div className="merge-result-head">
            <CheckCircle2 aria-hidden="true" size={15} />
            <strong>
              Имя обновлено → «{correctionNotice.participant.display_name}». Затронутых живых
              выводов переведено в «Требует пересмотра»:{' '}
              {correctionNotice.affected_placement_count}.
            </strong>
          </div>
          <span className="muted-note">
            Закреплённые сохранённые расследования и исторические цитаты остались неизменными.
          </span>
        </div>
      ) : null}

      {identityOpen ? (
        <form
          className="identity-correction-form"
          aria-label="Коррекция имени участника (P0.2)"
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
          <strong>Коррекция отображаемого имени и проверка зависимостей (P0.2)</strong>
          <p className="muted-note">
            Новое имя применится к участнику, а все живые карточки (Обзор, Участники, Пары, Идеи),
            опирающиеся на этого автора, будут атомарно помечены «Требует пересмотра».
          </p>
          <div className="composer-form-row">
            <label>
              Новое отображаемое имя
              <input
                type="text"
                required
                maxLength={240}
                disabled={identityCorrectionMutation.isPending}
                value={newDisplayName}
                onChange={(e) => setNewDisplayName(e.target.value)}
              />
            </label>
            <label>
              Основание правки
              <input
                type="text"
                required
                maxLength={1000}
                disabled={identityCorrectionMutation.isPending}
                placeholder="Например: Сопоставлено по source roster / уточнён псевдоним"
                value={correctionReason}
                onChange={(e) => setCorrectionReason(e.target.value)}
              />
            </label>
          </div>
          {correctionError ? (
            <div className="search-banner error" role="alert">
              {correctionError}
            </div>
          ) : null}
          <div className="inline-form-actions">
            <button
              type="submit"
              className="primary-small"
              disabled={
                identityCorrectionMutation.isPending ||
                !newDisplayName.trim() ||
                newDisplayName.trim() === data.participant.display_name ||
                !correctionReason.trim()
              }
            >
              {identityCorrectionMutation.isPending ? 'Применяем…' : 'Сохранить правку идентичности'}
            </button>
            <button
              type="button"
              className="secondary-small"
              disabled={identityCorrectionMutation.isPending}
              onClick={() => setIdentityOpen(false)}
            >
              Отмена
            </button>
          </div>
        </form>
      ) : null}

      {/* 1:1 Participant Swimlane Reply-Score SVG */}
      <ParticipantScoreSvg
        corpusId={corpusId}
        snapshotId={data.snapshot_id}
        participantId={participantId}
        participantName={data.participant.display_name}
        messages={messages}
        topPartners={data.top_partners}
        onOpenMessage={onOpenMessage}
      />

      {/* 1:1 Two-column Mean-Tick Comparison + Partner Bilateral Wings */}
      <div className="hx-people-grid-2">
        <MeanTickComparison
          title={
            inc.incoming_reply_rate_confirmed !== null &&
            inc.group_baseline_reply_rate_confirmed !== null &&
            inc.incoming_reply_rate_confirmed > inc.group_baseline_reply_rate_confirmed + 0.02
              ? 'Получает ответ чаще среднего'
              : inc.incoming_reply_rate_confirmed !== null &&
                  inc.group_baseline_reply_rate_confirmed !== null &&
                  inc.incoming_reply_rate_confirmed < inc.group_baseline_reply_rate_confirmed - 0.02
                ? 'Получает ответ реже остальных'
                : 'Профиль относительно остальных'
          }
          subtitle="Черта — среднее по остальным участникам."
          rows={[
            {
              label: 'Реплики с откликом',
              valueLowPct: (inc.incoming_reply_rate_confirmed ?? 0) * 100,
              valueHighPct:
                inc.unresolved_outcome_messages > 0 && inc.incoming_reply_rate_upper_bound !== null
                  ? inc.incoming_reply_rate_upper_bound * 100
                  : (inc.incoming_reply_rate_confirmed ?? 0) * 100,
              baselinePct:
                inc.group_baseline_reply_rate_confirmed !== null
                  ? inc.group_baseline_reply_rate_confirmed * 100
                  : null,
              countText:
                inc.unresolved_outcome_messages > 0
                  ? `${Math.round((inc.incoming_reply_rate_confirmed ?? 0) * inc.eligible_messages_for_reply_rate)}–${Math.round((inc.incoming_reply_rate_upper_bound ?? inc.incoming_reply_rate_confirmed ?? 0) * inc.eligible_messages_for_reply_rate)} из ${inc.eligible_messages_for_reply_rate}`
                  : `${Math.round((inc.incoming_reply_rate_confirmed ?? 0) * inc.eligible_messages_for_reply_rate)} из ${inc.eligible_messages_for_reply_rate}`,
            },
            {
              label: 'Вопросы',
              valueLowPct: (out.question_rate ?? 0) * 100,
              valueHighPct: (out.question_rate ?? 0) * 100,
              baselinePct:
                out.group_baseline.available && out.group_baseline.question_rate !== null
                  ? out.group_baseline.question_rate * 100
                  : null,
              countText: `${out.questions_asked} из ${out.messages_sent}`,
            },
            {
              label: 'Развёрнутые реплики',
              sublabel: 'от 60 символов',
              valueLowPct: (out.substantive_rate ?? 0) * 100,
              valueHighPct: (out.substantive_rate ?? 0) * 100,
              baselinePct:
                out.group_baseline.available && out.group_baseline.substantive_rate !== null
                  ? out.group_baseline.substantive_rate * 100
                  : null,
              countText: `${out.substantive_messages_count} из ${out.messages_sent}`,
            },
          ]}
          footnote={`Ответов ${out.explicit_replies_sent}, начатых разговоров ${out.unsolicited_or_opening_messages}. Медиана длины ${out.median_message_chars !== null ? `${out.median_message_chars} символов` : '—'}.`}
        />

        <PartnerReplyWings
          participantName={data.participant.display_name}
          partners={data.top_partners}
          onSelectPair={(pairKey) => onNavigatePlacement('pair', pairKey, lens)}
          footnote={
            align.available
              ? `Реакции на реплики: согласие ${align.agreeing_count}, несогласие ${align.disagreeing_count}, уточнение ${align.uncertain_or_repair_count}.`
              : 'Метки согласия и несогласия ещё не рассчитаны (ответ не означает согласия).'
          }
        />
      </div>

      {/* Two-Direction Profile */}
      <div className="portrait-two-col">
        {/* Direction 1: Outgoing Contributions */}
        <article className="portrait-card" aria-label="Что вносит участник">
          <div className="section-title-row">
            <ArrowUpRight aria-hidden="true" size={16} />
            <h3>Что вносит участник (исходящие вклады)</h3>
          </div>
          <div className="portrait-metrics-grid compact">
            <div className="portrait-stat">
              <span>Вопросы</span>
              <strong>
                {out.questions_asked} ({fmtPct(out.question_rate)})
              </strong>
              <small>
                База других:{' '}
                {out.group_baseline.available ? fmtPct(out.group_baseline.question_rate) : '—'}
              </small>
            </div>
            <div className="portrait-stat">
              <span>Развёрнутые (≥60 симв.)</span>
              <strong>
                {out.substantive_messages_count} ({fmtPct(out.substantive_rate)})
              </strong>
              <small>
                База других:{' '}
                {out.group_baseline.available ? fmtPct(out.group_baseline.substantive_rate) : '—'}
              </small>
            </div>
            <div className="portrait-stat">
              <span>Ответы / инициации</span>
              <strong>
                {out.explicit_replies_sent} / {out.unsolicited_or_opening_messages}
              </strong>
              <small>
                Медиана длины:{' '}
                {out.median_message_chars !== null ? `${out.median_message_chars} симв.` : '—'}
              </small>
            </div>
          </div>

          {out.representative_turns.length > 0 ? (
            <div className="portrait-entry-group">
              <h4>Показательные реплики</h4>
              {out.representative_turns.map((turn) => (
                <div key={turn.message_id} className="portrait-turn-snippet">
                  <div className="portrait-turn-meta">
                    <span>{turn.role_note}</span>
                    <span>откликов: {turn.reply_count}</span>
                  </div>
                  <p>{turn.excerpt}</p>
                  <div className="portrait-turn-actions">
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() => openTurn(turn)}
                    >
                      Открыть источник
                    </button>
                    {onPinEvidence ? (
                      <button
                        type="button"
                        className="pin-evidence-btn"
                        onClick={() => onPinEvidence(toBasketItem(turn, 'support'))}
                      >
                        <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
                      </button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}

          {out.atypical_or_exception_turns.length > 0 ? (
            <div className="portrait-entry-group">
              <h4>Контрастные и нетипичные реплики</h4>
              {out.atypical_or_exception_turns.map((turn) => (
                <div key={turn.message_id} className="portrait-turn-snippet">
                  <div className="portrait-turn-meta">
                    <span>{turn.role_note}</span>
                  </div>
                  <p>{turn.excerpt}</p>
                  <div className="portrait-turn-actions">
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() => openTurn(turn)}
                    >
                      Открыть источник
                    </button>
                    {onPinEvidence ? (
                      <button
                        type="button"
                        className="pin-evidence-btn"
                        onClick={() => onPinEvidence(toBasketItem(turn, 'exception'))}
                      >
                        <BookmarkPlus aria-hidden="true" size={13} /> В исключения
                      </button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </article>

        {/* Direction 2: Incoming Reception */}
        <article className="portrait-card" aria-label="С чем обращаются к участнику">
          <div className="section-title-row">
            <ArrowDownLeft aria-hidden="true" size={16} />
            <h3>С чем к нему обращаются и как откликаются</h3>
          </div>
          <div className="portrait-metrics-grid compact">
            <div className="portrait-stat">
              <span>Входящие ответы / вопросы</span>
              <strong>
                {inc.explicit_replies_received} / {inc.questions_received_from_others}
              </strong>
              <small>Отвечавших собеседников: {inc.distinct_partners_replying}</small>
            </div>
            <div className="portrait-stat">
              <span>Доля сообщений с откликом</span>
              <strong>
                {fmtPct(inc.incoming_reply_rate_confirmed)}
                {inc.unresolved_outcome_messages > 0
                  ? ` .. ${fmtPct(inc.incoming_reply_rate_upper_bound)}`
                  : ''}
              </strong>
              <small>
                База других: {fmtPct(inc.group_baseline_reply_rate_confirmed)} · n ={' '}
                {inc.eligible_messages_for_reply_rate}
              </small>
            </div>
          </div>

          <div className="alignment-separation-box" aria-label="Выраженное согласие отдельно от объёма ответов">
            <strong>Выраженное согласие и несогласие (отдельно от числа ответов):</strong>
            {align.available ? (
              <div className="alignment-pills">
                <span className="atlas-pill agree">Согласие: {align.agreeing_count}</span>
                <span className="atlas-pill disagree">Несогласие: {align.disagreeing_count}</span>
                <span className="atlas-pill repair">
                  Уточнение / ремонт: {align.uncertain_or_repair_count}
                </span>
              </div>
            ) : (
              <p className="muted-note">{align.unavailable_reason}</p>
            )}
          </div>

          {inc.incoming_examples.length > 0 ? (
            <div className="portrait-entry-group">
              <h4>Примеры входящих вопросов и откликов</h4>
              {inc.incoming_examples.map((ex) => (
                <div key={ex.incoming_turn.message_id} className="portrait-turn-snippet">
                  <div className="portrait-turn-meta">
                    <strong>{ex.incoming_turn.sender_name}</strong>
                    <span>{ex.incoming_turn.role_note}</span>
                  </div>
                  <p>{ex.incoming_turn.excerpt}</p>
                  <div className="portrait-turn-actions">
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() => openTurn(ex.incoming_turn)}
                    >
                      Открыть отклик
                    </button>
                    {onPinEvidence ? (
                      <button
                        type="button"
                        className="pin-evidence-btn"
                        onClick={() => onPinEvidence(toBasketItem(ex.incoming_turn, 'context'))}
                      >
                        <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
                      </button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </article>
      </div>

      {/* Cross-links to Relationships & Ideas */}
      {(data.top_partners.length > 0 || data.top_threads.length > 0) ? (
        <div className="portrait-crosslinks-bar">
          {data.top_partners.length > 0 ? (
            <div className="portrait-links-group">
              <span className="muted-note">
                <Users aria-hidden="true" size={13} /> Отношения с собеседниками:
              </span>
              {data.top_partners.slice(0, 5).map((partner) => (
                <button
                  key={partner.participant_id}
                  type="button"
                  className="chip-jump-btn"
                  onClick={() => onNavigatePlacement('pair', partner.pair_key, lens)}
                >
                  {partner.display_name} ({partner.sent_to_partner}→ / ←
                  {partner.received_from_partner})
                </button>
              ))}
            </div>
          ) : null}
          {data.top_threads.length > 0 ? (
            <div className="portrait-links-group">
              <span className="muted-note">
                <GitBranch aria-hidden="true" size={13} /> Темы и споры:
              </span>
              {data.top_threads.slice(0, 5).map((thread) => (
                <button
                  key={thread.thread_key}
                  type="button"
                  className="chip-jump-btn"
                  onClick={() => onNavigatePlacement('idea', thread.thread_key, lens)}
                >
                  {thread.title} ({thread.participant_message_count})
                </button>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Interactive Within-Person Contextual Slice Comparison */}
      <article className="portrait-card" aria-label="Контекстное сравнение срезов участника">
        <div className="portrait-card-head">
          <div className="section-title-row">
            <Scale aria-hidden="true" size={16} />
            <h3>Сравнить контексты этого участника</h3>
          </div>
          <div className="lens-switcher" role="tablist" aria-label="Измерение сравнения">
            {(['purpose', 'period', 'partner', 'topic'] as ParticipantSliceDimension[]).map(
              (dim) => (
                <button
                  key={dim}
                  type="button"
                  role="tab"
                  aria-selected={dimension === dim}
                  className={dimension === dim ? 'lens-pill active' : 'lens-pill'}
                  onClick={() =>
                    setCompareState({ scopeKey, dimension: dim, sliceA: '', sliceB: '' })
                  }
                >
                  {DIMENSION_LABELS[dim]}
                </button>
              ),
            )}
          </div>
        </div>

        {dimension === 'period' ? (
          <div className="portrait-split-control">
            <label htmlFor="participant-period-split-date">Дата разбиения периодов участника</label>
            <input
              id="participant-period-split-date"
              type="date"
              value={selectedSliceA}
              onChange={(e) =>
                setCompareState({
                  scopeKey,
                  dimension: 'period',
                  sliceA: e.target.value,
                  sliceB: '',
                })
              }
            />
            {selectedSliceA ? (
              <button
                type="button"
                className="secondary-btn"
                onClick={() =>
                  setCompareState({
                    scopeKey,
                    dimension: 'period',
                    sliceA: '',
                    sliceB: '',
                  })
                }
              >
                Авто-середина
              </button>
            ) : null}
          </div>
        ) : dimension === 'partner' ? (
          partners.length === 0 ? (
            <div className="search-banner info" role="status">
              У участника пока нет явных направленных обменов с другими установленными участниками
              для сравнения по собеседникам.
            </div>
          ) : (
            <div className="slice-selectors-row">
              <label>
                Срез A (собеседник):
                <select
                  aria-label="Собеседник среза A"
                  value={effectiveSliceA}
                  onChange={(e) =>
                    setCompareState({
                      scopeKey,
                      dimension: 'partner',
                      sliceA: e.target.value,
                      sliceB: effectiveSliceB === e.target.value ? '' : effectiveSliceB,
                    })
                  }
                >
                  {partners.map((p) => (
                    <option key={p.participant_id} value={p.participant_id}>
                      {p.display_name} ({p.sent_to_partner} исх. / {p.received_from_partner} вх.)
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Срез B (с чем сравнить):
                <select
                  aria-label="Собеседник среза B"
                  value={effectiveSliceB}
                  onChange={(e) =>
                    setCompareState({
                      scopeKey,
                      dimension: 'partner',
                      sliceA: effectiveSliceA,
                      sliceB: e.target.value,
                    })
                  }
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
            <div className="search-banner info" role="status">
              У участника пока нет сообщений в зафиксированных продолжающихся ветках для сравнения
              по темам.
            </div>
          ) : (
            <div className="slice-selectors-row">
              <label>
                Срез A (ветка):
                <select
                  aria-label="Тема среза A"
                  value={effectiveSliceA}
                  onChange={(e) =>
                    setCompareState({
                      scopeKey,
                      dimension: 'topic',
                      sliceA: e.target.value,
                      sliceB: effectiveSliceB === e.target.value ? '' : effectiveSliceB,
                    })
                  }
                >
                  {threads.map((t) => (
                    <option key={t.thread_key} value={t.thread_key}>
                      {t.title} ({t.participant_message_count} реплик)
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Срез B (с чем сравнить):
                <select
                  aria-label="Тема среза B"
                  value={effectiveSliceB}
                  onChange={(e) =>
                    setCompareState({
                      scopeKey,
                      dimension: 'topic',
                      sliceA: effectiveSliceA,
                      sliceB: e.target.value,
                    })
                  }
                >
                  <option value="">Вне выбранной темы</option>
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
            Не удалось выполнить сравнение срезов:{' '}
            {compareQuery.error instanceof Error
              ? compareQuery.error.message
              : String(compareQuery.error)}
          </div>
        ) : null}

        {cmp ? (
          <>
            <div className="slice-compare-grid">
              <SliceColumn slice={cmp.slice_a} onOpenTurn={openTurn} onPinEvidence={onPinEvidence} />
              <SliceColumn slice={cmp.slice_b} onOpenTurn={openTurn} onPinEvidence={onPinEvidence} />
            </div>

            {!cmp.comparison_available ? (
              <div className="search-banner info" role="status">
                {cmp.comparison_unavailable_reason ?? 'Количественное сравнение срезов недоступно.'}
              </div>
            ) : cmp.reply_rate_comparison ? (
              <div className="slice-diff-summary">
                <span>
                  Разница доли отклика (B − A):{' '}
                  <strong>{fmtPp(cmp.reply_rate_comparison.result.total_change_pp)}</strong>
                </span>
                {cmp.reply_rate_comparison.result.missingness_bounds ? (
                  <span>
                    Границы с пропусками:{' '}
                    <strong>
                      {fmtPp(cmp.reply_rate_comparison.result.missingness_bounds.diff_lower_pp)} ..{' '}
                      {fmtPp(cmp.reply_rate_comparison.result.missingness_bounds.diff_upper_pp)}
                    </strong>
                  </span>
                ) : null}
                {cmp.reply_rate_comparison.result.kitagawa_decomposition.status === 'available' ? (
                  <span>
                    Внутри сопоставимых длин:{' '}
                    <strong>
                      {fmtPp(
                        cmp.reply_rate_comparison.result.kitagawa_decomposition
                          .within_context_change_pp,
                      )}
                    </strong>
                  </span>
                ) : null}
              </div>
            ) : null}

            {cmp.caveats.length > 0 ? (
              <ul className="portrait-notes-list">
                {cmp.caveats.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
            ) : null}
          </>
        ) : null}
      </article>
    </section>
  )
}
