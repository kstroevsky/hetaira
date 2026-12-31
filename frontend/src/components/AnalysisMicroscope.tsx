import { Copy, FileText, Play } from 'lucide-react'
import { useState, type ReactNode } from 'react'

import type { Annotation, Microscope, MicroscopeSection } from '../api/types'
import { MethodTip } from './MethodTip'
import { valueRu } from './ui/annotationLabels'
import { countRu, dateTimeRu } from './ui/formatRu'
import { MessageAttachments } from './ui/MessageAttachments'
import { Fold } from './ui/MethodFrame'
import { observationRu } from './ui/observationLabels'

type AnalysisMicroscopeProps = {
  microscope: Microscope
  /** Left out while the source is already open. */
  onShowContext?: () => void
  /** Starts the first analysis of an archive that has none. */
  onAnalyze?: () => void
  analyzing?: boolean
  analyzeError?: Error | null
}

/** Word-level detail is folded. Everything else, new kinds included, is always listed. */
const FOLDED_SECTIONS = new Set([
  'linguistic_features',
  'entity_mention',
  'coreference_candidates',
  'linguistic_parser_output',
])

const confidenceRu = (value: number | null) => (value === null ? '' : value.toFixed(2).replace('.', ','))

function rangeOf(annotation: Annotation): [number, number] | null {
  const evidence = annotation.evidence[0]
  return evidence?.start_codepoint !== undefined && evidence.end_codepoint !== undefined
    ? [evidence.start_codepoint, evidence.end_codepoint]
    : null
}

/** Underlines what the observations rest on. Overlapping fragments are skipped, not cut. */
function MarkedText({ text, marks }: { text: string; marks: Array<{ range: [number, number]; name?: string }> }) {
  const points = Array.from(text)
  const parts: ReactNode[] = []
  let cursor = 0
  for (const { range, name } of [...marks].sort((a, b) => a.range[0] - b.range[0])) {
    const start = Math.max(0, range[0])
    const end = Math.min(points.length, range[1])
    if (start < cursor || end <= start) continue
    parts.push(points.slice(cursor, start).join(''))
    parts.push(
      <mark key={start} className="cs-mark">
        {points.slice(start, end).join('')}
      </mark>,
      name ? <sup key={`${start}:name`}>{name}</sup> : null,
    )
    cursor = end
  }
  parts.push(points.slice(cursor).join(''))
  return <p className="cs-prose">{parts}</p>
}

function observationText(annotation: Annotation): string {
  const { kind, value } = annotation
  if (kind === 'linguistic_features' || kind === 'linguistic_parser_output') return 'Разобрано'
  if (kind === 'coreference_candidates') return 'Есть варианты, выбор не сделан'
  return typeof value.text === 'string' ? value.text : valueRu(kind, value)
}

function Observations({ section }: { section: MicroscopeSection }) {
  return (
    <li>
      <span>{observationRu(section.key, section.title)}</span>
      {section.annotations.length === 0 ? (
        <span className="cs-none">Наблюдений нет</span>
      ) : section.key === 'proposition' ? (
        <div className="cs-props">
          {section.annotations.map((annotation, index) => {
            const range = rangeOf(annotation)
            return (
              <span key={annotation.id} title={observationText(annotation)}>
                <b>П{index + 1}</b> {confidenceRu(annotation.raw_confidence)}{' '}
                <small>{range ? `знаки ${range[0]}–${range[1]}` : observationText(annotation)}</small>
              </span>
            )
          })}
        </div>
      ) : (
        <div className="vw-chips">
          {section.annotations.map((annotation) => (
            <span className="vw-chip" key={annotation.id}>
              {observationText(annotation)} {confidenceRu(annotation.raw_confidence)}
            </span>
          ))}
        </div>
      )}
    </li>
  )
}

const WITHOUT_WORDS: Array<[known: boolean, name: string, note: string]> = [
  [true, 'Лента и источник', 'видна вместе с метками вложений'],
  [true, 'Число сообщений', 'считается наравне с остальными'],
  [true, 'Явные ответы', 'учитываются, если они есть в экспорте'],
  [false, 'Разбор слов и темы', 'читать нечего'],
  [false, 'Поиск по смыслу', 'сравнивать нечего'],
  [false, 'Согласие и возражение', 'позицию определить не по чему'],
]

function MessageWithoutWords() {
  return (
    <>
      <div className="cs-stack">
        <h3>Три расчёта её учитывают, три не могут</h3>
        <p className="ov-note">
          Реплика есть, но слов в ней нет. Пустой текст не значит, что сказать было нечего.
        </p>
      </div>
      <ul className="cs-uses">
        {WITHOUT_WORDS.map(([known, name, note]) => (
          <li key={name} className={known ? undefined : 'unknown'}>
            <i aria-hidden="true" />
            <span>
              <b>{name}</b>
              <small>{note}</small>
            </span>
          </li>
        ))}
      </ul>
      <div className="cs-uses-key">
        <span className="mt-key">
          <i /> Учтена
        </span>
        <span className="mt-key">
          <i className="none" /> Неизвестно: нет текста
        </span>
      </div>
    </>
  )
}

