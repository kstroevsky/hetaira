import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, Bookmark, Check, Copy, X } from 'lucide-react'
import { useEffect, useState } from 'react'

import { reviewManualAnnotation } from '../api/client'
import { invalidateAfterConversationGraphChange } from '../api/queryOptions'
import type {
  EvidenceBasketItem,
  ScopedSource,
  ScopedSourceSpan,
  ScopedSourceTurn,
} from '../api/types'
import { type SourceDeepLink, buildSourceDeepLinkHref } from '../sourceLinkState'
import { valueRu } from './ui/annotationLabels'
import { dateTimeRu } from './ui/formatRu'
import { MessageAttachments, MessageWords } from './ui/MessageAttachments'
import { Skel, SkeletonBox, SkeletonLines } from './ui/Skeleton'

type SourceContextReaderProps = {
  source?: ScopedSource
  loading: boolean
  error: Error | null
  activeLink: SourceDeepLink
  onSelectTurn: (turn: ScopedSourceTurn) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  onClose: () => void
  returnLabel?: string
}

const reviewStatusLabels: Record<string, string> = {
  provisional: 'Предварительно',
  confirmed: 'Подтверждено',
  disputed: 'Оспорено',
  rejected: 'Отклонено',
}

function IdentityChip({ status }: { status: ScopedSourceTurn['sender_identity_status'] }) {
  if (status === 'unresolved') {
    return <span className="vw-chip dash">неустановленный отправитель</span>
  }
  return status === 'service' ? <span className="vw-chip">система</span> : null
}

function Byline({ turn }: { turn: ScopedSourceTurn }) {
  return (
    <span className="vw-by">
      <b>{turn.sender_name}</b>
      <span>
        № {turn.external_id}, {dateTimeRu(turn.sent_at)}
      </span>
      <IdentityChip status={turn.sender_identity_status} />
    </span>
  )
}

function AnchorText({ text, span }: { text: string; span: ScopedSourceSpan | null }) {
  const usable =
    span && span.start_utf16 >= 0 && span.end_utf16 > span.start_utf16 && span.end_utf16 <= text.length
  return (
    <p className="cs-prose">
      {usable ? (
        <>
          {text.slice(0, span.start_utf16)}
          <mark className="source-span-mark">{text.slice(span.start_utf16, span.end_utf16)}</mark>
          {text.slice(span.end_utf16)}
        </>
      ) : (
        text
      )}
    </p>
  )
}

function Neighbors({
  title,
  turns,
  onSelect,
}: {
  title: string
  turns: ScopedSourceTurn[]
  onSelect: (turn: ScopedSourceTurn) => void
}) {
  return turns.length ? (
    <section className="cs-turns">
      <h3>{title}</h3>
      {turns.map((turn) => (
        <button
          key={`${turn.message_id}:${turn.revision_id}`}
          type="button"
          className="cs-turn"
          onClick={() => onSelect(turn)}
        >
          <Byline turn={turn} />
          <MessageWords text={turn.text} attachments={turn.attachments} />
        </button>
      ))}
    </section>
  ) : null
}

const REVIEW_ACTIONS = [
  ['confirmed', 'Подтвердить'],
  ['disputed', 'Оспорить'],
  ['rejected', 'Отклонить'],
] as const

const PLATFORMS: Record<string, string> = {
  telegram: 'Telegram',
  telegram_html: 'Telegram',
  whatsapp: 'WhatsApp',
}

