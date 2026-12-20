import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, GitBranch, Plus, Trash2, X } from 'lucide-react'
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
} from '../api/types'

const DEBATE_CATEGORY_OPTIONS: Array<{ value: DebateCategory | ''; label: string }> = [
  { value: '', label: 'Без категории спора' },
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
}

function itemKey(item: Pick<EvidenceBasketItem, 'snapshot_id' | 'message_id' | 'revision_id'>): string {
  return `${item.snapshot_id}:${item.message_id}:${item.revision_id}`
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
    const existing = turnDrafts[itemKey(item)]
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
    const key = itemKey(item)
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

  // Close modal on Escape only when no publish request is in flight.
  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !createMutation.isPending) {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, createMutation.isPending, onClose])

  if (!open) return null

  const safeClose = () => {
    if (createMutation.isPending) return
    onClose()
  }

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

  return (
    <div
      className="composer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Собрать сквозную ветку идеи или спора"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          safeClose()
        }
      }}
    >
      <div className="composer-modal">
        <div className="composer-modal-head">
          <div>
            <span className="panel-kicker">СКВОЗНАЯ ВЕТКА ИДЕИ · P0.4</span>
            <h2>Собрать историю идеи / спора из реплик</h2>
          </div>
          <button
            type="button"
            className="secondary-btn"
            disabled={createMutation.isPending}
            aria-label="Закрыть конструктор ветки"
            onClick={safeClose}
          >
            <X aria-hidden="true" size={16} /> Закрыть
          </button>
        </div>

        {hasSnapshotConflict ? (
          <div className="search-banner error" role="alert">
            <AlertTriangle aria-hidden="true" size={16} /> В корзине смешаны реплики из разных
            снимков ({distinctSnapshots.length}). Удалите лишние, чтобы сквозная ветка
            опиралась строго на один снимок.
          </div>
        ) : null}

        {hasDuplicateMessageIds ? (
          <div className="search-banner error" role="alert">
            <AlertTriangle aria-hidden="true" size={16} /> В корзине есть повторяющиеся ID
            сообщений. Каждое сообщение может входить в ветку только один раз.
          </div>
        ) : null}

        {scopedItems.length === 0 ? (
          <div className="search-banner info" role="status">
            Добавьте реплики из поиска, источника или портрета кнопкой «В доказательства»,
            чтобы зафиксировать сквозную ветку (P0.4).
          </div>
        ) : (
          <div className="composer-basket-list" aria-label="Реплики будущей ветки">
            <div className="composer-basket-header">
              <strong>
                Реплики ветки ({scopedItems.length})
                {!hasSnapshotConflict && targetSnapshotId ? (
                  <>
                    {' '}
                    · снимок <code>{targetSnapshotId.slice(0, 8)}</code>
                  </>
                ) : null}
              </strong>
              <button
                type="button"
                className="link-inline"
                disabled={createMutation.isPending}
                onClick={() => {
                  setLinks([])
                  setTurnDrafts({})
                  onClearBasket()
                }}
              >
                Очистить корзину
              </button>
            </div>
            {scopedItems.map((item, idx) => {
              const draft = getTurnDraft(item, idx)
              return (
                <div key={itemKey(item)} className="composer-basket-item">
                  <div className="composer-basket-meta">
                    <strong>{item.sender_name}</strong>
                    <span className="atlas-pill">снимок {item.snapshot_id.slice(0, 8)}</span>
                    <span className="revision-chip">rev {item.revision_id.slice(0, 8)}</span>
                    <button
                      type="button"
                      className="link-inline"
                      disabled={createMutation.isPending}
                      aria-label={`Удалить реплику ${item.message_id} из ветки`}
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
                      <Trash2 aria-hidden="true" size={14} />
                    </button>
                  </div>
                  <p className="composer-basket-excerpt">{item.excerpt}</p>
                  <div className="thread-turn-controls">
                    <label>
                      Эпизод
                      <input
                        type="number"
                        min={1}
                        aria-label={`Номер эпизода для ${item.message_id}`}
                        value={draft.episode_index}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, {
                            episode_index: Math.max(1, Number.parseInt(e.target.value, 10) || 1),
                          })
                        }
                      />
                    </label>
                    <label>
                      Переход
                      <select
                        aria-label={`Тип перехода для ${item.message_id}`}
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
                    </label>
                    <label>
                      Ветка
                      <input
                        type="text"
                        maxLength={120}
                        aria-label={`Метка ветки для ${item.message_id}`}
                        value={draft.branch_label}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, { branch_label: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      Статус
                      <select
                        aria-label={`Статус включения для ${item.message_id}`}
                        value={draft.membership_status}
                        onChange={(e) =>
                          updateTurnDraft(item, idx, {
                            membership_status: e.target.value as
                              | 'primary'
                              | 'plausible_alternative',
                          })
                        }
                      >
                        <option value="primary">Основная</option>
                        <option value="plausible_alternative">Возможная альтернатива</option>
                      </select>
                    </label>
                  </div>
                </div>
              )
            })}
          </div>
        )}

        <form className="composer-form" onSubmit={handleSubmit}>
          <div className="import-mode-tabs" role="tablist" aria-label="Версия ветки">
            <button
              type="button"
              role="tab"
              aria-selected={effectiveMode === 'new'}
              disabled={createMutation.isPending}
              className={effectiveMode === 'new' ? 'lens-pill active' : 'lens-pill'}
              onClick={() => setMode('new')}
            >
              Новая ветка (v1)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={effectiveMode === 'version'}
              disabled={createMutation.isPending || existingThreads.length === 0}
              className={effectiveMode === 'version' ? 'lens-pill active' : 'lens-pill'}
              onClick={() => {
                setMode('version')
                const target =
                  existingThreads.find((t) => t.thread_key === selectedExistingKey) ??
                  existingThreads[0]
                if (target) {
                  setSelectedExistingKey(target.thread_key)
                  setTitle(target.title)
                  setTopicSummary(target.topic_summary ?? '')
                  setDebateCategory(target.debate_category ?? '')
                }
              }}
            >
              Новая версия существующей ({existingThreads.length})
            </button>
          </div>

          {effectiveMode === 'version' && effectiveExistingThread ? (
            <label>
              Существующая ветка (в снимке v{effectiveExistingThread.version} — будет создана
              новая версия)
              <select
                aria-label="Выбор существующей ветки"
                value={effectiveExistingThread.thread_key}
                onChange={(e) => {
                  const nextKey = e.target.value
                  setSelectedExistingKey(nextKey)
                  const match = existingThreads.find((t) => t.thread_key === nextKey)
                  if (match) {
                    setTitle(match.title)
                    setTopicSummary(match.topic_summary ?? '')
                    setDebateCategory(match.debate_category ?? '')
                  }
                }}
              >
                {existingThreads.map((th) => (
                  <option key={th.id} value={th.thread_key}>
                    {th.title} (в снимке v{th.version} · {th.thread_key})
                  </option>
                ))}
              </select>
            </label>
          ) : null}

          <div className="composer-form-row">
            <label>
              Название ветки / идеи
              <input
                type="text"
                required
                maxLength={240}
                placeholder="Например: Спор о критериях воспроизводимости в архиве"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </label>
            <label>
              Категория спора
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
            </label>
          </div>

          {effectiveMode === 'new' ? (
            <label>
              Ключ ветки (необязательно, сгенерируется автоматически)
              <input
                type="text"
                maxLength={160}
                placeholder="например: reproducibility-standard"
                value={customThreadKey}
                onChange={(e) => setCustomThreadKey(e.target.value)}
              />
            </label>
          ) : null}

          <label>
            Краткое описание темы (необязательно)
            <textarea
              rows={2}
              placeholder="Какая идея, терминологический спор или развилка прослеживается через эти реплики?"
              value={topicSummary}
              onChange={(e) => setTopicSummary(e.target.value)}
            />
          </label>

          {scopedItems.length >= 2 ? (
            <div className="thread-links-builder">
              <div className="composer-basket-header">
                <strong>Связи между эпизодами и репликами ({activeLinks.length})</strong>
                <button
                  type="button"
                  className="secondary-btn"
                  disabled={createMutation.isPending}
                  onClick={handleAddLink}
                >
                  <Plus aria-hidden="true" size={14} /> Добавить связь
                </button>
              </div>
              {activeLinks.map((lk, idx) => (
                <div key={lk.id} className="thread-link-row">
                  <div className="thread-link-selects">
                    <label>
                      От реплики
                      <select
                        aria-label={`Источник связи ${idx + 1}`}
                        value={lk.source_message_id}
                        onChange={(e) =>
                          setLinks((prev) =>
                            prev.map((row) =>
                              row.id === lk.id
                                ? { ...row, source_message_id: e.target.value }
                                : row,
                            ),
                          )
                        }
                      >
                        {scopedItems.map((it) => (
                          <option key={it.message_id} value={it.message_id}>
                            {it.sender_name}: {it.excerpt.slice(0, 36)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      К реплике
                      <select
                        aria-label={`Цель связи ${idx + 1}`}
                        value={lk.target_message_id}
                        onChange={(e) =>
                          setLinks((prev) =>
                            prev.map((row) =>
                              row.id === lk.id
                                ? { ...row, target_message_id: e.target.value }
                                : row,
                            ),
                          )
                        }
                      >
                        {scopedItems.map((it) => (
                          <option key={it.message_id} value={it.message_id}>
                            {it.sender_name}: {it.excerpt.slice(0, 36)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Тип связи
                      <select
                        aria-label={`Тип связи ${idx + 1}`}
                        value={lk.link_kind}
                        onChange={(e) =>
                          setLinks((prev) =>
                            prev.map((row) =>
                              row.id === lk.id
                                ? {
                                    ...row,
                                    link_kind: e.target.value as ContinuingThreadLinkKind,
                                  }
                                : row,
                            ),
                          )
                        }
                      >
                        {LINK_KIND_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      type="button"
                      className="link-inline"
                      aria-label={`Удалить связь ${idx + 1}`}
                      onClick={() =>
                        setLinks((prev) => prev.filter((row) => row.id !== lk.id))
                      }
                    >
                      <Trash2 aria-hidden="true" size={14} />
                    </button>
                  </div>
                  <input
                    type="text"
                    aria-label={`Обоснование связи ${idx + 1}`}
                    placeholder="Обоснование связи (почему этот эпизод продолжает предыдущий)"
                    value={lk.evidence_rationale}
                    onChange={(e) =>
                      setLinks((prev) =>
                        prev.map((row) =>
                          row.id === lk.id
                            ? { ...row, evidence_rationale: e.target.value }
                            : row,
                        ),
                      )
                    }
                  />
                </div>
              ))}
              {linkValidationError ? (
                <div className="search-banner error" role="alert">
                  {linkValidationError}
                </div>
              ) : null}
            </div>
          ) : null}

          {submitError ? (
            <div className="search-banner error" role="alert">
              Не удалось сохранить ветку: {submitError}
            </div>
          ) : null}

          <div className="composer-form-actions">
            <button
              type="button"
              className="secondary-btn"
              disabled={createMutation.isPending}
              onClick={safeClose}
            >
              Отмена
            </button>
            <button type="submit" className="primary-btn" disabled={!canSubmit}>
              <GitBranch aria-hidden="true" size={16} />{' '}
              {createMutation.isPending
                ? 'Сохраняем ветку…'
                : effectiveMode === 'version' && effectiveExistingThread
                  ? 'Сохранить новую версию'
                  : 'Создать сквозную ветку'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