export function AnalysisMicroscope({
  microscope,
  onShowContext,
  onAnalyze,
  analyzing = false,
  analyzeError,
}: AnalysisMicroscopeProps) {
  const [compareOpen, setCompareOpen] = useState(false)
  const { message, sections } = microscope
  const main = sections.filter((section) => !FOLDED_SECTIONS.has(section.key))
  const rest = sections.filter((section) => FOLDED_SECTIONS.has(section.key))
  const propositions = sections.find((section) => section.key === 'proposition')?.annotations ?? []
  const acts = sections.find((section) => section.key === 'dialogue_act')?.annotations ?? []
  const marked = propositions.length ? propositions : main.flatMap((section) => section.annotations)
  const marks = marked.flatMap((annotation, index) => {
    const range = rangeOf(annotation)
    return range ? [{ range, name: propositions.length ? `П${index + 1}` : undefined }] : []
  })
  const hasWords = Boolean(message.text.trim())
  const analyzed =
    sections.some((section) => section.annotations.length > 0) ||
    microscope.evidence_chain.some((stage) => stage.level === 'L1' && stage.items.length > 0)

  return (
    <section className="cs-col" aria-label="Разбор реплики">
      <header className="cs-head">
        <h2>
          Разбор реплики № {message.external_id} <MethodTip tip="analysisMicroscope" />
        </h2>
        {onShowContext ? (
          <button type="button" className="vw-btn sm" onClick={onShowContext}>
            <FileText aria-hidden="true" size={15} /> В контексте
          </button>
        ) : null}
        <p className="ov-note">
          {message.sender_name}, {dateTimeRu(message.sent_at)}
        </p>
        {hasWords ? (
          <button
            type="button"
            className="ov-link"
            onClick={() => {
              void navigator.clipboard?.writeText(message.text)
            }}
          >
            <Copy aria-hidden="true" size={15} />
            Копировать текст
          </button>
        ) : null}
      </header>

      {hasWords ? (
        <MarkedText text={message.text} marks={marks} />
      ) : (
        <p className="cs-notext">
          {message.attachments?.length ? 'Реплика без текста' : '(сообщение без текста)'}
        </p>
      )}
      <MessageAttachments items={message.attachments} />

      {!analyzed ? (
        <div className="cs-start">
          <h3>Базового разбора ещё нет</h3>
          <p>
            После расчёта здесь появятся речевые акты, пропозиции и позиции с точными границами в
            тексте.
          </p>
          {onAnalyze ? (
            <button type="button" className="vw-btn primary" disabled={analyzing} onClick={onAnalyze}>
              <Play aria-hidden="true" size={15} />
              {analyzing ? 'Считаем…' : 'Рассчитать базовый разбор'}
            </button>
          ) : null}
          {analyzeError ? (
            <p className="mt-error" role="alert">
              Расчёт не выполнен: {analyzeError.message}
            </p>
          ) : null}
        </div>
      ) : !hasWords ? (
        <MessageWithoutWords />
      ) : (
        <>
          <div>
            <ul className="cs-obs">
              {main.map((section) => (
                <Observations key={section.key} section={section} />
              ))}
            </ul>
            {rest.length ? (
              <Fold title="Слова, имена и синтаксис">
                <ul className="cs-obs">
                  {rest.map((section) => (
                    <Observations key={section.key} section={section} />
                  ))}
                </ul>
              </Fold>
            ) : null}
          </div>
          <p className="ov-note">
            Числа показывают уверенность правил, а не вероятность. Всё здесь предварительно.
          </p>
          <div className="cs-model">
            <span>
              <small>Кодбук</small> RU v0.1
            </span>
            <span>
              <small>Модель</small> <code>rules-ru-v1</code>
            </span>
            <button
              type="button"
              className="vw-btn sm"
              aria-expanded={compareOpen}
              onClick={() => setCompareOpen((value) => !value)}
            >
              {compareOpen ? 'Скрыть сравнение' : 'Сравнить модели'}
            </button>
            {compareOpen ? (
              <div className="cs-compare">
                <h3>Второй модели пока нет</h3>
                <p>
                  Подключите локальную модель, чтобы увидеть её разметку рядом с правилами.
                  Детерминированная разметка останется отдельной версией.
                </p>
                <div>
                  <b>rules-ru-v1</b>
                  <span>{acts.map(observationText).join(', ') || 'Речевых актов нет'}</span>
                  <span>
                    {countRu(propositions.length, 'пропозиция', 'пропозиции', 'пропозиций')}
                  </span>
                </div>
                <div className="absent">
                  <b>Локальная модель</b>
                  <span>Не подключена</span>
                </div>
              </div>
            ) : null}
          </div>
        </>
      )}
    </section>
  )
}
