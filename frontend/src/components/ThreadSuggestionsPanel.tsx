import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, ExternalLink, Sparkles } from 'lucide-react'
import { useState } from 'react'

import { createContinuingThread, fetchThreadSuggestions } from '../api/client'
import type { ThreadSuggestion, ThreadSuggestionsResponse } from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { EpistemicMark } from './ui/EpistemicMarks'

type ThreadSuggestionsPanelProps = {
  corpusId: string
  snapshotId?: string
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onThreadCreated: (threadKey: string) => void
}

export function ThreadSuggestionsPanel({
  corpusId,
  snapshotId,
  onOpenSourceAnchor,
  onThreadCreated,
}: ThreadSuggestionsPanelProps) {
  const queryClient = useQueryClient()
  const [data, setData] = useState<ThreadSuggestionsResponse | null>(null)
  const [titlesById, setTitlesById] = useState<Record<string, string>>({})
  const [promotedIds, setPromotedIds] = useState<Set<string>>(() => new Set())
  const [promoteError, setPromoteError] = useState<string | null>(null)

  const discoverMutation = useMutation({
    mutationFn: () => fetchThreadSuggestions(corpusId, snapshotId, 8),
    onSuccess: (res) => {
      setData(res)
      setPromoteError(null)
    },
  })

  const promoteMutation = useMutation({
    mutationFn: async (sug: ThreadSuggestion) => {
      const title = (titlesById[sug.suggestion_id] ?? sug.suggested_title).trim() || sug.suggested_title
      const threadKey = `suggested-${sug.suggestion_id}`
      const fullMembers =
        sug.member_refs && sug.member_refs.length > 0 ? sug.member_refs : sug.sample_members
      return createContinuingThread(corpusId, {
        snapshot_id: data!.snapshot_id,
        thread_key: threadKey,
        title,
        topic_summary: `Подтверждено вручную из локального кластера (${fullMembers.length} из ${sug.message_count} реплик, ключевые леммы: ${sug.keywords.join(', ')})`,
        debate_category: sug.suggested_category,
        memberships: fullMembers.map((m, idx) => ({
          message_id: m.message_id,
          revision_id: m.revision_id,
          episode_index: idx + 1,
          transition_kind: m.suggested_transition_kind,
          membership_status: 'primary',
        })),
      })
    },
    onSuccess: async (created, sug) => {
      setPromoteError(null)
      setPromotedIds((prev) => new Set(prev).add(sug.suggestion_id))
      await queryClient.invalidateQueries({ queryKey: ['continuing-threads', corpusId] })
      onThreadCreated(created.thread_key)
    },
    onError: (err) => {
      setPromoteError(err instanceof Error ? err.message : String(err))
    },
  })

  return (
    <section
      className="thread-suggestions-card hx-fig hx-dashed"
      aria-label="Кандидаты сквозных веток (локальный NLP)"
    >
      <div className="thread-suggestions-head">
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginBottom: '4px' }}>
            <strong>
              <Sparkles aria-hidden="true" size={14} /> Предложенные ветки (локальный NLP · на
              проверку)
            </strong>
            <EpistemicMark kind="dashed" showLabel={true} label="Не подтверждено" />
          </div>
          <p className="muted-note">
            Поиск многосторонних цепочек ответов по русским леммам (LOCAL ONLY). Ветки не создаются
            автоматически — подтвердите нужные вручную.
          </p>
        </div>
        <button
          type="button"
          className="secondary-btn"
          disabled={discoverMutation.isPending}
          onClick={() => discoverMutation.mutate()}
        >
          <Sparkles aria-hidden="true" size={13} />{' '}
          {discoverMutation.isPending
            ? 'Анализ цепочек…'
            : data
              ? 'Обновить кандидатов'
              : 'Найти кандидатов'}
        </button>
      </div>

      {discoverMutation.isError ? (
        <div className="search-banner error" role="alert">
          {discoverMutation.error instanceof Error
            ? discoverMutation.error.message
            : String(discoverMutation.error)}
        </div>
      ) : null}

      {promoteError ? (
        <div className="search-banner error" role="alert">
          Не удалось создать ветку: {promoteError}
        </div>
      ) : null}

      {data && data.suggestions.length === 0 ? (
        <p className="muted-note">
          Новых многосторонних цепочек (≥4 содержательных реплик от ≥2 участников) не найдено.
        </p>
      ) : null}

      {data && data.suggestions.length > 0 ? (
        <div className="thread-suggestions-list">
          {data.suggestions.map((sug) => {
            const isPromoted = promotedIds.has(sug.suggestion_id)
            const currentTitle = titlesById[sug.suggestion_id] ?? sug.suggested_title
            return (
              <article key={sug.suggestion_id} className="thread-suggestion-item">
                <div className="thread-suggestion-top">
                  <input
                    type="text"
                    className="thread-suggestion-title-input"
                    aria-label="Название предлагаемой ветки"
                    value={currentTitle}
                    disabled={isPromoted || promoteMutation.isPending}
                    onChange={(e) =>
                      setTitlesById((prev) => ({
                        ...prev,
                        [sug.suggestion_id]: e.target.value,
                      }))
                    }
                  />
                  <button
                    type="button"
                    className={isPromoted ? 'secondary-small' : 'primary-btn'}
                    disabled={isPromoted || promoteMutation.isPending}
                    onClick={() => promoteMutation.mutate(sug)}
                  >
                    <Check aria-hidden="true" size={13} />{' '}
                    {isPromoted ? 'Ветка создана' : 'Принять как ветку'}
                  </button>
                </div>
                <div className="thread-suggestion-meta">
                  <span className="atlas-pill">{sug.message_count} реплик</span>
                  <span className="atlas-pill">{sug.distinct_participants} участников</span>
                  <span className="muted-note">
                    {sug.first_sent_at.slice(0, 10)} .. {sug.last_sent_at.slice(0, 10)} (
                    {sug.span_hours} ч)
                  </span>
                  {sug.keywords.length > 0 ? (
                    <span className="muted-note">леммы: {sug.keywords.join(', ')}</span>
                  ) : null}
                  {sug.message_count > Math.min(4, sug.sample_members.length) ? (
                    <span className="muted-note">
                      показаны {Math.min(4, sug.sample_members.length)} примера из{' '}
                      {sug.message_count} · при принятии будут включены{' '}
                      {sug.member_refs && sug.member_refs.length > 0
                        ? sug.members_truncated
                          ? `первые ${sug.member_refs.length} реплик`
                          : `все ${sug.member_refs.length} реплик`
                        : `${sug.sample_members.length} реплик`}
                    </span>
                  ) : null}
                </div>
                <ul className="unresolved-samples-list">
                  {sug.sample_members.slice(0, 4).map((m) => (
                    <li key={m.message_id} className="unresolved-sample-item">
                      <div className="unresolved-sample-body">
                        <span className="muted-note">
                          <strong>{m.sender_name}</strong> ·{' '}
                          {m.sent_at.slice(0, 16).replace('T', ' ')}
                        </span>
                        <span>{m.excerpt}</span>
                      </div>
                      <button
                        type="button"
                        className="evidence-jump-btn"
                        onClick={() =>
                          onOpenSourceAnchor({
                            corpusId,
                            snapshotId: m.snapshot_id,
                            messageId: m.message_id,
                            revisionId: m.revision_id,
                          })
                        }
                      >
                        <ExternalLink aria-hidden="true" size={12} /> Источник
                      </button>
                    </li>
                  ))}
                </ul>
              </article>
            )
          })}
        </div>
      ) : null}
    </section>
  )
}