export function SourceContextReader({
  source,
  loading,
  error,
  activeLink,
  onSelectTurn,
  onPinEvidence,
  onClose,
  returnLabel = 'Закрыть контекст',
}: SourceContextReaderProps) {
  const queryClient = useQueryClient()
  const [copied, setCopied] = useState(false)
  const [reviewError, setReviewError] = useState<string | null>(null)

  useEffect(() => {
    setReviewError(null)
  }, [
    activeLink.corpusId,
    activeLink.snapshotId,
    activeLink.messageId,
    activeLink.revisionId,
  ])

  const reviewMutation = useMutation({
    mutationFn: ({
      annotationId,
      decision,
    }: {
      annotationId: string
      decision: 'confirmed' | 'disputed' | 'rejected'
      scope: { corpusId: string; snapshotId: string; messageId: string }
    }) => reviewManualAnnotation(annotationId, decision, 'pilot-reviewer'),
    onSuccess: async (_data, variables) => {
      setReviewError(null)
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: [
            'scoped-source',
            variables.scope.corpusId,
            variables.scope.snapshotId,
            variables.scope.messageId,
          ],
        }),
        invalidateAfterConversationGraphChange(queryClient, variables.scope.corpusId),
      ])
    },
    onError: (err) => {
      setReviewError(err instanceof Error ? err.message : String(err))
    },
  })

  const canCopyDeepLink = Boolean(source && !activeLink.invalidSpanReason && !error)

  const handleCopyDeepLink = () => {
    if (!canCopyDeepLink || !source) return
    // Exclude session-local search_ref so copied links open cleanly in fresh browser sessions.
    const href = buildSourceDeepLinkHref(
      {
        corpusId: source.corpus_id,
        snapshotId: source.snapshot_id,
        messageId: source.anchor.message_id,
        revisionId: source.anchor.revision_id,
        startCodepoint: source.selected_span?.start_codepoint,
        endCodepoint: source.selected_span?.end_codepoint,
        spanHash: source.selected_span?.exact_text_hash,
      },
      { includeSearchRef: false },
    )
    const absoluteUrl = `${window.location.origin}${href}`
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(absoluteUrl).catch(() => {})
    }
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1800)
  }

  const effectiveErrorMessage = activeLink.invalidSpanReason ?? error?.message ?? null

  const anchor = source?.anchor
  const replyTarget = source?.reply_target_status === 'resolved_in_snapshot' ? source.reply_target : null

  return (
    <section className="cs-col cs-source" aria-label="Точный источник и контекст">
      <header className="cs-head">
        <h2>Точный источник</h2>
        <div className="vw-acts">
          <button
            className="vw-btn sm"
            type="button"
            onClick={handleCopyDeepLink}
            disabled={!canCopyDeepLink}
          >
            {copied ? <Check aria-hidden="true" size={15} /> : <Copy aria-hidden="true" size={15} />}
            {copied ? 'Ссылка скопирована' : 'Копировать ссылку'}
          </button>
          <button
            className="vw-btn sm cs-icon"
            type="button"
            aria-label={returnLabel}
            title={returnLabel}
            onClick={onClose}
          >
            <X aria-hidden="true" size={16} />
          </button>
        </div>
      </header>

      {loading && !activeLink.invalidSpanReason ? (
        <SkeletonBox label="Загружаем закреплённую ревизию и контекст…">
          <SkeletonLines rows={3} />
          <Skel h={96} r={8} />
          <SkeletonLines rows={3} />
        </SkeletonBox>
      ) : null}

      {effectiveErrorMessage ? (
        <div className="search-banner error" role="alert">
          <div className="search-banner-title">
            <AlertTriangle aria-hidden="true" />
            <strong>Не удалось открыть точную ссылку</strong>
          </div>
          <p>{effectiveErrorMessage}</p>
        </div>
      ) : null}

      {source && anchor && !activeLink.invalidSpanReason ? (
        <>
          {!source.is_latest_snapshot || source.newer_revision_exists ? (
            <div className="search-banner partial" role="status">
              <span>
                Открыт исторический снимок <code>{source.snapshot_id.slice(0, 8)}</code>
                {source.newer_revision_exists
                  ? ': после этого снимка сообщение редактировалось, но показан исходный текст закреплённой ревизии.'
                  : ': в корпусе доступен более новый снимок.'}
              </span>
            </div>
          ) : null}

          <div>
            {replyTarget ? (
              <div className="cs-reply" aria-label="Исходное сообщение ответа" role="group">
                <span className="ov-note">Отвечает на № {replyTarget.external_id} в этом же снимке</span>
                <Byline turn={replyTarget} />
                <MessageWords text={replyTarget.text} attachments={replyTarget.attachments} />
                <button className="ov-link" type="button" onClick={() => onSelectTurn(replyTarget)}>
                  <ArrowRight aria-hidden="true" size={15} />
                  Открыть цель ответа
                </button>
              </div>
            ) : source.reply_target_status === 'missing_in_snapshot' ? (
              <p className="cs-reply ov-note" role="status">
                Исходное сообщение ответа (ID {source.reply_target_external_id}) отсутствует в
                выбранном снимке.
              </p>
            ) : null}

            <article className="cs-anchor" aria-label="Закреплённое сообщение">
              <div className="cs-anchor-by">
                <span className="vw-av" aria-hidden="true">
                  {anchor.sender_initials}
                </span>
                <Byline turn={anchor} />
              </div>
              {anchor.text.trim() ? (
                <>
                  <AnchorText text={anchor.text} span={source.selected_span} />
                  <MessageAttachments items={anchor.attachments} />
                </>
              ) : (
                <MessageWords text="" attachments={anchor.attachments} />
              )}
              {onPinEvidence ? (
                <button
                  type="button"
                  className="vw-btn primary"
                  onClick={() =>
                    onPinEvidence({
                      corpus_id: source.corpus_id,
                      snapshot_id: source.snapshot_id,
                      message_id: anchor.message_id,
                      revision_id: anchor.revision_id,
                      sender_name: anchor.sender_name,
                      sent_at: anchor.sent_at,
                      excerpt: anchor.text.slice(0, 260),
                      role: 'support',
                      rationale: '',
                    })
                  }
                >
                  <Bookmark aria-hidden="true" size={16} /> В доказательства
                </button>
              ) : null}
            </article>
          </div>

          <dl className="ov-dl">
            <dt>Ревизия</dt>
            <dd>
              № {anchor.revision_number}, <code>{anchor.revision_id.slice(0, 8)}</code>
            </dd>
            <dt>Снимок</dt>
            <dd>
              <code>{source.snapshot_id.slice(0, 8)}</code>
            </dd>
            <dt>SHA-256</dt>
            <dd>
              <code>{anchor.text_hash.slice(0, 12)}…</code>
            </dd>
            {source.selected_span ? (
              <>
                <dt>Фрагмент</dt>
                <dd>
                  {source.selected_span.verified
                    ? `Фрагмент и SHA-256 подтверждены сервером [${source.selected_span.start_codepoint}..${source.selected_span.end_codepoint}], hash `
                    : `Координаты фрагмента проверены сервером [${source.selected_span.start_codepoint}..${source.selected_span.end_codepoint}] (хэш не передан), hash `}
                  <code>{source.selected_span.exact_text_hash.slice(0, 12)}…</code>
                </dd>
              </>
            ) : null}
            <dt>Экспорт</dt>
            <dd>
              {source.provenance.source_artifact_name
                ? `${source.provenance.source_artifact_name}, беседа`
                : 'Беседа'}{' '}
              «{source.conversation_title}» (
              {PLATFORMS[source.conversation_platform] ?? source.conversation_platform})
            </dd>
            <dt>Хранение</dt>
            <dd>
              {source.provenance.normalization_applied === 'NFC + LF line endings'
                ? 'Unicode NFC, переводы строк LF'
                : source.provenance.normalization_applied}
            </dd>
          </dl>

          <Neighbors
            title="Что было дальше"
            turns={source.neighbors_after}
            onSelect={onSelectTurn}
          />
          <Neighbors
            title="Что было раньше"
            turns={source.neighbors_before.filter(
              (turn) => turn.message_id !== replyTarget?.message_id,
            )}
            onSelect={onSelectTurn}
          />

          {source.proposed_links.length > 0 ? (
            <section className="cs-turns" aria-label="Предложенные связи">
              <h3>Предложенные связи: {source.proposed_links.length}</h3>
              <p className="ov-note">
                Их предложила программа. Ответы из самого экспорта показаны выше.
              </p>
              {reviewError ? (
                <div className="search-banner error" role="alert">
                  Не удалось сохранить решение проверки: {reviewError}
                </div>
              ) : null}
              {source.proposed_links.map((link) => {
                const canReview = Boolean(
                  link.annotation_id &&
                    link.reviewable !== false &&
                    link.review_scope !== 'shared_candidate_set',
                )
                const mutationScope = {
                  corpusId: source.corpus_id,
                  snapshotId: source.snapshot_id,
                  messageId: source.anchor.message_id,
                }
                return (
                  <div className="cs-turn cs-link" key={link.relation_id}>
                    <span className="vw-by">
                      <b>
                        {link.relation_type === 'RESPONDS_TO'
                          ? 'Возможный ответ'
                          : valueRu('discourse_relation', { label: link.relation_type })}
                      </b>
                      <span className="vw-chip">
                        {reviewStatusLabels[link.status] ?? link.status}
                      </span>
                      <code>{link.scoring_method}</code>
                    </span>
                    <Byline turn={link.target} />
                    <MessageWords text={link.target.text} attachments={link.target.attachments} />
                    {canReview ? (
                      <div className="vw-acts">
                        {REVIEW_ACTIONS.map(([decision, label]) => (
                          <button
                            key={decision}
                            type="button"
                            className="vw-btn sm"
                            disabled={reviewMutation.isPending}
                            onClick={() =>
                              reviewMutation.mutate({
                                annotationId: link.annotation_id!,
                                decision,
                                scope: mutationScope,
                              })
                            }
                          >
                            {label}
                          </button>
                        ))}
                      </div>
                    ) : link.review_scope === 'shared_candidate_set' ? (
                      <p className="ov-note">общий набор кандидатов, проверка в «Графе диалога»</p>
                    ) : null}
                    {link.reviews.length > 0 ? (
                      <p className="ov-note">
                        История проверок:{' '}
                        {link.reviews
                          .map(
                            (rev) =>
                              `${reviewStatusLabels[rev.decision] ?? rev.decision} (${rev.reviewer})`,
                          )
                          .join(' → ')}
                      </p>
                    ) : null}
                  </div>
                )
              })}
            </section>
          ) : null}
        </>
      ) : null}
    </section>
  )
}
