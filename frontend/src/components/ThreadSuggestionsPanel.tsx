import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Search } from 'lucide-react'
import { useState } from 'react'

import { createContinuingThread, fetchThreadSuggestions } from '../api/client'
import { invalidateAfterThreadMutation } from '../api/queryOptions'
import type { ThreadSuggestion, ThreadSuggestionsResponse } from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { countRu, dateRu, dateTimeRu } from './ui/formatRu'
import { QuoteItem } from './ui/ReadingKit'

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
      await invalidateAfterThreadMutation(queryClient, corpusId)
      onThreadCreated(created.thread_key)
    },
    onError: (err) => {
      setPromoteError(err instanceof Error ? err.message : String(err))
    },
  })

  const repliesOf = (n: number) => countRu(n, 'реплика', 'реплики', 'реплик')

  return (
    <section className="ov-sec" aria-label="Кандидаты сквозных веток">
      <h2>Предложенные ветки</h2>
      <p className="ov-note">
        Программа ищет разговоры, где несколько человек отвечали друг другу об одном и том же. Поиск
        идёт на компьютере, где запущена Hetaira. Ветка появится, только если вы её примете.
      </p>
      <div className="vw-acts">
        <button
          type="button"
          className={data ? 'vw-btn' : 'vw-btn primary'}
          disabled={discoverMutation.isPending || promoteMutation.isPending}
          onClick={() => discoverMutation.mutate()}
        >
          <Search aria-hidden="true" size={16} />
          {discoverMutation.isPending ? 'Ищем…' : data ? 'Искать заново' : 'Найти ветки'}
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
        <p className="ov-note" role="status">
          Новых веток не нашлось. Нужны хотя бы четыре содержательные реплики от двух человек.
        </p>
      ) : null}

      {data?.suggestions.map((sug) => {
        const isPromoted = promotedIds.has(sug.suggestion_id)
        const samples = sug.sample_members.slice(0, 4)
        const included = sug.member_refs?.length || sug.sample_members.length
        return (
          <article key={sug.suggestion_id} className="vw-none vw-cand">
            <span className={`vw-chip ${isPromoted ? 'ok' : 'dash'}`}>
              {isPromoted ? 'Ветка создана' : 'Не подтверждено'}
            </span>
            <div className="vw-form">
              <label>
                Название ветки
                <input
                  type="text"
                  className="vw-in"
                  value={titlesById[sug.suggestion_id] ?? sug.suggested_title}
                  disabled={isPromoted || promoteMutation.isPending}
                  onChange={(e) =>
                    setTitlesById((prev) => ({ ...prev, [sug.suggestion_id]: e.target.value }))
                  }
                />
              </label>
            </div>
            <p className="ov-note">
              {repliesOf(sug.message_count)},{' '}
              {countRu(sug.distinct_participants, 'участник', 'участника', 'участников')}, с{' '}
              {dateRu(sug.first_sent_at)} по {dateRu(sug.last_sent_at)}.
              {sug.keywords.length > 0 ? ` Общие слова: ${sug.keywords.join(', ')}.` : ''}
            </p>
            <ul className="vw-quotes">
              {samples.map((m) => (
                <QuoteItem
                  key={m.message_id}
                  name={m.sender_name}
                  meta={dateTimeRu(m.sent_at)}
                  text={m.excerpt}
                  onOpen={() =>
                    onOpenSourceAnchor({
                      corpusId,
                      snapshotId: m.snapshot_id,
                      messageId: m.message_id,
                      revisionId: m.revision_id,
                    })
                  }
                />
              ))}
            </ul>
            <div className="vw-acts">
              <button
                type="button"
                className="vw-btn primary"
                disabled={isPromoted || promoteMutation.isPending}
                onClick={() => promoteMutation.mutate(sug)}
              >
                <Check aria-hidden="true" size={16} /> Принять как ветку
              </button>
              <span className="ov-note">
                {included < sug.message_count
                  ? `В ветку войдут ${included} из ${sug.message_count} реплик.`
                  : `В ветку войдут все реплики: ${included}.`}
              </span>
            </div>
          </article>
        )
      })}
    </section>
  )
}
