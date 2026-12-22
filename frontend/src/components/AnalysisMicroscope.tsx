import { ChevronDown, ChevronRight, Copy, GitCompareArrows, Paperclip } from 'lucide-react'
import { useMemo, useState } from 'react'

import type { Annotation, Microscope } from '../api/types'
import { MethodTip } from './MethodTip'

type AnalysisMicroscopeProps = {
  microscope: Microscope
  onShowContext?: () => void
}

const labelTranslations: Record<string, string> = {
  QUESTION: 'Запрос информации',
  PROPOSE: 'Предложение плана действий',
  AGREE: 'Согласие',
  DISAGREE: 'Возражение',
  COMMIT: 'Обязательство',
  ACKNOWLEDGE: 'Сигнал понимания',
  ASSERT: 'Утверждение',
  UNCERTAIN: 'Неуверенность',
  COMMITTED: 'Приверженность утверждению',
  REASON_GIVING: 'Обоснование',
  ACKNOWLEDGED: 'Получено и замечено',
  CLARIFICATION_REQUESTED: 'Запрошено уточнение',
  REPAIRED: 'Исправление понимания',
  support: 'Поддержка целевой пропозиции',
  oppose: 'Возражение против целевой пропозиции',
  suspend: 'Позиция не принята и не отвергнута',
}

function annotationLabel(annotation: Annotation): string {
  const label = String(
    annotation.value.label ??
      annotation.value.position ??
      annotation.value.text ??
      annotation.kind,
  )
  return labelTranslations[label] ?? label
}

function AttachmentPills({
  attachments,
}: {
  attachments: Microscope['message']['attachments']
}) {
  if (!attachments || attachments.length === 0) return null
  return (
    <div className="attachment-pill-row">
      {attachments.map((att, idx) => (
        <span
          key={`${att.label}:${idx}`}
          className={att.included ? 'attachment-pill' : 'attachment-pill missing'}
        >
          <Paperclip aria-hidden="true" size={11} />
          {att.label}
        </span>
      ))}
    </div>
  )
}

function EvidenceText({ microscope }: { microscope: Microscope }) {
  const ranges = useMemo(() => {
    const output: Array<{ start: number; end: number; kind: string; propIndex?: number }> = []
    let propOrdinal = 0
    // Prefer proposition spans for numbered П1/П2 inline underlines (matching design 06)
    for (const section of microscope.sections) {
      const isPropSection =
        section.key.toLowerCase().includes('proposition') ||
        section.title.toLowerCase().includes('пропозиц')
      for (const annotation of section.annotations) {
        const evidence = annotation.evidence[0]
        if (evidence?.start_codepoint !== undefined && evidence.end_codepoint !== undefined) {
          if (isPropSection) {
            propOrdinal += 1
          }
          output.push({
            start: evidence.start_codepoint,
            end: evidence.end_codepoint,
            kind: isPropSection ? 'proposition' : section.key,
            propIndex: isPropSection ? propOrdinal : undefined,
          })
        }
      }
    }
    // If propositions exist, prioritize their clean non-overlapping underlines; otherwise use other spans
    const propOnly = output.filter((r) => r.propIndex !== undefined)
    const chosen = propOnly.length > 0 ? propOnly : output
    return chosen
      .sort((a, b) => a.start - b.start || b.end - a.end)
      .filter(
        (range, index, all) =>
          index === 0 ||
          range.start !== all[index - 1].start ||
          range.end !== all[index - 1].end,
      )
  }, [microscope])
  const text = microscope.message.text
  const attachments = microscope.message.attachments ?? []
  if (!text.trim()) {
    return attachments.length > 0 ? (
      <AttachmentPills attachments={attachments} />
    ) : (
      <p className="empty-media-note">(сообщение без текста)</p>
    )
  }
  if (!ranges.length) {
    return (
      <>
        <p className="hx-microscope-prose">{text}</p>
        <AttachmentPills attachments={attachments} />
      </>
    )
  }
  const codepoints = Array.from(text)
  const parts: React.ReactNode[] = []
  let cursor = 0
  for (const range of ranges) {
    const start = Math.max(0, Math.min(range.start, codepoints.length))
    const end = Math.max(start, Math.min(range.end, codepoints.length))
    if (start < cursor) continue
    if (start > cursor) parts.push(codepoints.slice(cursor, start).join(''))
    if (end > start) {
      parts.push(
        <mark
          className={range.propIndex ? 'hx-prop-mark' : `highlight ${range.kind}`}
          key={`${start}-${end}`}
        >
          {codepoints.slice(start, end).join('')}
          {range.propIndex ? <sup className="hx-prop-sup">П{range.propIndex}</sup> : null}
        </mark>,
      )
    }
    cursor = end
  }
  if (cursor < codepoints.length) parts.push(codepoints.slice(cursor).join(''))
  return (
    <>
      <p className="hx-microscope-prose">{parts}</p>
      <AttachmentPills attachments={attachments} />
    </>
  )
}

