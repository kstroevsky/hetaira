import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link2, Plus, X } from 'lucide-react'
import { useState } from 'react'

import {
  createParticipantAccountLink,
  fetchParticipantAccountLinks,
  revokeParticipantAccountLink,
} from '../api/client'
import { invalidateAfterIdentityMutation } from '../api/queryOptions'
import type { ParticipantAccountLinkRelationKind } from '../api/types'
import { CollapsibleFold } from './ui/EpistemicMarks'
import { countRu, dateRu } from './ui/formatRu'

type ParticipantAccountLinksCardProps = {
  corpusId: string
  participantId: string
  snapshotId?: string
  onSelectParticipant: (participantId: string) => void
}

export function ParticipantAccountLinksCard({
  corpusId,
  participantId,
  snapshotId,
  onSelectParticipant,
}: ParticipantAccountLinksCardProps) {
  const queryClient = useQueryClient()
  const scopeKey = `${corpusId}:${participantId}:${snapshotId ?? 'latest'}`

  const [formOpenScope, setFormOpenScope] = useState<string | null>(null)
  const [searchFilter, setSearchFilter] = useState('')
  const [targetId, setTargetId] = useState('')
  const [relationKind, setRelationKind] =
    useState<ParticipantAccountLinkRelationKind>('same_person_confirmed')
  const [reason, setReason] = useState('')

  const [revokingLinkId, setRevokingLinkId] = useState<string | null>(null)
  const [revokeReason, setRevokeReason] = useState('')

  const formOpen = formOpenScope === scopeKey

  const linksQuery = useQuery({
    queryKey: ['participant-account-links', corpusId, participantId, snapshotId ?? 'latest'],
    queryFn: ({ signal }) =>
      fetchParticipantAccountLinks(corpusId, participantId, snapshotId, signal),
    enabled: Boolean(corpusId && participantId),
  })

  const createMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      participantId: string
      targetId: string
      relationKind: ParticipantAccountLinkRelationKind
      reason: string
      snapshotId?: string
    }) =>
      createParticipantAccountLink(vars.corpusId, {
        participant_a_id: vars.participantId,
        participant_b_id: vars.targetId,
        relation_kind: vars.relationKind,
        reason: vars.reason,
        snapshot_id: vars.snapshotId ?? null,
      }),
    onSuccess: (_res, vars) => {
      setTargetId('')
      setReason('')
      setSearchFilter('')
      setFormOpenScope(null)
      void invalidateAfterIdentityMutation(queryClient, vars.corpusId, vars.participantId)
      void queryClient.invalidateQueries({ queryKey: ['participant-identity', vars.targetId] })
    },
  })

  const revokeMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      participantId: string
      otherParticipantId?: string
      linkId: string
      revokeWhy: string
      snapshotId?: string
    }) =>
      revokeParticipantAccountLink(vars.corpusId, vars.linkId, {
        reason: vars.revokeWhy.trim(),
        snapshot_id: vars.snapshotId ?? null,
      }),
    onSuccess: (_res, vars) => {
      setRevokingLinkId(null)
      setRevokeReason('')
      void invalidateAfterIdentityMutation(queryClient, vars.corpusId, vars.participantId)
      if (vars.otherParticipantId) {
        void queryClient.invalidateQueries({
          queryKey: ['participant-identity', vars.otherParticipantId],
        })
      }
    },
  })

  const data = linksQuery.data
  if (!data) {
    return null
  }

  const trimmedQuery = searchFilter.trim().toLowerCase()
  const filteredOptions = trimmedQuery
    ? data.available_participants.filter((p) => p.display_name.toLowerCase().includes(trimmedQuery))
    : data.available_participants

  const effectiveTargetId = filteredOptions.some((p) => p.id === targetId) ? targetId : ''
  const canCreate = Boolean(effectiveTargetId && reason.trim().length > 0 && !createMutation.isPending)

  const otherClusterAccounts = data.cluster_accounts.filter((acc) => !acc.is_current)
  const directNeighborIds = new Set(data.links.map((l) => l.other_participant_id).filter(Boolean))
  const transitiveOnlyAccounts = otherClusterAccounts.filter(
    (acc) => !directNeighborIds.has(acc.id),
  )

  const repliesOf = (n: number) => countRu(n, 'реплика', 'реплики', 'реплик')
  const current = data.cluster_accounts.find((acc) => acc.is_current)
  const currentCount = current?.snapshot_message_count ?? data.participant_message_count
  const linked = data.links.length > 0
  const suspectedInTotal = data.confirmed_cluster_total_messages !== data.cluster_total_messages

  return (
    <section className="ov-sec vw-rule" aria-label="Связанные аккаунты одного пользователя">
      <div className="ov-sec-head">
        <h2>{linked ? 'Несколько аккаунтов, один человек' : 'Связанных аккаунтов нет'}</h2>
        <button
          type="button"
          className="vw-btn sm"
          aria-expanded={formOpen}
          disabled={createMutation.isPending}
          onClick={() => {
            createMutation.reset()
            setFormOpenScope((prev) => (prev === scopeKey ? null : scopeKey))
          }}
        >
          {formOpen ? <X aria-hidden="true" size={15} /> : <Plus aria-hidden="true" size={15} />}
          {formOpen ? 'Скрыть форму' : 'Отметить связанный аккаунт'}
        </button>
      </div>
      <p className="ov-note">
        {linked
          ? 'Связь хранится отдельно от сообщений. Её можно снять в любой момент.'
          : 'Если участник пишет с нескольких аккаунтов, отметьте связь здесь. Сообщения останутся раздельными.'}
      </p>

      {data.links.map((link) => {
        const confirmed = link.relation_kind === 'same_person_confirmed'
        const otherId = link.other_participant_id
        return (
          <div key={link.id} className="vw-box">
            <div>
              <span className={`vw-chip ${confirmed ? 'ok' : 'dash'}`}>
                {confirmed ? 'Подтверждено' : 'Гипотеза: возможно, один человек'}
              </span>
            </div>
            <div className={`vw-duo${confirmed ? '' : ' dash'}`}>
              <div>
                <b>{data.participant_display_name}</b>
                {repliesOf(currentCount)}
              </div>
              <span>связь без слияния</span>
              <div>
                {otherId ? (
                  <button
                    type="button"
                    className="vw-name"
                    onClick={() => onSelectParticipant(otherId)}
                  >
                    {link.other_display_name ?? otherId}
                  </button>
                ) : (
                  <b>{link.other_display_name ?? 'Аккаунт не найден'}</b>
                )}
                {link.other_message_count !== null ? repliesOf(link.other_message_count) : null}
              </div>
            </div>
            <dl className="ov-dl">
              <dt>Основание</dt>
              <dd>{link.reason}</dd>
              <dt>Записано</dt>
              <dd>{dateRu(link.created_at)}</dd>
            </dl>
            {revokingLinkId === link.id ? (
              <form
                className="vw-form"
                onSubmit={(e) => {
                  e.preventDefault()
                  if (revokeReason.trim()) {
                    revokeMutation.mutate({
                      corpusId,
                      participantId,
                      otherParticipantId: link.other_participant_id ?? undefined,
                      linkId: link.id,
                      revokeWhy: revokeReason,
                      snapshotId,
                    })
                  }
                }}
              >
                <label>
                  Причина снятия связи
                  <input
                    className="vw-in"
                    type="text"
                    value={revokeReason}
                    onChange={(e) => setRevokeReason(e.target.value)}
                    disabled={revokeMutation.isPending}
                  />
                </label>
                <div className="vw-acts">
                  <button
                    type="submit"
                    className="vw-btn sm danger"
                    disabled={!revokeReason.trim() || revokeMutation.isPending}
                  >
                    Подтвердить снятие
                  </button>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={revokeMutation.isPending}
                    onClick={() => {
                      setRevokingLinkId(null)
                      setRevokeReason('')
                    }}
                  >
                    Отмена
                  </button>
                </div>
                {revokeMutation.isError ? (
                  <div className="search-banner error" role="alert">
                    {revokeMutation.error instanceof Error
                      ? revokeMutation.error.message
                      : String(revokeMutation.error)}
                  </div>
                ) : null}
              </form>
            ) : (
              <div className="vw-acts">
                <button
                  type="button"
                  className="vw-btn sm danger"
                  disabled={revokeMutation.isPending}
                  onClick={() => {
                    revokeMutation.reset()
                    setRevokingLinkId(link.id)
                    setRevokeReason('')
                  }}
                >
                  Снять связь
                </button>
              </div>
            )}
          </div>
        )
      })}

      {data.cluster_accounts.length > 1 ? (
        <p className="ov-note">
          Вместе {countRu(data.cluster_accounts.length, 'аккаунт', 'аккаунта', 'аккаунтов')} и{' '}
          {repliesOf(data.cluster_total_messages)}
          {suspectedInTotal
            ? `, из них по подтверждённым связям ${repliesOf(data.confirmed_cluster_total_messages)}`
            : ''}
          . В таблицах и парах аккаунты считаются по отдельности.
        </p>
      ) : null}

      {transitiveOnlyAccounts.length > 0 ? (
        <div className="vw-links">
          <span className="ov-note">Связаны через другие аккаунты:</span>
          {transitiveOnlyAccounts.map((acc) => (
            <button
              key={acc.id}
              type="button"
              className="ov-link"
              onClick={() => onSelectParticipant(acc.id)}
            >
              {acc.display_name}, {repliesOf(acc.snapshot_message_count)}
            </button>
          ))}
        </div>
      ) : null}

      {formOpen ? (
        <form
          className="vw-box strong vw-form"
          aria-label="Новая связь аккаунтов"
          onSubmit={(e) => {
            e.preventDefault()
            if (canCreate) {
              createMutation.mutate({
                corpusId,
                participantId,
                targetId: effectiveTargetId,
                relationKind,
                reason: reason.trim(),
                snapshotId,
              })
            }
          }}
        >
          <h3>Новая связь</h3>
          <label>
            Найти аккаунт
            <input
              className="vw-in"
              type="text"
              placeholder="Начните вводить имя"
              value={searchFilter}
              onChange={(e) => setSearchFilter(e.target.value)}
              disabled={createMutation.isPending}
            />
          </label>
          <label>
            Второй аккаунт
            <select
              value={effectiveTargetId}
              onChange={(e) => setTargetId(e.target.value)}
              disabled={createMutation.isPending}
            >
              <option value="">
                {filteredOptions.length > 0 ? 'Выберите аккаунт' : 'Никого не нашли'}
              </option>
              {filteredOptions.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}, {repliesOf(p.snapshot_message_count)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Уверенность
            <select
              value={relationKind}
              onChange={(e) => setRelationKind(e.target.value as ParticipantAccountLinkRelationKind)}
              disabled={createMutation.isPending}
            >
              <option value="same_person_confirmed">Подтверждено: один человек</option>
              <option value="same_person_suspected">Гипотеза: возможно, один человек</option>
            </select>
          </label>
          <label>
            Обоснование
            <input
              className="vw-in"
              type="text"
              placeholder="Например: участник написал о смене аккаунта"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              disabled={createMutation.isPending}
            />
          </label>
          <div className="vw-acts">
            <button type="submit" className="vw-btn primary" disabled={!canCreate}>
              <Link2 aria-hidden="true" size={16} />
              {createMutation.isPending ? 'Сохраняем…' : 'Сохранить связь'}
            </button>
            {!canCreate && !createMutation.isPending ? (
              <span className="ov-note">Выберите аккаунт и укажите основание.</span>
            ) : null}
          </div>
          <p className="ov-note">
            После сохранения часть расчётов станет устаревшей. Сообщения не переписываются.
          </p>
          {createMutation.isError ? (
            <div className="search-banner error" role="alert">
              {createMutation.error instanceof Error
                ? createMutation.error.message
                : String(createMutation.error)}
            </div>
          ) : null}
        </form>
      ) : null}

      {data.revoked_links.length > 0 ? (
        <div className="ov-rows">
          <CollapsibleFold title={`Снятые связи: ${data.revoked_links.length}`}>
            <ul className="vw-rows">
              {data.revoked_links.map((item) => (
                <li key={item.id}>
                  <b>{item.other_display_name ?? item.other_participant_id}</b>
                  <p className="ov-note">
                    Связь снята {dateRu(item.revoked_at)}. {item.revoked_reason}
                  </p>
                </li>
              ))}
            </ul>
            <p className="ov-note">
              Запись сохраняется навсегда: так видно, что гипотезу уже проверяли.
            </p>
          </CollapsibleFold>
        </div>
      ) : null}
    </section>
  )
}
