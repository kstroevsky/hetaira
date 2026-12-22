import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, BookmarkPlus, Check, Copy, Link2, Paperclip, Reply, X } from 'lucide-react'
import { useEffect, useState } from 'react'

import { reviewManualAnnotation } from '../api/client'
import type {
  EvidenceBasketItem,
  MessageAttachmentSummary,
  ScopedSource,
  ScopedSourceSpan,
  ScopedSourceTurn,
} from '../api/types'
import { type SourceDeepLink, buildSourceDeepLinkHref } from '../sourceLinkState'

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

const dateTimeFormatter = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

const reviewStatusLabels: Record<string, string> = {
  provisional: 'Предварительно',
  confirmed: 'Подтверждено',
  disputed: 'Оспорено',
  rejected: 'Отклонено',
}

function AttachmentBadges({ attachments }: { attachments?: MessageAttachmentSummary[] }) {
  if (!attachments || attachments.length === 0) return null
  return (
    <div className="attachment-pill-row">
      {attachments.map((att, idx) => (
        <span
          key={`${att.label}:${idx}`}
          className={att.included ? 'attachment-pill' : 'attachment-pill missing'}
        >
          <Paperclip aria-hidden="true" size={11} />
          {att.label}
        </span>
      ))}
    </div>
  )
}

function TurnBodyContent({
  text,
  attachments,
  span,
}: {
  text: string
  attachments?: MessageAttachmentSummary[]
  span?: ScopedSourceSpan | null
}) {
  const hasText = text.trim().length > 0
  return (
    <>
      {hasText ? (
        span ? (
          <SpanHighlightedText text={text} span={span} />
        ) : (
          <p className="source-turn-text">{text}</p>
        )
      ) : !attachments || attachments.length === 0 ? (
        <p className="source-turn-text empty-media-note">(сообщение без текста)</p>
      ) : null}
      <AttachmentBadges attachments={attachments} />
    </>
  )
}

function SpanHighlightedText({
  text,
  span,
}: {
  text: string
  span: ScopedSourceSpan | null
}) {
  if (
    !span ||
    span.start_utf16 < 0 ||
    span.end_utf16 <= span.start_utf16 ||
    span.end_utf16 > text.length
  ) {
    return <p className="source-turn-text">{text}</p>
  }
  return (
    <p className="source-turn-text">
      {text.slice(0, span.start_utf16)}
      <mark className="source-span-mark">{text.slice(span.start_utf16, span.end_utf16)}</mark>
      {text.slice(span.end_utf16)}
    </p>
  )
}

