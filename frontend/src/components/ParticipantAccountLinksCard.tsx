import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link2, Plus, Unlink, Users, X } from 'lucide-react'
import { useState } from 'react'

import {
  createParticipantAccountLink,
  fetchParticipantAccountLinks,
  revokeParticipantAccountLink,
} from '../api/client'
import type { ParticipantAccountLinkRelationKind } from '../api/types'

type ParticipantAccountLinksCardProps = {
  corpusId: string
  participantId: string
  snapshotId?: string
  onSelectParticipant: (participantId: string) => void
}

function fmtInt(value: number): string {
  return value.toLocaleString('ru-RU')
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
  const [showRevokedHistory, setShowRevokedHistory] = useState(false)

  const formOpen = formOpenScope === scopeKey

  const linksQuery = useQuery({
    queryKey: ['participant-account-links', corpusId, participantId, snapshotId ?? 'latest'],
    queryFn: ({ signal }) =>
      fetchParticipantAccountLinks(corpusId, participantId, snapshotId, signal),
    enabled: Boolean(corpusId && participantId),
  })

  const createMutation = useMutation({
    mutationFn: () =>
      createParticipantAccountLink(corpusId, {
        participant_a_id: participantId,
        participant_b_id: targetId,
        relation_kind: relationKind,
        reason: reason.trim(),
        snapshot_id: snapshotId ?? null,
      }),
    onSuccess: () => {
      setTargetId('')
      setReason('')
      setSearchFilter('')
      setFormOpenScope(null)
      void queryClient.invalidateQueries({ queryKey: ['participant-account-links', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['relationship-pair', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] })
    },
  })

  const revokeMutation = useMutation({
    mutationFn: ({ linkId, revokeWhy }: { linkId: string; revokeWhy: string }) =>
      revokeParticipantAccountLink(corpusId, linkId, {
        reason: revokeWhy.trim(),
        snapshot_id: snapshotId ?? null,
      }),
    onSuccess: () => {
      setRevokingLinkId(null)
      setRevokeReason('')
      void queryClient.invalidateQueries({ queryKey: ['participant-account-links', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['relationship-pair', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] })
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

  return (
    <section
      className="account-links-card"
      aria-label="Связанные аккаунты одного пользователя"
    >
      <div className="account-links-head">
        <div className="account-links-title">
          <Users aria-hidden="true" size={15} />
          <strong>Связанные аккаунты (один человек · без слияния сообщений)</strong>
          {data.cluster_accounts.length > 1 ? (
            <span className="atlas-pill">
              {data.cluster_accounts.length} акк. · суммарно{' '}
              {fmtInt(data.cluster_total_messages)} сообщ.
              {data.confirmed_cluster_total_messages !== data.cluster_total_messages
                ? ` (подтверждённых: ${fmtInt(data.confirmed_cluster_total_messages)})`
                : ''}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className="secondary-small"
          onClick={() => {
            createMutation.reset()
            setFormOpenScope((prev) => (prev === scopeKey ? null : scopeKey))
          }}
        >
          {formOpen ? (
            <>
              <X aria-hidden="true" size={12} /> Скрыть форму
            </>
          ) : (
            <>
              <Plus aria-hidden="true" size={12} /> Отметить связанный аккаунт
            </>
          )}
        </button>
      </div>

      {data.links.length === 0 && !formOpen ? (
        <p className="muted-note account-links-empty">
          Связанных аккаунтов не отмечено. Если участник пишет с нескольких аккаунтов, отметьте
          связь здесь — исходные сообщения останутся раздельными и связь всегда можно снять.
        </p>
      ) : null}

      {data.links.length > 0 ? (
        <ul className="account-links-list">
          {data.links.map((link) => {
            const isConfirmed = link.relation_kind === 'same_person_confirmed'
            const isRevoking = revokingLinkId === link.id
            return (
              <li key={link.id} className="account-link-row">
                <div className="account-link-main">
                  <div className="account-link-identity">
                    <button
                      type="button"
                      className="table-name-link"
                      onClick={() => {
                        if (link.other_participant_id) {
                          onSelectParticipant(link.other_participant_id)
                        }
                      }}
                    >
                      {link.other_display_name ?? link.other_participant_id}
                    </button>
                    <span className="muted-note">
                      ({fmtInt(link.other_message_count ?? 0)} сообщ.)
                    </span>
                    <span
                      className={
                        isConfirmed
                          ? 'account-link-badge confirmed'
                          : 'account-link-badge suspected'
                      }
                    >
                      <Link2 aria-hidden="true" size={11} />{' '}
                      {isConfirmed
                        ? 'Подтверждено: один человек'
                        : 'Гипотеза: возможный твинк'}
                    </span>
                  </div>
                  <p className="muted-note account-link-reason">
                    Основание: {link.reason}
                    {link.created_at ? ` · ${link.created_at.slice(0, 10)}` : ''}
                  </p>
                </div>

                {!isRevoking ? (
                  <button
                    type="button"
                    className="secondary-small"
                    onClick={() => {
                      revokeMutation.reset()
                      setRevokingLinkId(link.id)
                      setRevokeReason('')
                    }}
                  >
                    <Unlink aria-hidden="true" size={12} /> Снять связь
                  </button>
                ) : null}

                {isRevoking ? (
                  <form
                    className="account-link-revoke-form"
                    onSubmit={(e) => {
                      e.preventDefault()
                      if (revokeReason.trim()) {
                        revokeMutation.mutate({ linkId: link.id, revokeWhy: revokeReason })
                      }
                    }}
                  >
                    <input
                      type="text"
                      aria-label="Причина снятия связи"
                      placeholder="Причина снятия связи (останется в истории)…"
                      value={revokeReason}
                      onChange={(e) => setRevokeReason(e.target.value)}
                      disabled={revokeMutation.isPending}
                    />
                    <button
                      type="submit"
                      className="secondary-small"
                      disabled={!revokeReason.trim() || revokeMutation.isPending}
                    >
                      Подтвердить снятие
                    </button>
                    <button
                      type="button"
                      className="secondary-small"
                      onClick={() => {
                        setRevokingLinkId(null)
                        setRevokeReason('')
                      }}
                    >
                      Отмена
                    </button>
                    {revokeMutation.isError ? (
                      <div className="search-banner error" role="alert">
                        {revokeMutation.error instanceof Error
                          ? revokeMutation.error.message
                          : String(revokeMutation.error)}
                      </div>
                    ) : null}
                  </form>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}

      {transitiveOnlyAccounts.length > 0 ? (
        <div className="account-links-transitive">
          <span className="muted-note">Также в этой связке через другие аккаунты:</span>
          {transitiveOnlyAccounts.map((acc) => (
            <button
              key={acc.id}
              type="button"
              className="chip-jump-btn"
              onClick={() => onSelectParticipant(acc.id)}
            >
              {acc.display_name} ({fmtInt(acc.snapshot_message_count)})
            </button>
          ))}
        </div>
      ) : null}

      {formOpen ? (
        <form
          className="account-link-create-form"
          aria-label="Отметить связанный аккаунт"
          onSubmit={(e) => {
            e.preventDefault()
            if (canCreate) createMutation.mutate()
          }}
        >
          <label className="unresolved-field">
            <span>Фильтр по имени</span>
            <input
              type="text"
              aria-label="Поиск аккаунта для связи"
              placeholder="Начните вводить имя…"
              value={searchFilter}
              onChange={(e) => setSearchFilter(e.target.value)}
              disabled={createMutation.isPending}
            />
          </label>
          <label className="unresolved-field">
            <span>Второй аккаунт ({filteredOptions.length})</span>
            <select
              aria-label="Выберите связанный аккаунт"
              value={effectiveTargetId}
              onChange={(e) => setTargetId(e.target.value)}
              disabled={createMutation.isPending}
            >
              <option value="">Выберите аккаунт…</option>
              {filteredOptions.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name} ({fmtInt(p.snapshot_message_count)} сообщ.)
                </option>
              ))}
            </select>
          </label>
          <label className="unresolved-field">
            <span>Уровень уверенности</span>
            <select
              aria-label="Уровень уверенности связи аккаунтов"
              value={relationKind}
              onChange={(e) =>
                setRelationKind(e.target.value as ParticipantAccountLinkRelationKind)
              }
              disabled={createMutation.isPending}
            >
              <option value="same_person_confirmed">Подтверждено: один и тот же человек</option>
              <option value="same_person_suspected">Гипотеза: возможный второй аккаунт</option>
            </select>
          </label>
          <label className="unresolved-field unresolved-field-reason">
            <span>Обоснование</span>
            <input
              type="text"
              aria-label="Обоснование связи аккаунтов"
              placeholder="Напр.: участник сам написал о смене аккаунта"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              disabled={createMutation.isPending}
            />
          </label>
          <button type="submit" className="primary-btn" disabled={!canCreate}>
            <Link2 aria-hidden="true" size={14} />{' '}
            {createMutation.isPending ? 'Сохранение…' : 'Сохранить связь'}
          </button>
          {createMutation.isError ? (
            <div className="search-banner error unresolved-form-error" role="alert">
              {createMutation.error instanceof Error
                ? createMutation.error.message
                : String(createMutation.error)}
            </div>
          ) : null}
        </form>
      ) : null}

      {data.revoked_links.length > 0 ? (
        <div className="account-links-history">
          <button
            type="button"
            className="table-name-link"
            onClick={() => setShowRevokedHistory((prev) => !prev)}
          >
            {showRevokedHistory
              ? `Скрыть снятые связи (${data.revoked_links.length})`
              : `История снятых связей (${data.revoked_links.length})`}
          </button>
          {showRevokedHistory ? (
            <ul className="account-links-revoked-list">
              {data.revoked_links.map((item) => (
                <li key={item.id} className="muted-note">
                  <strong>{item.other_display_name ?? item.other_participant_id}</strong> — снято
                  {item.revoked_at ? ` ${item.revoked_at.slice(0, 10)}` : ''}: {item.revoked_reason}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
