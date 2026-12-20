import { ArrowDown, ArrowUp, CheckCircle2, Layers, Trash2, Upload, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { ImportPlatform, MergeImportResult } from '../api/types'

type ImportMode = 'single' | 'merge'
type MergePlatformOption = 'auto' | 'telegram' | 'telegram_html'

type ImportDialogProps = {
  open: boolean
  corpusId?: string
  onClose: () => void
  onSubmit: (platform: ImportPlatform, file: File) => Promise<void>
  onSubmitMerge?: (
    files: File[],
    options: { platform: MergePlatformOption; preserveInputOrder: boolean },
  ) => Promise<MergeImportResult>
}

function fileFingerprint(file: File): string {
  return `${file.name}::${file.size}::${file.lastModified}`
}

export function ImportDialog({
  open,
  corpusId,
  onClose,
  onSubmit,
  onSubmitMerge,
}: ImportDialogProps) {
  const [mode, setMode] = useState<ImportMode>('single')
  const [platform, setPlatform] = useState<ImportPlatform>('telegram')
  const [file, setFile] = useState<File | null>(null)
  const [mergePlatform, setMergePlatform] = useState<MergePlatformOption>('auto')
  const [preserveInputOrder, setPreserveInputOrder] = useState(false)
  const [mergeFiles, setMergeFiles] = useState<File[]>([])
  const [mergeResult, setMergeResult] = useState<MergeImportResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const mountedRef = useRef(true)
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId
  const mergeInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  // Reset transient state cleanly whenever dialog closes or corpus changes.
  useEffect(() => {
    if (!open) {
      setError('')
      setMergeResult(null)
      setFile(null)
      setMergeFiles([])
    }
  }, [open])

  useEffect(() => {
    setBusy(false)
    setError('')
    setMergeResult(null)
    setFile(null)
    setMergeFiles([])
  }, [corpusId])

  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, busy, onClose])

  if (!open) return null

  const safeClose = () => {
    if (busy) return
    setError('')
    setMergeResult(null)
    onClose()
  }

  const singleAccept =
    platform === 'telegram'
      ? '.json,application/json'
      : platform === 'telegram_html'
        ? '.tar,.tgz,.tar.gz,.tar.bz2,.tar.xz'
        : '.txt,text/plain'

  const handleAddMergeFiles = (incoming: FileList | null) => {
    if (!incoming || incoming.length === 0) return
    setMergeResult(null)
    setError('')
    setMergeFiles((prev) => {
      const seen = new Set(prev.map(fileFingerprint))
      const next = [...prev]
      for (const candidate of Array.from(incoming)) {
        const fp = fileFingerprint(candidate)
        if (!seen.has(fp)) {
          seen.add(fp)
          next.push(candidate)
        }
      }
      return next
    })
    if (mergeInputRef.current) {
      mergeInputRef.current.value = ''
    }
  }

  const moveMergeFile = (index: number, delta: -1 | 1) => {
    setMergeResult(null)
    setMergeFiles((prev) => {
      const target = index + delta
      if (target < 0 || target >= prev.length) return prev
      const copy = [...prev]
      const [moved] = copy.splice(index, 1)
      copy.splice(target, 0, moved)
      return copy
    })
  }

  const removeMergeFile = (index: number) => {
    setMergeFiles((prev) => prev.filter((_, idx) => idx !== index))
    setMergeResult(null)
  }

  const canSubmitSingle = Boolean(file) && !busy
  const canSubmitMerge = Boolean(onSubmitMerge) && mergeFiles.length >= 2 && !busy

  const counts = mergeResult?.merge_manifest?.counts ?? {}

  return (
    <div className="dialog-backdrop" role="presentation" onMouseDown={safeClose}>
      <dialog
        open
        className="import-dialog"
        aria-labelledby="import-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="dialog-title">
          <h2 id="import-title">Импорт корпуса</h2>
          <button
            type="button"
            disabled={busy}
            onClick={safeClose}
            aria-label="Закрыть"
          >
            <X />
          </button>
        </div>

        {onSubmitMerge ? (
          <div className="import-mode-tabs" role="tablist" aria-label="Режим импорта">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'single'}
              disabled={busy}
              className={mode === 'single' ? 'lens-pill active' : 'lens-pill'}
              onClick={() => {
                setMode('single')
                setError('')
                setMergeResult(null)
              }}
            >
              <Upload aria-hidden="true" size={14} /> Один файл
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'merge'}
              disabled={busy}
              className={mode === 'merge' ? 'lens-pill active' : 'lens-pill'}
              onClick={() => {
                setMode('merge')
                setError('')
              }}
            >
              <Layers aria-hidden="true" size={14} /> Слияние экспортов (2+)
            </button>
          </div>
        ) : null}

        {mode === 'single' ? (
          <>
            <p>Исходный файл будет сохранён неизменным и связан с SHA-256 снимком корпуса.</p>
            <label>
              Формат
              <select
                value={platform}
                disabled={busy}
                onChange={(event) => {
                  setPlatform(event.target.value as ImportPlatform)
                  setFile(null)
                  setError('')
                }}
              >
                <option value="telegram">Telegram JSON</option>
                <option value="telegram_html">Telegram HTML (TAR-архив)</option>
                <option value="whatsapp">WhatsApp TXT</option>
              </select>
            </label>
            {platform === 'telegram_html' ? (
              <p className="muted-note">
                Для импорта Telegram HTML по HTTP упакуйте папку экспорта с{' '}
                <code>messages*.html</code> в архив <code>.tar</code> / <code>.tar.gz</code> /{' '}
                <code>.tgz</code>.
              </p>
            ) : null}
            <label className="file-input">
              Файл
              <input
                key={platform}
                type="file"
                disabled={busy}
                accept={singleAccept}
                onChange={(event) => {
                  setFile(event.target.files?.[0] ?? null)
                  setError('')
                }}
              />
            </label>
          </>
        ) : (
          <>
            <p>
              Детерминированное объединение перекрывающихся экспортов одного чата:
              восстанавливает удалённые сообщения, сохраняет историю правок и фиксирует
              наблюдаемое происхождение в новом снимке.
            </p>
            <label>
              Формат экспортов
              <select
                value={mergePlatform}
                disabled={busy}
                onChange={(event) => {
                  setMergePlatform(event.target.value as MergePlatformOption)
                  setMergeResult(null)
                }}
              >
                <option value="auto">Автоопределение (JSON / TAR-архив HTML)</option>
                <option value="telegram">Telegram JSON</option>
                <option value="telegram_html">Telegram HTML (TAR-архив)</option>
              </select>
            </label>
            <p className="muted-note">
              Принимаются файлы <code>result.json</code> и TAR-архивы HTML-экспортов (
              <code>.tar</code>, <code>.tgz</code>, <code>.tar.gz</code>, <code>.tar.bz2</code>,{' '}
              <code>.tar.xz</code>). Отдельные <code>.html</code>-файлы не поддерживаются —
              упакуйте папку экспорта в TAR.
            </p>
            <label className="file-input">
              Добавить экспорты (можно выбирать по очереди из разных папок)
              <input
                ref={mergeInputRef}
                type="file"
                multiple
                disabled={busy}
                accept=".json,.tar,.tgz,.tar.gz,.tar.bz2,.tar.xz,application/json"
                onChange={(event) => handleAddMergeFiles(event.target.files)}
              />
            </label>

            {mergeFiles.length > 0 ? (
              <div className="merge-file-list" aria-label="Выбранные экспорты для слияния">
                <div className="merge-file-list-head">
                  <strong>Выбрано экспортов: {mergeFiles.length}</strong>
                  <button
                    type="button"
                    className="link-inline"
                    disabled={busy}
                    onClick={() => {
                      setMergeFiles([])
                      setMergeResult(null)
                    }}
                  >
                    Очистить список
                  </button>
                </div>
                {mergeFiles.map((item, idx) => (
                  <div key={fileFingerprint(item)} className="merge-file-row">
                    <span className="merge-file-name">
                      {idx + 1}. {item.name}
                    </span>
                    <div className="merge-file-actions">
                      {preserveInputOrder ? (
                        <>
                          <button
                            type="button"
                            className="link-inline"
                            disabled={busy || idx === 0}
                            aria-label={`Переместить ${item.name} выше`}
                            onClick={() => moveMergeFile(idx, -1)}
                          >
                            <ArrowUp aria-hidden="true" size={13} />
                          </button>
                          <button
                            type="button"
                            className="link-inline"
                            disabled={busy || idx === mergeFiles.length - 1}
                            aria-label={`Переместить ${item.name} ниже`}
                            onClick={() => moveMergeFile(idx, 1)}
                          >
                            <ArrowDown aria-hidden="true" size={13} />
                          </button>
                        </>
                      ) : null}
                      <button
                        type="button"
                        className="link-inline"
                        disabled={busy}
                        aria-label={`Удалить файл ${item.name}`}
                        onClick={() => removeMergeFile(idx)}
                      >
                        <Trash2 aria-hidden="true" size={13} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p className="muted-note">
                Выберите минимум два экспорта (например, ранний и свежий дамп одного чата).
              </p>
            )}

            <label className="composer-checkbox">
              <input
                type="checkbox"
                disabled={busy}
                checked={preserveInputOrder}
                onChange={(event) => {
                  setPreserveInputOrder(event.target.checked)
                  setMergeResult(null)
                }}
              />
              Сохранить заданный порядок файлов (от старшего к новому)
            </label>
          </>
        )}

        <div className="privacy-explanation">
          <strong>LOCAL ONLY</strong>
          <span>Файл не покинет компьютер. Внешний API для нового корпуса отключён.</span>
        </div>

        {mode === 'merge' && mergeResult ? (
          <div className="merge-result-summary" role="status">
            <div className="merge-result-head">
              <CheckCircle2 aria-hidden="true" size={16} />
              <strong>
                Слияние завершено · снимок{' '}
                <code>{mergeResult.snapshot_id.slice(0, 8)}</code>
              </strong>
            </div>
            <div className="merge-result-grid">
              <span>
                Сообщений в снимке:{' '}
                <strong>
                  {counts.total_merged_messages ?? mergeResult.imported_messages}
                </strong>
              </span>
              <span>
                Восстановлено удалённых:{' '}
                <strong>{counts.recovered_deleted ?? 0}</strong>
              </span>
              <span>
                Восстановлено целей ответов:{' '}
                <strong>{counts.recovered_reply_targets ?? 0}</strong>
              </span>
              <span>
                С историей правок:{' '}
                <strong>{counts.multi_revision_messages ?? counts.edited ?? 0}</strong>
              </span>
              <span>
                Конфликтов отправителей:{' '}
                <strong>{counts.identity_conflicts ?? 0}</strong>
              </span>
              <span>
                Конфликтов ответов:{' '}
                <strong>{counts.reply_conflicts ?? 0}</strong>
              </span>
            </div>
            {mergeResult.warnings.length > 0 ? (
              <p className="muted-note">
                Предупреждений: {mergeResult.warnings.length} — {mergeResult.warnings[0]}
              </p>
            ) : null}
          </div>
        ) : null}

        {error ? (
          <p className="dialog-error" role="alert">
            {error}
          </p>
        ) : null}

        <div className="dialog-actions">
          <button type="button" disabled={busy} onClick={safeClose}>
            {mode === 'merge' && mergeResult ? 'Готово' : 'Отмена'}
          </button>
          {mode === 'single' ? (
            <button
              type="button"
              disabled={!canSubmitSingle}
              onClick={async () => {
                if (!file) return
                const submittedCorpus = corpusId
                setBusy(true)
                setError('')
                try {
                  await onSubmit(platform, file)
                  if (!mountedRef.current || activeCorpusRef.current !== submittedCorpus) return
                  setFile(null)
                  onClose()
                } catch (cause) {
                  if (!mountedRef.current || activeCorpusRef.current !== submittedCorpus) return
                  setError(cause instanceof Error ? cause.message : 'Ошибка импорта')
                } finally {
                  if (mountedRef.current && activeCorpusRef.current === submittedCorpus) {
                    setBusy(false)
                  }
                }
              }}
            >
              {busy ? 'Импорт…' : 'Импортировать'}
            </button>
          ) : (
            <button
              type="button"
              disabled={!canSubmitMerge}
              onClick={async () => {
                if (!onSubmitMerge || mergeFiles.length < 2) return
                const submittedCorpus = corpusId
                setBusy(true)
                setError('')
                setMergeResult(null)
                try {
                  const res = await onSubmitMerge(mergeFiles, {
                    platform: mergePlatform,
                    preserveInputOrder,
                  })
                  if (!mountedRef.current || activeCorpusRef.current !== submittedCorpus) return
                  setMergeResult(res)
                } catch (cause) {
                  if (!mountedRef.current || activeCorpusRef.current !== submittedCorpus) return
                  setError(cause instanceof Error ? cause.message : 'Ошибка слияния экспортов')
                } finally {
                  if (mountedRef.current && activeCorpusRef.current === submittedCorpus) {
                    setBusy(false)
                  }
                }
              }}
            >
              {busy ? 'Объединяем и импортируем…' : 'Объединить и импортировать'}
            </button>
          )}
        </div>
      </dialog>
    </div>
  )
}