function TurnIdentityChip({ status }: { status: ScopedSourceTurn['sender_identity_status'] }) {
  if (status === 'unresolved') {
    return <span className="identity-chip unresolved">неустановленный отправитель</span>
  }
  if (status === 'service') {
    return <span className="identity-chip service">система</span>
  }
  return null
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
      await queryClient.invalidateQueries({
        queryKey: [
          'scoped-source',
          variables.scope.corpusId,
          variables.scope.snapshotId,
          variables.scope.messageId,
        ],
      })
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

  return (
    <section className="source-context-reader" aria-label="Точный источник и контекст">
      <div className="source-reader-header">
        <div className="source-reader-title">
          <button className="secondary-small" type="button" onClick={onClose}>
            <ArrowLeft aria-hidden="true" /> {returnLabel}
          </button>
          <strong>Точный источник</strong>
          <span className="revision-chip">
            снимок {(source?.snapshot_id ?? activeLink.snapshotId).slice(0, 8)}
          </span>
          {source ? (
            <span className="revision-chip">
              rev {source.anchor.revision_id.slice(0, 8)} (#{source.anchor.revision_number})
            </span>
          ) : null}
        </div>
        <button
          className="secondary-small"
          type="button"
          onClick={handleCopyDeepLink}
          disabled={!canCopyDeepLink}
          aria-label="Скопировать точную ссылку"
        >
          {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
          {copied ? 'Ссылка скопирована' : 'Точная ссылка'}
        </button>
      </div>

      {loading && !activeLink.invalidSpanReason ? (
        <div className="search-banner info" role="status">
          Загружаем закреплённую ревизию и контекст…
        </div>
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

      {source && !activeLink.invalidSpanReason ? (
        <>
          {!source.is_latest_snapshot || source.newer_revision_exists ? (
            <div className="search-banner partial" role="status">
              <span>
                Открыт исторический снимок <code>{source.snapshot_id.slice(0, 8)}</code>
                {source.newer_revision_exists
                  ? ' · после этого снимка сообщение редактировалось, но показан исходный текст закреплённой ревизии.'
                  : ' · в корпусе доступен более новый снимок.'}
              </span>
            </div>
          ) : null}

          <div className="source-provenance-strip">
            <span>
              Беседа: <strong>{source.conversation_title}</strong> ({source.conversation_platform})
            </span>
            <span>
              Нормализация хранения: {source.provenance.normalization_applied}
              {source.provenance.source_artifact_name
                ? ` · экспорт ${source.provenance.source_artifact_name}`
                : ''}
            </span>
          </div>

          {source.reply_target_status === 'resolved_in_snapshot' && source.reply_target ? (
            <div className="source-reply-box" aria-label="Исходное сообщение ответа">
              <div className="source-reply-label">
                <Reply aria-hidden="true" />
                <span>Ответ на сообщение в этом же снимке</span>
                <button
                  className="link-inline"
                  type="button"
                  onClick={() => onSelectTurn(source.reply_target!)}
                >
                  Открыть цель ответа
                </button>
              </div>
              <div className="source-reply-meta">
                <strong>{source.reply_target.sender_name}</strong>
                <TurnIdentityChip status={source.reply_target.sender_identity_status} />
                <time>{dateTimeFormatter.format(new Date(source.reply_target.sent_at))}</time>
                <span className="revision-chip">
                  rev {source.reply_target.revision_id.slice(0, 8)}
                </span>
              </div>
              <TurnBodyContent
                text={source.reply_target.text}
                attachments={source.reply_target.attachments}
              />
            </div>
          ) : source.reply_target_status === 'missing_in_snapshot' ? (
            <div className="search-banner info" role="status">
              Исходное сообщение ответа (ID {source.reply_target_external_id}) отсутствует в
              выбранном снимке.
            </div>
          ) : null}

          <div className="source-turns-list" aria-label="Соседние реплики в снимке">
            {source.neighbors_before.map((turn) => (
              <button
                type="button"
                className="source-turn-row neighbor"
                key={`${turn.message_id}:${turn.revision_id}`}
                onClick={() => onSelectTurn(turn)}
              >
                <div className="source-turn-meta">
                  <strong>{turn.sender_name}</strong>
                  <TurnIdentityChip status={turn.sender_identity_status} />
                  <time>{dateTimeFormatter.format(new Date(turn.sent_at))}</time>
                </div>
                <TurnBodyContent text={turn.text} attachments={turn.attachments} />
              </button>
            ))}

            <article className="source-turn-row anchor" aria-label="Закреплённое сообщение">
              <div className="source-turn-meta">
                <strong>{source.anchor.sender_name}</strong>
                <TurnIdentityChip status={source.anchor.sender_identity_status} />
                <time>{dateTimeFormatter.format(new Date(source.anchor.sent_at))}</time>
                <span className="exact-chip">якорь</span>
                <span className="revision-chip">
                  SHA-256 {source.anchor.text_hash.slice(0, 10)}…
                </span>
                {onPinEvidence ? (
                  <button
                    type="button"
                    className="pin-evidence-btn"
                    onClick={() =>
                      onPinEvidence({
                        corpus_id: source.corpus_id,
                        snapshot_id: source.snapshot_id,
                        message_id: source.anchor.message_id,
                        revision_id: source.anchor.revision_id,
                        sender_name: source.anchor.sender_name,
                        sent_at: source.anchor.sent_at,
                        excerpt: source.anchor.text.slice(0, 260),
                        role: 'support',
                        rationale: '',
                      })
                    }
                  >
                    <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
                  </button>
                ) : null}
              </div>
              <TurnBodyContent
                text={source.anchor.text}
                attachments={source.anchor.attachments}
                span={source.selected_span}
              />
              {source.selected_span ? (
                <div className="source-span-verified">
                  {source.selected_span.verified
                    ? `Фрагмент и SHA-256 подтверждены сервером [${source.selected_span.start_codepoint}..${source.selected_span.end_codepoint}] · hash `
                    : `Координаты фрагмента проверены сервером [${source.selected_span.start_codepoint}..${source.selected_span.end_codepoint}] (хэш не передан) · hash `}
                  <code>{source.selected_span.exact_text_hash.slice(0, 12)}…</code>
                </div>
              ) : null}
            </article>

            {source.neighbors_after.map((turn) => (
              <button
                type="button"
                className="source-turn-row neighbor"
                key={`${turn.message_id}:${turn.revision_id}`}
                onClick={() => onSelectTurn(turn)}
              >
                <div className="source-turn-meta">
                  <strong>{turn.sender_name}</strong>
                  <TurnIdentityChip status={turn.sender_identity_status} />
                  <time>{dateTimeFormatter.format(new Date(turn.sent_at))}</time>
                </div>
                <TurnBodyContent text={turn.text} attachments={turn.attachments} />
              </button>
            ))}
          </div>

          {source.proposed_links.length > 0 ? (
            <div className="source-proposed-links" aria-label="Предложенные связи">
              <div className="source-reply-label">
                <Link2 aria-hidden="true" />
                <span>Предложенные связи (отдельно от исходных ответов)</span>
              </div>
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
                  <div className="proposed-link-card" key={link.relation_id}>
                    <div className="proposed-link-head">
                      <span>
                        {link.relation_type} · {link.scoring_method} ·{' '}
                        <strong>{reviewStatusLabels[link.status] ?? link.status}</strong>
                      </span>
                      {canReview ? (
                        <div className="proposed-link-actions">
                          <button
                            type="button"
                            className="secondary-small"
                            disabled={reviewMutation.isPending}
                            onClick={() =>
                              reviewMutation.mutate({
                                annotationId: link.annotation_id!,
                                decision: 'confirmed',
                                scope: mutationScope,
                              })
                            }
                          >
                            Подтвердить
                          </button>
                          <button
                            type="button"
                            className="secondary-small"
                            disabled={reviewMutation.isPending}
                            onClick={() =>
                              reviewMutation.mutate({
                                annotationId: link.annotation_id!,
                                decision: 'disputed',
                                scope: mutationScope,
                              })
                            }
                          >
                            Оспорить
                          </button>
                          <button
                            type="button"
                            className="secondary-small"
                            disabled={reviewMutation.isPending}
                            onClick={() =>
                              reviewMutation.mutate({
                                annotationId: link.annotation_id!,
                                decision: 'rejected',
                                scope: mutationScope,
                              })
                            }
                          >
                            <X aria-hidden="true" /> Отклонить
                          </button>
                        </div>
                      ) : link.review_scope === 'shared_candidate_set' ? (
                        <span className="revision-chip">
                          общий набор кандидатов · проверка в «Графе диалога»
                        </span>
                      ) : null}
                    </div>
                    <p className="source-turn-text">
                      Цель: <strong>{link.target.sender_name}</strong> — {link.target.text}
                    </p>
                    {link.reviews.length > 0 ? (
                      <div className="proposed-link-history">
                        История проверок:{' '}
                        {link.reviews
                          .map(
                            (rev) =>
                              `${reviewStatusLabels[rev.decision] ?? rev.decision} (${rev.reviewer})`,
                          )
                          .join(' → ')}
                      </div>
                    ) : null}
                  </div>
                )
              })}
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  )
}
