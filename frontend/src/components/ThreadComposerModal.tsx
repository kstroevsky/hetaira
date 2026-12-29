import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Search, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import { createContinuingThread } from '../api/client'
import type {
  ContinuingThreadCreatePayload,
  ContinuingThreadDetail,
  ContinuingThreadLinkKind,
  ContinuingThreadSummary,
  ContinuingThreadTransitionKind,
  DebateCategory,
  EvidenceBasketItem,
  MessageItem,
} from '../api/types'
import { BasketHead, BasketQuote } from './dialogs/BasketQuote'
import { basketItemKey, basketItemName } from './dialogs/basketItem'
import { Dialog, Field } from './dialogs/Dialog'
import { Tabs } from './ui/Tabs'
import { ArchiveMatchRibbon } from './search/ArchiveMatchRibbon'
import { archiveTalks } from './search/archiveTalks'
import { countRu, excerptRu } from './ui/formatRu'

const DEBATE_CATEGORY_OPTIONS: Array<{ value: DebateCategory | ''; label: string }> = [
  { value: '', label: 'Без категории' },
  { value: 'fact', label: 'Факт' },
  { value: 'definition', label: 'Определение' },
  { value: 'evidence_standard', label: 'Стандарт доказательств' },
  { value: 'value', label: 'Ценность' },
  { value: 'practical_tradeoff', label: 'Практический компромисс' },
]

const TRANSITION_OPTIONS: Array<{ value: ContinuingThreadTransitionKind; label: string }> = [
  { value: 'first_observed', label: 'Первое наблюдаемое' },
  { value: 'formulation', label: 'Формулировка' },
  { value: 'objection', label: 'Возражение' },
  { value: 'distinction', label: 'Новое различение' },
  { value: 'qualification', label: 'Уточнение' },
  { value: 'revision', label: 'Пересмотр позиции' },
  { value: 'repetition', label: 'Повтор' },
  { value: 'reuse_without_endorsement', label: 'Повтор без одобрения' },
  { value: 'endorsement', label: 'Одобрение' },
  { value: 'unresolved_branch', label: 'Открытая ветка' },
  { value: 'context', label: 'Контекст' },
]

const LINK_KIND_OPTIONS: Array<{ value: ContinuingThreadLinkKind; label: string }> = [
  { value: 'cross_episode_continuation', label: 'Межэпизодное продолжение' },
  { value: 'explicit_reference', label: 'Явная ссылка' },
  { value: 'branch', label: 'Ответвление' },
  { value: 'competing_continuation', label: 'Конкурирующее продолжение' },
  { value: 'native_reply', label: 'Нативный ответ' },
]

type TurnDraft = {
  episode_index: number
  transition_kind: ContinuingThreadTransitionKind
  branch_label: string
  membership_status: 'primary' | 'plausible_alternative'
  attribution_note: string
}

type LinkDraft = {
  id: string
  source_message_id: string
  target_message_id: string
  link_kind: ContinuingThreadLinkKind
  evidence_rationale: string
}

type ThreadComposerModalProps = {
  open: boolean
  corpusId: string
  activeSnapshotId: string
  items: EvidenceBasketItem[]
  existingThreads: ContinuingThreadSummary[]
  onRemoveItem: (snapshotId: string, messageId: string, revisionId: string) => void
  onClearBasket: () => void
  onClose: () => void
  onCreatedThread: (created: ContinuingThreadDetail) => void
  /** The whole snapshot, for message numbers and the preview on the archive line. */
  messages?: MessageItem[]
  onFindEvidence?: () => void
}

