import { CheckCircle2, ChevronDown, ChevronUp, Copy, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { ImportPlatform, MergeImportResult } from '../api/types'
import { CheckField, Dialog, Field, LocalOnlyNote } from './dialogs/Dialog'
import { Tabs } from './ui/Tabs'
import { FileDrop } from './dialogs/FileDrop'
import { ReactionReport } from './ImportReport'
import { sizeRu } from './ui/formatRu'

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

const TAR_ENDINGS = '.tar,.tgz,.tar.gz,.tar.bz2,.tar.xz'
const PACK_COMMAND = 'tar -czf export.tgz ChatExport/'

const SINGLE_FORMATS: Record<ImportPlatform, { label: string; accept: string; file: string }> = {
  telegram: {
    label: 'Telegram JSON',
    accept: '.json,application/json',
    file: 'result.json',
  },
  telegram_html: {
    label: 'Telegram HTML (TAR-архив)',
    accept: TAR_ENDINGS,
    file: 'архив .tar или .tgz',
  },
  whatsapp: {
    label: 'WhatsApp TXT',
    accept: '.txt,text/plain',
    file: 'файл .txt',
  },
}

function wrongFileText(names: string[]): string {
  return `Этот формат не подходит: ${names.join(', ')}. Выберите другой файл или смените формат.`
}

/** The server's own words are often technical, so they follow what the reader can check. */
function failureText(what: string, cause: unknown): string {
  const answer = cause instanceof Error && cause.message ? ` Ответ сервера: ${cause.message}` : ''
  return `${what} Проверьте, что экспорт целый и формат выбран верно.${answer}`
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
  const [copied, setCopied] = useState(false)

  const mountedRef = useRef(true)
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId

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

  if (!open) return null

  const safeClose = () => {
    if (busy) return
    setError('')
    setMergeResult(null)
    onClose()
  }

  const handleAddMergeFiles = (incoming: File[], rejected: string[]) => {
    setMergeResult(null)
    setError(rejected.length ? wrongFileText(rejected) : '')
    setMergeFiles((prev) => {
      const seen = new Set(prev.map(fileFingerprint))
      const next = [...prev]
      for (const candidate of incoming) {
        const fp = fileFingerprint(candidate)
        if (!seen.has(fp)) {
          seen.add(fp)
          next.push(candidate)
        }
      }
      return next
    })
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

  const submitSingle = async () => {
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
      setError(failureText('Не удалось импортировать файл.', cause))
    } finally {
      if (mountedRef.current && activeCorpusRef.current === submittedCorpus) {
        setBusy(false)
      }
    }
  }

  const submitMerge = async () => {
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
      setError(failureText('Не удалось объединить экспорты.', cause))
    } finally {
      if (mountedRef.current && activeCorpusRef.current === submittedCorpus) {
        setBusy(false)
      }
    }
  }

  const merging = mode === 'merge'
  const why = busy
    ? 'Окно можно будет закрыть, когда импорт закончится.'
    : merging
      ? mergeResult
        ? 'Прежние снимки не изменились.'
        : mergeFiles.length < 2
          ? 'Нужно минимум два экспорта, например ранний и свежий дамп одного чата.'
          : 'Получится новый снимок. Прежние не изменятся.'
      : file
        ? null
        : 'Выберите файл, чтобы продолжить.'

  return (
    <Dialog
      title="Импорт корпуса"
      size={merging ? 'md' : 'sm'}
      busy={busy}
      onClose={safeClose}
      why={why}
      actions={
        <>
          <button type="button" className="vw-btn" disabled={busy} onClick={safeClose}>
            {merging && mergeResult ? 'Готово' : 'Отмена'}
          </button>
          {merging ? (
            <button
              type="button"
              className="vw-btn primary"
              disabled={!canSubmitMerge}
              onClick={() => void submitMerge()}
            >
              {busy ? 'Объединяем и импортируем…' : 'Объединить и импортировать'}
            </button>
          ) : (
            <button
              type="button"
              className="vw-btn primary"
              disabled={!canSubmitSingle}
              onClick={() => void submitSingle()}
            >
              {busy ? 'Импорт…' : 'Импортировать'}
            </button>
          )}
        </>
      }
    >
      {onSubmitMerge ? (
        <Tabs
          label="Режим импорта"
          value={mode}
          tabs={[
            { id: 'single', label: 'Один файл', disabled: busy },
            { id: 'merge', label: 'Слияние экспортов', disabled: busy },
          ]}
          onChange={(next) => {
            setMode(next)
            setError('')
            if (next === 'single') setMergeResult(null)
          }}
        />
      ) : null}

      {merging ? (
        <>
          <div className="dl-explain">
            <p>
              Соединим перекрывающиеся экспорты одного чата. Удалённые сообщения вернутся, история
              правок сохранится, а у каждой реплики останется след, из какого файла она взята.
            </p>
            <MergePicture />
          </div>
          <Field label="Формат экспортов">
            <select
              value={mergePlatform}
              disabled={busy}
              onChange={(event) => {
                setMergePlatform(event.target.value as MergePlatformOption)
                setMergeResult(null)
              }}
            >
              <option value="auto">Определить автоматически</option>
              <option value="telegram">Telegram JSON</option>
              <option value="telegram_html">Telegram HTML (TAR-архив)</option>
            </select>
          </Field>
          <FileDrop
            title={mergeFiles.length ? 'Добавить ещё экспорт' : 'Добавьте два экспорта или больше'}
            hint="result.json, .tar, .tgz, .tar.gz, .tar.bz2, .tar.xz. Отдельные .html не подойдут"
            button="Выбрать файлы"
            accept={`.json,${TAR_ENDINGS},application/json`}
            multiple
            compact={mergeFiles.length > 0}
            disabled={busy}
            onFiles={handleAddMergeFiles}
          />
          {mergeFiles.length > 0 ? (
            <>
              <section className="dl-files" aria-label="Выбранные экспорты для слияния">
                <div className="dl-row">
                  <h3>
                    Выбрано экспортов: {mergeFiles.length}
                    {preserveInputOrder ? <small>порядок от старшего к новому</small> : null}
                  </h3>
                  <button
                    type="button"
                    className="ov-link"
                    disabled={busy}
                    onClick={() => {
                      setMergeFiles([])
                      setMergeResult(null)
                    }}
                  >
                    Очистить
                  </button>
                </div>
                <ol>
                  {mergeFiles.map((item, idx) => (
                    <li key={fileFingerprint(item)} className="dl-file">
                      <span className="dl-num">{preserveInputOrder ? idx + 1 : '•'}</span>
                      <div>
                        <b>{item.name}</b>
                        <small>{sizeRu(item.size)}</small>
                      </div>
                      <div className="dl-icons">
                        {preserveInputOrder ? (
                          <>
                            <button
                              type="button"
                              className="dl-icon"
                              disabled={busy || idx === 0}
                              aria-label={`Поднять ${item.name}`}
                              onClick={() => moveMergeFile(idx, -1)}
                            >
                              <ChevronUp aria-hidden="true" size={16} />
                            </button>
                            <button
                              type="button"
                              className="dl-icon"
                              disabled={busy || idx === mergeFiles.length - 1}
                              aria-label={`Опустить ${item.name}`}
                              onClick={() => moveMergeFile(idx, 1)}
                            >
                              <ChevronDown aria-hidden="true" size={16} />
                            </button>
                          </>
                        ) : null}
                        <button
                          type="button"
                          className="dl-icon"
                          disabled={busy}
                          aria-label={`Убрать ${item.name}`}
                          onClick={() => removeMergeFile(idx)}
                        >
                          <Trash2 aria-hidden="true" size={16} />
                        </button>
                      </div>
                    </li>
                  ))}
                </ol>
              </section>
              <CheckField
                label="Сохранить заданный порядок файлов"
                note={
                  preserveInputOrder
                    ? 'Поставьте старший экспорт сверху, новый снизу.'
                    : 'Без отметки порядок определится по датам и номерам внутри экспортов.'
                }
                checked={preserveInputOrder}
                disabled={busy}
                onChange={(checked) => {
                  setPreserveInputOrder(checked)
                  setMergeResult(null)
                }}
              />
            </>
          ) : null}
        </>
      ) : (
        <>
          <Field label="Формат">
            <select
              value={platform}
              disabled={busy}
              onChange={(event) => {
                setPlatform(event.target.value as ImportPlatform)
                setFile(null)
                setError('')
                setCopied(false)
              }}
            >
              {Object.entries(SINGLE_FORMATS).map(([id, format]) => (
                <option key={id} value={id}>
                  {format.label}
                </option>
              ))}
            </select>
          </Field>
          {platform === 'telegram_html' ? (
            <div className="dl-box">
              <b>Сначала упакуйте папку экспорта</b>
              <p>
                В архиве должны лежать messages.html и messages2.html, messages3.html, если их
                несколько. Подойдут .tar, .tar.gz и .tgz.
              </p>
              <div className="dl-code">
                <code>{PACK_COMMAND}</code>
                <button
                  type="button"
                  className="dl-icon"
                  aria-label={copied ? 'Команда скопирована' : 'Скопировать команду'}
                  onClick={() => {
                    void navigator.clipboard?.writeText(PACK_COMMAND).then(
                      () => setCopied(true),
                      () => setCopied(false),
                    )
                  }}
                >
                  {copied ? (
                    <CheckCircle2 aria-hidden="true" size={16} />
                  ) : (
                    <Copy aria-hidden="true" size={16} />
                  )}
                </button>
              </div>
            </div>
          ) : null}
          {file ? (
            <div className="dl-file">
              <span className="dl-num">
                <CheckCircle2 aria-hidden="true" size={18} />
              </span>
              <div>
                <b>{file.name}</b>
                <small>{sizeRu(file.size)}</small>
              </div>
              <button
                type="button"
                className="dl-icon"
                disabled={busy}
                aria-label={`Убрать ${file.name}`}
                onClick={() => setFile(null)}
              >
                <Trash2 aria-hidden="true" size={16} />
              </button>
            </div>
          ) : (
            <FileDrop
              title={
                <>
                  <span className="hx-hint-mouse">{`Перетащите ${SINGLE_FORMATS[platform].file}`}</span>
                  <span className="hx-hint-touch">{`Выберите ${SINGLE_FORMATS[platform].file}`}</span>
                </>
              }
              button="Выбрать файл"
              accept={SINGLE_FORMATS[platform].accept}
              disabled={busy}
              onFiles={([chosen], rejected) => {
                setFile(chosen ?? null)
                setError(rejected.length ? wrongFileText(rejected) : '')
              }}
            />
          )}
        </>
      )}

      <LocalOnlyNote />
      {!merging && platform === 'telegram' ? (
        <p className="dl-note">
          Экспорт делайте в Telegram Desktop: формат JSON, весь период, из медиа только стикеры. Без
          стикеров теряются особые эмодзи в реакциях.
        </p>
      ) : null}
      {merging ? null : (
        <p className="dl-note">
          Исходный файл сохранится неизменным. По его SHA-256 мы создадим снимок корпуса.
        </p>
      )}

      {merging && mergeResult ? (
        <div className="dl-box" role="status">
          <b>
            Слияние завершено, снимок <code>{mergeResult.snapshot_id.slice(0, 8)}</code>
          </b>
          <dl className="dl-counts">
            {(
              [
                [
                  'Сообщений в снимке',
                  counts.total_merged_messages ?? mergeResult.imported_messages,
                ],
                ['Восстановлено удалённых', counts.recovered_deleted],
                ['Восстановлено целей ответов', counts.recovered_reply_targets],
                ['С историей правок', counts.multi_revision_messages ?? counts.edited],
                ['Конфликтов отправителей', counts.identity_conflicts],
                ['Конфликтов ответов', counts.reply_conflicts],
              ] as const
            ).map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{value ?? 0}</dd>
              </div>
            ))}
          </dl>
          {mergeResult.reactions ? <ReactionReport reactions={mergeResult.reactions} /> : null}
          {mergeResult.warnings.length > 0 ? (
            <p>
              Предупреждений: {mergeResult.warnings.length}. {mergeResult.warnings[0]}
            </p>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <p className="dl-error" role="alert">
          {error}
        </p>
      ) : null}
    </Dialog>
  )
}

function MergePicture() {
  return (
    <svg
      viewBox="0 0 240 96"
      role="img"
      aria-label="Два перекрывающихся экспорта складываются в один снимок"
    >
      <rect x="6" y="10" width="140" height="20" rx="3" fill="var(--early)" />
      <rect x="88" y="38" width="146" height="20" rx="3" fill="var(--accent)" />
      <rect x="6" y="72" width="82" height="16" rx="3" fill="var(--early)" />
      <rect x="88" y="72" width="58" height="16" fill="var(--ink)" />
      <rect x="146" y="72" width="88" height="16" rx="3" fill="var(--accent)" />
      <path d="M88 30V72M146 58V72" stroke="var(--ink-3)" strokeDasharray="3 3" />
    </svg>
  )
}
