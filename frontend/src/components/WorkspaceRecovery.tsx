import { Plus, RotateCw, Upload } from 'lucide-react'
import { useState } from 'react'

import type { Corpus, ImportPlatform, MergeImportResult } from '../api/types'
import { ImportDialog } from './ImportDialog'
import { countRu, monthSpanRu } from './ui/formatRu'
import { HetairaLogo } from './ui/HetairaLogo'
import { Fold, MoreButton } from './ui/MethodFrame'
import { useMore } from './ui/useMore'

type MergeOptions = {
  platform: 'auto' | 'telegram' | 'telegram_html'
  preserveInputOrder: boolean
}

/** Shown in place of the workspace when it cannot open: says why and always leaves a way on. */
export function WorkspaceRecovery({
  corpora,
  corpusId,
  error,
  retrying,
  onRetry,
  onOpenCorpus,
  onCreateCorpus,
  onImport,
  onImportMerge,
}: {
  /** Undefined when the list itself did not load. */
  corpora: Corpus[] | undefined
  corpusId: string
  error: unknown
  retrying: boolean
  onRetry: () => void
  onOpenCorpus: (corpusId: string) => void
  onCreateCorpus: () => Promise<void>
  onImport: (platform: ImportPlatform, file: File) => Promise<void>
  onImportMerge: (files: File[], options: MergeOptions) => Promise<MergeImportResult>
}) {
  const [importOpen, setImportOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState('')
  const corpus = corpora?.find((item) => item.id === corpusId)
  const others = (corpora ?? [])
    .filter((item) => item.id !== corpusId)
    .sort((a, b) => Number(a.message_count === 0) - Number(b.message_count === 0))
  const list = useMore(others, 8)

  const isEmpty = corpus?.message_count === 0
  const hasNone = corpora?.length === 0
  const isMissing = Boolean(corpora) && !hasNone && !corpus
  const [title, text] = !corpora
    ? [
        'Список архивов не загрузился',
        'Проверьте, что локальный сервер запущен, и попробуйте ещё раз.',
      ]
    : hasNone
      ? [
          'Архивов пока нет',
          'Создайте архив, а потом загрузите в него выгрузку чата. Всё остаётся на компьютере, где запущена Hetaira.',
        ]
      : isMissing
        ? [
            'Этого архива больше нет',
            'Ссылка ведёт на архив, которого нет на компьютере, где запущена Hetaira. Возможно, его удалили.',
          ]
        : isEmpty
          ? [
              `В архиве «${corpus?.name}» пока нет сообщений`,
              'Загрузите в него выгрузку чата или откройте другой архив.',
            ]
          : [
              `Архив «${corpus?.name}» не открылся`,
              others.length
                ? 'Попробуйте ещё раз или откройте другой архив.'
                : 'Попробуйте ещё раз.',
            ]

  const create = async () => {
    setCreating(true)
    setCreateError('')
    try {
      await onCreateCorpus()
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : String(err))
    } finally {
      setCreating(false)
    }
  }

  return (
    <main className="ws-recovery">
      <div>
        <HetairaLogo size={32} />
        <h1>{title}</h1>
        <p className="vw-lead">{text}</p>
        {hasNone ? (
          <button type="button" className="vw-btn primary" disabled={creating} onClick={create}>
            <Plus aria-hidden="true" size={15} /> {creating ? 'Создаём…' : 'Создать архив'}
          </button>
        ) : isEmpty ? (
          <button type="button" className="vw-btn primary" onClick={() => setImportOpen(true)}>
            <Upload aria-hidden="true" size={15} /> Загрузить сообщения
          </button>
        ) : isMissing ? null : (
          <button type="button" className="vw-btn primary" disabled={retrying} onClick={onRetry}>
            <RotateCw aria-hidden="true" size={15} /> {retrying ? 'Пробуем…' : 'Попробовать ещё раз'}
          </button>
        )}
        {createError ? (
          <p className="mt-error" role="alert">
            Архив не создан: {createError}
          </p>
        ) : null}
        {others.length ? (
          <section aria-labelledby="ws-recovery-others">
            <h2 id="ws-recovery-others">{corpus ? 'Другие архивы' : 'Архивы на компьютере, где запущена Hetaira'}</h2>
            <div className="vw-picks">
              {list.shown.map((item) => (
                <button key={item.id} type="button" onClick={() => onOpenCorpus(item.id)}>
                  <span className="vw-pick-text">
                    <b>{item.name}</b>
                    <small>
                      {item.message_count === undefined
                        ? 'Открыть'
                        : item.message_count === 0
                          ? 'Пока без сообщений'
                          : `${countRu(item.message_count, 'сообщение', 'сообщения', 'сообщений')}${monthSpanRu(item.min_sent_at ?? null, item.max_sent_at ?? null)}`}
                    </small>
                  </span>
                </button>
              ))}
            </div>
            <MoreButton list={list} />
          </section>
        ) : null}
        {error && !isEmpty && !isMissing ? (
          <Fold title="Технические сведения">
            <code>{error instanceof Error ? error.message : String(error)}</code>
          </Fold>
        ) : null}
      </div>
      {corpus ? (
        <ImportDialog
          open={importOpen}
          corpusId={corpus.id}
          onClose={() => setImportOpen(false)}
          onSubmit={onImport}
          onSubmitMerge={onImportMerge}
        />
      ) : null}
    </main>
  )
}