function slugThreadKey(title: string): string {
  const base = title
    .toLowerCase()
    .replace(/[^a-z0-9а-яё]+/gi, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
  const suffix = Math.random().toString(36).slice(2, 8)
  return `thread-${base || 'idea'}-${suffix}`
}

export function ThreadComposerModal({
  open,
  corpusId,
  activeSnapshotId,
  items,
  existingThreads,
  onRemoveItem,
  onClearBasket,
  onClose,
  onCreatedThread,
  messages,
  onFindEvidence,
}: ThreadComposerModalProps) {
  const queryClient = useQueryClient()
  const mountedRef = useRef(true)
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId

  const [mode, setMode] = useState<'new' | 'version'>('new')
  const [selectedExistingKey, setSelectedExistingKey] = useState('')
  const [customThreadKey, setCustomThreadKey] = useState('')
  const [title, setTitle] = useState('')
  const [topicSummary, setTopicSummary] = useState('')
  const [debateCategory, setDebateCategory] = useState<DebateCategory | ''>('')
  const [turnDrafts, setTurnDrafts] = useState<Record<string, TurnDraft>>({})
  const [links, setLinks] = useState<LinkDraft[]>([])
  const [submitErrorState, setSubmitErrorState] = useState<{
    corpusId: string
    message: string
  } | null>(null)

  // Stable idempotency key per canonical draft signature so transient retries never create
  // duplicate versions of the exact same thread draft.
  const idempotencyRef = useRef<{ sig: string; key: string; threadKey: string }>({
    sig: '',
    key: '',
    threadKey: '',
  })

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    if (!open) {
      setSubmitErrorState(null)
    }
  }, [open])

  const scopedItems = useMemo(
    () => items.filter((item) => item.corpus_id === corpusId),
    [items, corpusId],
  )
  const distinctSnapshots = useMemo(
    () => Array.from(new Set(scopedItems.map((item) => item.snapshot_id))),
    [scopedItems],
  )
  const hasSnapshotConflict = distinctSnapshots.length > 1
  const targetSnapshotId = distinctSnapshots[0] ?? activeSnapshotId

  const hasDuplicateMessageIds = useMemo(() => {
    const ids = new Set(scopedItems.map((item) => item.message_id))
    return ids.size !== scopedItems.length
  }, [scopedItems])

  const validMessageIds = useMemo(
    () => new Set(scopedItems.map((item) => item.message_id)),
    [scopedItems],
  )

  const getTurnDraft = (item: EvidenceBasketItem, index: number): TurnDraft => {
    const existing = turnDrafts[basketItemKey(item)]
    if (existing) return existing
    return {
      episode_index: 1,
      transition_kind: index === 0 ? 'first_observed' : 'context',
      branch_label: 'main',
      membership_status: 'primary',
      attribution_note: item.rationale || '',
    }
  }

  const updateTurnDraft = (
    item: EvidenceBasketItem,
    index: number,
    patch: Partial<TurnDraft>,
  ) => {
    const key = basketItemKey(item)
    setTurnDrafts((prev) => ({
      ...prev,
      [key]: {
        ...(prev[key] ?? {
          episode_index: 1,
          transition_kind: index === 0 ? 'first_observed' : 'context',
          branch_label: 'main',
          membership_status: 'primary',
          attribution_note: item.rationale || '',
        }),
        ...patch,
      },
    }))
  }

  const effectiveMode: 'new' | 'version' =
    mode === 'version' && existingThreads.length > 0 ? 'version' : 'new'
  const effectiveExistingThread = useMemo(() => {
    if (effectiveMode !== 'version') return null
    return (
      existingThreads.find((t) => t.thread_key === selectedExistingKey) ??
      existingThreads[0] ??
      null
    )
  }, [effectiveMode, existingThreads, selectedExistingKey])

  // Active links filtered to those referencing turns currently in basket
  const activeLinks = useMemo(
    () =>
      links.filter(
        (lk) =>
          validMessageIds.has(lk.source_message_id) &&
          validMessageIds.has(lk.target_message_id),
      ),
    [links, validMessageIds],
  )

  const linkValidationError = useMemo(() => {
    const seen = new Set<string>()
    for (const lk of activeLinks) {
      if (lk.source_message_id === lk.target_message_id) {
        return 'Связь ветки должна соединять две разные реплики.'
      }
      const edgeKey = `${lk.source_message_id}::${lk.target_message_id}::${lk.link_kind}`
      if (seen.has(edgeKey)) {
        return 'Обнаружена дублирующаяся связь между теми же репликами и типом связи.'
      }
      seen.add(edgeKey)
    }
    return null
  }, [activeLinks])

  const createMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      payload: ContinuingThreadCreatePayload
    }) => {
      const created = await createContinuingThread(vars.corpusId, vars.payload)
      return { created, vars }
    },
    onSuccess: async ({ created, vars }) => {
      idempotencyRef.current = { sig: '', key: '', threadKey: '' }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['continuing-threads', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['idea-history', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['group-portrait', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['participant-portrait', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['relationship-pairs', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['live-claims', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', vars.corpusId] }),
      ])
      if (!mountedRef.current || activeCorpusRef.current !== vars.corpusId) {
        return
      }
      setSubmitErrorState(null)
      setMode('new')
      setSelectedExistingKey('')
      setTitle('')
      setCustomThreadKey('')
      setTopicSummary('')
      setDebateCategory('')
      setTurnDrafts({})
      setLinks([])
      onClearBasket()
      onClose()
      onCreatedThread(created)
    },
    onError: (err, vars) => {
      if (!mountedRef.current || activeCorpusRef.current !== vars.corpusId) {
        return
      }
      setSubmitErrorState({
        corpusId: vars.corpusId,
        message: err instanceof Error ? err.message : String(err),
      })
    },
  })

  if (!open) return null

  const submitError =
    submitErrorState?.corpusId === corpusId ? submitErrorState.message : null

  const effectiveTitle = title.trim()

  const canSubmit =
    !createMutation.isPending &&
    scopedItems.length > 0 &&
    !hasSnapshotConflict &&
    !hasDuplicateMessageIds &&
    !linkValidationError &&
    Boolean(targetSnapshotId) &&
    Boolean(effectiveTitle) &&
    (effectiveMode === 'new' || Boolean(effectiveExistingThread?.thread_key))

  const handleAddLink = () => {
    if (scopedItems.length < 2) return
    setLinks((prev) => [
      ...prev,
      {
        id: `link-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        source_message_id: scopedItems[scopedItems.length - 1].message_id,
        target_message_id: scopedItems[0].message_id,
        link_kind: 'cross_episode_continuation',
        evidence_rationale: '',
      },
    ])
  }

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!canSubmit) return
    setSubmitErrorState(null)

    const memberships = scopedItems.map((item, idx) => {
      const draft = getTurnDraft(item, idx)
      return {
        message_id: item.message_id,
        revision_id: item.revision_id,
        episode_index: Math.max(1, Math.floor(Number(draft.episode_index) || 1)),
        transition_kind: draft.transition_kind,
        branch_label: draft.branch_label.trim() || 'main',
        membership_status: draft.membership_status,
        attribution_note: draft.attribution_note.trim(),
      }
    })

    const linkInputs = activeLinks.map((lk) => ({
      source_message_id: lk.source_message_id,
      target_message_id: lk.target_message_id,
      link_kind: lk.link_kind,
      evidence_rationale: lk.evidence_rationale.trim(),
    }))

    const explicitKey =
      effectiveMode === 'version'
        ? (effectiveExistingThread?.thread_key ?? '')
        : customThreadKey.trim()

    const draftSig = JSON.stringify({
      corpusId,
      snapshotId: targetSnapshotId,
      mode: effectiveMode,
      explicitKey,
      title: effectiveTitle,
      topicSummary: topicSummary.trim(),
      debateCategory: debateCategory || null,
      memberships,
      linkInputs,
    })

    let resolvedThreadKey = explicitKey
    let idempotencyKey: string
    if (idempotencyRef.current.sig === draftSig) {
      resolvedThreadKey = explicitKey || idempotencyRef.current.threadKey
      idempotencyKey = idempotencyRef.current.key
    } else {
      resolvedThreadKey = explicitKey || slugThreadKey(effectiveTitle)
      // Keep idempotency_key strictly <= 120 chars (Pydantic schema max_length=120)
      // even when thread_key is up to 160 chars.
      const prefix = resolvedThreadKey.slice(0, 64)
      idempotencyKey = `tc-${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`.slice(
        0,
        120,
      )
      idempotencyRef.current = {
        sig: draftSig,
        key: idempotencyKey,
        threadKey: resolvedThreadKey,
      }
    }

    createMutation.mutate({
      corpusId,
      payload: {
        snapshot_id: targetSnapshotId,
        thread_key: resolvedThreadKey,
        title: effectiveTitle,
        topic_summary: topicSummary.trim(),
        debate_category: debateCategory || null,
        memberships,
        links: linkInputs,
        reviewer: 'operator',
        idempotency_key: idempotencyKey,
      },
    })
  }

  const busy = createMutation.isPending
  const versionOf = effectiveMode === 'version' ? effectiveExistingThread : null
  const why = busy
    ? 'Окно можно будет закрыть после сохранения.'
    : scopedItems.length === 0
      ? 'Нужна хотя бы одна реплика.'
      : hasSnapshotConflict
        ? 'Оставьте реплики только из одного снимка.'
        : hasDuplicateMessageIds
          ? 'Уберите повторы.'
          : linkValidationError
            ? 'Исправьте связи между репликами.'
            : !effectiveTitle
              ? 'Заполните название.'
              : versionOf
                ? 'Прежние версии и исходные реплики не изменятся.'
                : null

  const pickExisting = (thread: ContinuingThreadSummary) => {
    setSelectedExistingKey(thread.thread_key)
    setTitle(thread.title)
    setTopicSummary(thread.topic_summary ?? '')
    setDebateCategory(thread.debate_category ?? '')
  }

  const patchLink = (id: string, patch: Partial<LinkDraft>) =>
    setLinks((prev) => prev.map((row) => (row.id === id ? { ...row, ...patch } : row)))

  const turnOptions = scopedItems.map((it) => (
    <option key={it.message_id} value={it.message_id}>
      {it.sender_name}: {excerptRu(it.excerpt, 48)}
    </option>
  ))

  const episodes = new Set(scopedItems.map((item, idx) => getTurnDraft(item, idx).episode_index))
  const spread = spreadText(scopedItems, episodes)
  const onLine = new Map(
    (hasSnapshotConflict ? [] : (messages ?? []))
      .filter((message) => validMessageIds.has(message.id))
      .map((message) => [message.id, 100] as const),
  )

  return (
    <Dialog
      title="Собрать ветку спора"
      subtitle="Одна идея или один спор, прослеженные через реплики разных дней."
      size="lg"
      busy={busy}
      why={why}
      onClose={onClose}
      onSubmit={handleSubmit}
      actions={
        <>
          <button type="button" className="vw-btn" disabled={busy} onClick={onClose}>
            Отмена
          </button>
          <button type="submit" className="vw-btn primary" disabled={!canSubmit}>
            {busy ? 'Сохраняем ветку…' : versionOf ? 'Сохранить новую версию' : 'Создать ветку'}
          </button>
        </>
      }
    >
      {hasSnapshotConflict ? (
        <p className="dl-error" role="alert">
          В корзине смешаны реплики из разных снимков ({distinctSnapshots.length}). Уберите лишние:
          ветка опирается на один снимок.
        </p>
      ) : hasDuplicateMessageIds ? (
        <p className="dl-error" role="alert">
          Одно сообщение попало в корзину дважды. В ветку оно входит только один раз.
        </p>
      ) : null}

      {scopedItems.length === 0 ? (
        <div className="dl-explain">
          <div className="dl-stack">
            <h3>Реплик пока нет</h3>
            <p>
              Добавьте их из поиска, источника или портрета кнопкой «В доказательства». Для ветки
              обычно хватает двух.
            </p>
            {onFindEvidence ? (
              <button type="button" className="vw-btn sm" onClick={onFindEvidence}>
                <Search aria-hidden="true" size={15} /> Найти реплики
              </button>
            ) : null}
          </div>
          <GhostThread />
        </div>
      ) : (
        <section className="dl-stack" aria-label="Реплики будущей ветки">
          <BasketHead
            label="Реплики ветки"
            count={scopedItems.length}
            snapshotId={hasSnapshotConflict ? '' : targetSnapshotId}
            disabled={busy}
            onClear={() => {
              setLinks([])
              setTurnDrafts({})
              onClearBasket()
            }}
          />
          <ul className="dl-basket">
            {scopedItems.map((item, idx) => {
              const draft = getTurnDraft(item, idx)
              const name = basketItemName(item, messages)
              const who = hasSnapshotConflict
                ? `${name}, снимок ${item.snapshot_id.slice(0, 8)}`
                : name
              return (
                <li key={basketItemKey(item)}>
                  <BasketQuote
                    item={item}
                    number={name === item.message_id ? '' : name}
                    showSnapshot={hasSnapshotConflict}
                    action={
                      <button
                        type="button"
                        className="dl-icon"
                        disabled={busy}
                        aria-label={`Убрать реплику ${who}`}
                        onClick={() => {
                          setLinks((prev) =>
                            prev.filter(
                              (lk) =>
                                lk.source_message_id !== item.message_id &&
                                lk.target_message_id !== item.message_id,
                            ),
                          )
                          onRemoveItem(item.snapshot_id, item.message_id, item.revision_id)
                        }}
                      >
                        <Trash2 aria-hidden="true" size={16} />
                      </button>
                    }
                  />
                  <div className="dl-fields four" role="group" aria-label={`Реплика ${who} в ветке`}>
                    <Field label="Эпизод">
                      <input
                        type="number"
                        min={1}
                        aria-label={`Эпизод: реплика ${who}`}
                        value={draft.episode_index}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, {
                            episode_index: Math.max(1, Number.parseInt(e.target.value, 10) || 1),
                          })
                        }
                      />
                    </Field>
                    <Field label="Переход">
                      <select
                        aria-label={`Переход: реплика ${who}`}
                        value={draft.transition_kind}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, {
                            transition_kind: e.target.value as ContinuingThreadTransitionKind,
                          })
                        }
                      >
                        {TRANSITION_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Ветвь">
                      <input
                        type="text"
                        maxLength={120}
                        aria-label={`Ветвь: реплика ${who}`}
                        value={draft.branch_label}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, { branch_label: e.target.value })
                        }
                      />
                    </Field>
                    <Field label="Статус">
                      <select
                        aria-label={`Статус: реплика ${who}`}
                        value={draft.membership_status}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, {
                            membership_status: e.target.value as TurnDraft['membership_status'],
                          })
                        }
                      >
                        <option value="primary">Основная</option>
                        <option value="plausible_alternative">Возможная альтернатива</option>
                      </select>
                    </Field>
                  </div>
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {onLine.size > 0 || spread ? (
        <section className="dl-stack">
          <h3>Так ляжет на ленту</h3>
          {onLine.size > 0 && messages ? (
            <ArchiveMatchRibbon messages={messages} matches={onLine} tall label="Реплики ветки" />
          ) : null}
          {spread ? <p className="dl-note">{spread}</p> : null}
        </section>
      ) : null}

      <Tabs
        label="Версия ветки"
        value={effectiveMode}
        tabs={[
          { id: 'new', label: 'Новая ветка', disabled: busy },
          {
            id: 'version',
            label: `Новая версия существующей (${existingThreads.length})`,
            disabled: busy || existingThreads.length === 0,
          },
        ]}
        onChange={(next) => {
          setMode(next)
          const target =
            existingThreads.find((t) => t.thread_key === selectedExistingKey) ?? existingThreads[0]
          if (next === 'version' && target) pickExisting(target)
        }}
      />

      <div className="dl-fields">
        {versionOf ? (
          <Field
            label="Какую ветку продолжаем"
            hint={`В этом снимке открыта v${versionOf.version}. Она останется доступна, рядом появится новая версия.`}
            full
          >
            <select
              value={versionOf.thread_key}
              onChange={(e) => {
                const match = existingThreads.find((t) => t.thread_key === e.target.value)
                if (match) pickExisting(match)
              }}
            >
              {existingThreads.map((th) => (
                <option key={th.id} value={th.thread_key}>
                  {th.title}, v{th.version}
                </option>
              ))}
            </select>
          </Field>
        ) : null}
        <Field label="Название ветки">
          <input
            type="text"
            maxLength={240}
            placeholder="Например: спор о воспроизводимости"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        <Field label="Категория спора">
          <select
            value={debateCategory}
            onChange={(e) => setDebateCategory(e.target.value as DebateCategory | '')}
          >
            {DEBATE_CATEGORY_OPTIONS.map((opt) => (
              <option key={opt.value || 'none'} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </Field>
        {versionOf ? null : (
          <Field
            label="Ключ ветки"
            hint="Латиница и дефисы. По ключу связываются версии. Если оставить пустым, ключ создастся сам."
            full
          >
            <input
              type="text"
              maxLength={160}
              placeholder="reproducibility-standard"
              value={customThreadKey}
              onChange={(e) => setCustomThreadKey(e.target.value)}
            />
          </Field>
        )}
        <Field label="Кратко о теме" full>
          <textarea
            rows={2}
            placeholder="Какая идея, терминологический спор или развилка прослеживается через эти реплики?"
            value={topicSummary}
            onChange={(e) => setTopicSummary(e.target.value)}
          />
        </Field>
      </div>

      <section className="dl-links">
        <div className="dl-row">
          <div>
            <h3>Связи между репликами: {activeLinks.length}</h3>
            <p className="dl-note">
              {scopedItems.length < 2
                ? 'Связь появится, когда в ветке будет хотя бы две реплики.'
                : 'Связь объясняет, почему поздний эпизод продолжает ранний.'}
            </p>
          </div>
          <button
            type="button"
            className="vw-btn sm"
            disabled={busy || scopedItems.length < 2}
            onClick={handleAddLink}
          >
            <Plus aria-hidden="true" size={15} /> Добавить связь
          </button>
        </div>
        {activeLinks.length > 0 ? (
          <ul className="dl-basket">
            {activeLinks.map((lk, idx) => (
              <li key={lk.id}>
                <div className="dl-link">
                  <Field label="От реплики">
                    <select
                      aria-label={`От реплики, связь ${idx + 1}`}
                      value={lk.source_message_id}
                      onChange={(e) => patchLink(lk.id, { source_message_id: e.target.value })}
                    >
                      {turnOptions}
                    </select>
                  </Field>
                  <Field label="К реплике">
                    <select
                      aria-label={`К реплике, связь ${idx + 1}`}
                      value={lk.target_message_id}
                      onChange={(e) => patchLink(lk.id, { target_message_id: e.target.value })}
                    >
                      {turnOptions}
                    </select>
                  </Field>
                  <Field label="Тип связи">
                    <select
                      aria-label={`Тип связи ${idx + 1}`}
                      value={lk.link_kind}
                      onChange={(e) =>
                        patchLink(lk.id, {
                          link_kind: e.target.value as ContinuingThreadLinkKind,
                        })
                      }
                    >
                      {LINK_KIND_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <button
                    type="button"
                    className="dl-icon"
                    aria-label={`Удалить связь ${idx + 1}`}
                    onClick={() => setLinks((prev) => prev.filter((row) => row.id !== lk.id))}
                  >
                    <Trash2 aria-hidden="true" size={16} />
                  </button>
                </div>
                <input
                  type="text"
                  aria-label={`Обоснование связи ${idx + 1}`}
                  placeholder="Почему этот эпизод продолжает прежний"
                  value={lk.evidence_rationale}
                  onChange={(e) => patchLink(lk.id, { evidence_rationale: e.target.value })}
                />
              </li>
            ))}
          </ul>
        ) : null}
        {linkValidationError ? (
          <p className="dl-error" role="alert">
            {linkValidationError}
          </p>
        ) : null}
      </section>

      {submitError ? (
        <p className="dl-error" role="alert">
          Не удалось сохранить ветку: {submitError}
        </p>
      ) : null}
    </Dialog>
  )
}

/** How far apart the picked messages are, and whether the episodes already say so. */
function spreadText(items: EvidenceBasketItem[], episodes: Set<number>): string {
  const dated = items
    .flatMap(({ sent_at }) => (sent_at ? [{ sent_at }] : []))
    .sort((a, b) => Date.parse(a.sent_at) - Date.parse(b.sent_at))
  const talks = archiveTalks(dated)
  if (talks.length < 2) return ''
  const days = Math.max(
    1,
    Math.round((Date.parse(dated[dated.length - 1].sent_at) - Date.parse(dated[0].sent_at)) / 86_400_000),
  )
  const apart = countRu(days, 'день', 'дня', 'дней')
  const where =
    talks.length === 2 && dated.length === 2
      ? `Реплики из разных разговоров, между ними ${apart}.`
      : `Реплики из ${talks.length} разговоров, от первой до последней ${apart}.`
  return episodes.size === 1
    ? `${where} Возможно, это разные эпизоды, а сейчас все стоят в эпизоде ${[...episodes][0]}.`
    : where
}

function GhostThread() {
  return (
    <svg viewBox="0 0 270 90" aria-hidden="true">
      <path d="M3 10H267M3 45H267M3 80H267" stroke="var(--line)" />
      <path
        d="M23 10H75C110 10 110 45 146 45H185C220 45 220 80 250 80"
        fill="none"
        stroke="var(--ctl)"
        strokeDasharray="4 3"
      />
      {[
        [23, 10],
        [75, 10],
        [146, 45],
        [185, 45],
        [250, 80],
      ].map(([cx, cy]) => (
        <circle key={cx} cx={cx} cy={cy} r="6.5" fill="var(--surface)" stroke="var(--ink-3)" />
      ))}
    </svg>
  )
}