export function AnalysisMicroscope({ microscope, onShowContext }: AnalysisMicroscopeProps) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set())
  const [compareOpen, setCompareOpen] = useState(false)
  const toggle = (key: string) => {
    setCollapsed((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }
  return (
    <section className="microscope-pane hx-microscope-editorial" aria-label="Микроскоп анализа">
      <div className="hx-microscope-head">
        <div>
          <h2 className="method-heading">
            Микроскоп анализа <MethodTip tip="analysisMicroscope" />
          </h2>
          <p className="hx-microscope-byline">
            <span className="message-id">ID: {microscope.message.external_id}</span>
            <span>·</span>
            <span>{microscope.message.sender_name}</span>
            <span>·</span>
            <span>{new Date(microscope.message.sent_at).toLocaleString('ru-RU')}</span>
            <span>·</span>
            <code className="hx-microscope-hash">SHA-256 {microscope.text_hash.slice(0, 10)}…</code>
          </p>
        </div>
        <div className="hx-microscope-actions">
          <button
            className="plain-icon"
            type="button"
            aria-label="Копировать текст"
            onClick={() => {
              void navigator.clipboard?.writeText(microscope.message.text)
            }}
          >
            <Copy size={15} />
          </button>
          <button type="button" className="secondary-small" onClick={onShowContext}>
            Показать в контексте
          </button>
        </div>
      </div>

      <div className="hx-source-desk">
        <EvidenceText microscope={microscope} />
      </div>

      <div className="hx-obs-list">
        {microscope.sections.map((section) => {
          const isCollapsed = collapsed.has(section.key)
          const isPropSection =
            section.key.toLowerCase().includes('proposition') ||
            section.title.toLowerCase().includes('пропозиц')
          return (
            <section className="hx-obs-row" key={section.key}>
              <button
                className="hx-obs-head"
                type="button"
                aria-expanded={!isCollapsed}
                onClick={() => toggle(section.key)}
              >
                {isCollapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
                <span className="hx-obs-title">{section.title}</span>
                {section.annotations.length > 0 ? (
                  <span className="hx-obs-cnt">{section.annotations.length}</span>
                ) : null}
              </button>
              {isCollapsed ? null : (
                <div className="hx-obs-body">
                  {section.annotations.length ? (
                    isPropSection ? (
                      <div className="hx-obs-props">
                        {section.annotations.map((annotation, index) => {
                          const ev = annotation.evidence[0]
                          return (
                            <div className="hx-obs-prop-item" key={annotation.id}>
                              <b className="hx-obs-prop-tag">П{index + 1}</b>
                              <span className="hx-obs-prop-conf">
                                {annotation.raw_confidence?.toFixed(2) ?? '—'}
                              </span>
                              {ev?.start_codepoint !== undefined && ev.end_codepoint !== undefined ? (
                                <span className="hx-obs-prop-span">
                                  знаки {ev.start_codepoint}–{ev.end_codepoint}
                                </span>
                              ) : null}
                              <span className="hx-obs-prop-text">{annotationLabel(annotation)}</span>
                            </div>
                          )
                        })}
                      </div>
                    ) : (
                      <div className="hx-obs-chips">
                        {section.annotations.map((annotation) => (
                          <span className="hx-obs-chip" key={annotation.id}>
                            <span>{annotationLabel(annotation)}</span>
                            {annotation.raw_confidence !== null &&
                            annotation.raw_confidence !== undefined ? (
                              <small>{annotation.raw_confidence.toFixed(2)}</small>
                            ) : null}
                          </span>
                        ))}
                      </div>
                    )
                  ) : (
                    <span className="hx-obs-empty">Наблюдений нет</span>
                  )}
                </div>
              )}
            </section>
          )
        })}
      </div>

      <p className="hx-obs-disclaimer">
        Числа показывают уверенность правил, а не вероятность. Все наблюдения предварительны.
      </p>

      <div className="microscope-footer hx-microscope-footer">
        <label>
          Кодбук
          <select defaultValue="ru-v0.1">
            <option value="ru-v0.1">RU v0.1</option>
          </select>
        </label>
        <label>
          Модель
          <select defaultValue="rules">
            <option value="rules">rules-ru-v1</option>
          </select>
        </label>
        <button type="button" className="secondary-small" onClick={() => setCompareOpen((value) => !value)}>
          <GitCompareArrows size={14} /> Сравнить модели
        </button>
      </div>
      {compareOpen ? (
        <div className="compare-notice">
          Подключите локальный или generic HTTP backend, чтобы сопоставить результаты.
          Детерминированная разметка остаётся отдельной версией.
        </div>
      ) : null}
    </section>
  )
}
