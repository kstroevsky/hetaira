import { Plus, Snowflake } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import type {
  AnnotationSet,
  AnnotationSetStatistics,
  AnnotationUnit,
  AnnotationUnitContext,
  GoldTaskJudgment,
  JudgmentAnnotationDraft,
} from '../api/types'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { usePagedItems } from './pagedCollection'
import {
  decisionRu,
  isMarked,
  isToneTask,
  kindRu,
  labelsOf,
  protocolRu,
  SET_STATUS,
  sliceByCodepoints,
  sliceByUtf16FromCodepoints,
  SPLITS,
  type ToneJudgmentPayload,
  utf16Offset,
  validatedTargetSpan,
  valueRu,
} from './ui/annotationLabels'
import { countRu, dateTimeRu, intRu, shareRu } from './ui/formatRu'
import { MethodFigure } from './ui/MethodFrame'
import { ReviewButtons } from './ui/ReviewButtons'
import { revealCard } from './ui/revealCard'
import { Skel, SkeletonBox } from './ui/Skeleton'

const ROLES = {
  reply_target: 'на неё отвечают',
  previous: 'раньше',
  anchor: 'размечается',
  next: 'позже',
} as const
const ANSWERS = {
  PRESENT: 'Есть',
  ABSENT: 'Нет',
  ABSTAIN: 'Не могу решить',
  NOT_ANNOTATED: 'Ещё не решено',
} as const
const SLOTS = { A: 'Аннотатор A', B: 'Аннотатор B', FINAL: 'Итог' } as const
const isDouble = (unit: AnnotationUnit) =>
  Boolean(unit.judgment_progress?.B || unit.strata.double_annotation_required)

type AnnotationDeskProps = {
  sets: AnnotationSet[]
  activeSetId: string
  activeSet: AnnotationSet | undefined
  statistics: AnnotationSetStatistics | undefined
  usesTaskJudgments: boolean
  singleFinal: boolean
  unitContext: AnnotationUnitContext | undefined
  units: AnnotationUnit[]
  unitsLoading: boolean
  selectedUnit: AnnotationUnit | undefined
  tasks: string[]
  kind: string
  label: string
  start: number
  end: number
  annotator: string
  reviewer: string
  slot: 'A' | 'B' | 'FINAL'
  judgmentStatus: 'PRESENT' | 'ABSENT' | 'ABSTAIN'
  draftAnnotations: JudgmentAnnotationDraft[]
  draftError: string
  freezePending: boolean
  annotatePending: boolean
  reviewPending: boolean
  freezeError: Error | null
  contextError: Error | null
  annotateError: Error | null
  reviewError: Error | null
  targetPicker: ReactNode
  onSetChange: (value: string) => void
  onUnitSelect: (unit: AnnotationUnit) => void
  onKindChange: (value: string) => void
  onLabelChange: (value: string) => void
  onStartChange: (value: number) => void
  onEndChange: (value: number) => void
  onAnnotatorChange: (value: string) => void
  onReviewerChange: (value: string) => void
  onSlotChange: (value: 'A' | 'B' | 'FINAL') => void
  onJudgmentStatusChange: (value: 'PRESENT' | 'ABSENT' | 'ABSTAIN') => void
  onAddDraft: () => void
  onRemoveDraft: (draftId: number) => void
  onAnnotate: (payload?: ToneJudgmentPayload) => void
  onReview: (annotationId: string, decision: 'confirmed' | 'disputed' | 'rejected') => void
  onFreeze: () => void
}

function Alert({ what, error }: { what: string; error: Error | null }) {
  return error ? (
    <p className="mt-error" role="alert">
      {what}: {error.message}
    </p>
  ) : null
}

export function AnnotationDesk(props: AnnotationDeskProps) {
  const cardRef = useRef<HTMLElement>(null)
  const [targetStart, setTargetStart] = useState(0)
  const [targetEnd, setTargetEnd] = useState(0)
  useEffect(() => {
    setTargetStart(0)
    setTargetEnd(0)
  }, [props.selectedUnit?.id, props.kind])
  const codepointLen = props.selectedUnit ? Array.from(props.selectedUnit.text).length : 0
  const targetPayload = validatedTargetSpan(targetStart, targetEnd, codepointLen)
  const saveJudgment = () => {
    for (const draft of props.draftAnnotations) {
      if (draft.kind === 'tone_of_thing') {
        draft.value = {
          ...draft.value,
          target_start: targetPayload.target_start,
          target_end: targetPayload.target_end,
        }
      }
    }
    props.onAnnotate(targetPayload)
  }
  return (
    <>
      <DeskToolbar {...props} />
      <Progress {...props} />
      {props.unitsLoading ? <SkeletonBox label="Загружаем реплики…"><Skel h={180} r={8} /></SkeletonBox> : null}
      {props.selectedUnit ? (
        <div className="an-desk">
          <UnitQueue
            {...props}
            onUnitSelect={(unit) => {
              props.onUnitSelect(unit)
              revealCard(cardRef.current)
            }}
          />
          <section aria-label="Реплика в контексте" ref={cardRef}>
            <AnnotationEditor
              {...props}
              unit={props.selectedUnit}
              targetStart={targetStart}
              targetEnd={targetEnd}
              onTargetStart={setTargetStart}
              onTargetEnd={setTargetEnd}
              onSave={saveJudgment}
            />
          </section>
          {props.usesTaskJudgments ? <JudgmentPanel {...props} /> : <ReviewPanel {...props} />}
        </div>
      ) : null}
    </>
  )
}

function DeskToolbar(props: AnnotationDeskProps) {
  const frozen = props.activeSet?.status === 'frozen'
  const early = !frozen && props.statistics?.freeze_ready === false
  return (
    <div className="ov-sec">
      <div className="vw-pickers an-set">
        <label>
          Набор
          <select value={props.activeSetId} onChange={(event) => props.onSetChange(event.target.value)}>
            {props.sets.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}, {SET_STATUS[item.status] ?? item.status}
              </option>
            ))}
          </select>
        </label>
        {props.usesTaskJudgments ? (
          <label>
            Режим
            <select
              value={props.slot}
              onChange={(event) => props.onSlotChange(event.target.value as 'A' | 'B' | 'FINAL')}
            >
              {props.singleFinal ? null : <option value="A">Аннотатор A, вслепую</option>}
              {!props.singleFinal && props.selectedUnit?.judgment_progress?.B ? (
                <option value="B">Аннотатор B, вслепую</option>
              ) : null}
              <option value="FINAL">{props.singleFinal ? 'Один проверяющий' : 'Согласование'}</option>
            </select>
          </label>
        ) : null}
        <button
          className="vw-btn"
          type="button"
          disabled={!props.activeSetId || frozen || early || props.freezePending}
          onClick={props.onFreeze}
        >
          <Snowflake size={15} aria-hidden="true" />{' '}
          {frozen ? 'Набор заморожен' : props.freezePending ? 'Замораживаем…' : 'Заморозить набор'}
        </button>
      </div>
      {early ? (
        <p className="ov-note">Заморозить набор можно, когда у каждой реплики есть итоговое решение.</p>
      ) : null}
      <Alert what="Набор не заморожен" error={props.freezeError} />
    </div>
  )
}

function Progress(props: AnnotationDeskProps) {
  const { statistics, units } = props
  const splits = Object.keys(SPLITS)
    .map((split) => ({ split, items: units.filter((unit) => unit.split === split) }))
    .filter((item) => item.items.length)
  if (!splits.length) return null
  // The unit list is one page; the set statistics cover every unit.
  const counts = statistics?.status_counts
  const total = statistics?.total_units ?? units.length
  const done = counts
    ? (counts.annotated ?? 0) + (counts.reviewed ?? 0)
    : units.filter(isMarked).length
  const agreement = statistics?.agreement.raw_rate
  return (
    <MethodFigure
      title={
        <>
          Размечено {intRu(done)} из {countRu(total, 'реплики', 'реплик', 'реплик')}{' '}
          <MethodTip tip="annotationProtocol" />
        </>
      }
      sub={`Квадрат — реплика, заливка — размечена. ${
        units.some(isDouble) ? 'Жирный контур: её независимо размечают двое.' : ''
      }`}
      cap={
        statistics ? (
          <>
            Итоговых решений: {intRu(statistics.confirmed_units)}.
            {statistics.double_annotation.required
              ? ` Двойная разметка: ${intRu(statistics.double_annotation.completed)} из ${intRu(statistics.double_annotation.required)}. ${
                  agreement == null
                    ? 'Совпадение решений появится после неё.'
                    : `Двое решили одинаково в ${shareRu(agreement)} случаев, без поправки на случайность.`
                }`
              : ''}
            {statistics.difficult_units ? ` Трудных случаев: ${intRu(statistics.difficult_units)}.` : ''}
            {counts?.disputed ? ` Спорных: ${intRu(counts.disputed)}.` : ''}
            {total > units.length
              ? ` Показаны первые ${intRu(units.length)} из ${intRu(total)}.`
              : ''}{' '}
            <MethodTip tip="validationGate" />
          </>
        ) : undefined
      }
    >
      <div className="an-splits">
        {splits.map(({ split, items }) => (
          <div key={split} style={{ flex: `${items.length} 1 130px` }}>
            <p>
              <b>{SPLITS[split]}</b>{' '}
              <span className="ov-note">
                {intRu(items.filter(isMarked).length)} из {intRu(items.length)}
              </span>
            </p>
            <div className="lab-units an-units" aria-hidden="true">
              {items.map((unit) => (
                <i
                  key={unit.id}
                  className={`${isMarked(unit) ? 'accent' : 'empty'}${isDouble(unit) ? ' double' : ''}`}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
    </MethodFigure>
  )
}

function UnitQueue(props: AnnotationDeskProps) {
  const page = usePagedItems(props.units, 8)
  return (
    <section aria-label="Очередь">
      <h2>
        Очередь <small>{intRu(props.statistics?.total_units ?? props.units.length)}</small>
      </h2>
      <div className="vw-picks">
        {page.items.map((unit) => (
          <button
            type="button"
            key={unit.id}
            aria-current={unit.id === props.selectedUnit?.id}
            onClick={() => props.onUnitSelect(unit)}
          >
            <span className="vw-pick-text">
              <span className="mt-serif an-clip">{unit.text}</span>
              <small>
                {(SPLITS[unit.split] ?? unit.split).toLowerCase()}
                {isDouble(unit) ? ', двое' : ''}
                {isMarked(unit) ? ', размечена' : unit.status === 'disputed' ? ', спорная' : ''}
              </small>
            </span>
          </button>
        ))}
      </div>
      <CollectionPagination label="очередь" pagination={page} />
    </section>
  )
}

function toneCensusUnit(props: AnnotationDeskProps): boolean {
  const protocol = String(props.activeSet?.sampling_spec?.judgment_protocol ?? '')
  return protocol === 'single_reader_census_v1' || isToneTask(props.kind)
}

function visibleContextMessages(props: AnnotationDeskProps) {
  const messages = props.unitContext?.messages ?? []
  const nextTurns = Number(props.unitContext?.context_policy?.next_turns ?? 1)
  const hideNext = nextTurns <= 0 && props.kind !== 'tone_reaction_move'
  return hideNext ? messages.filter((message) => message.context_role !== 'next') : messages
}

/** Snap a UTF-16 index onto a Unicode codepoint boundary without splitting surrogate pairs. */
// eslint-disable-next-line react-refresh/only-export-components -- pure helper tested without rendering
export function snapUtf16ToCodepointBoundary(
  text: string,
  utf16Index: number,
  edge: 'start' | 'end',
): number {
  const clamped = Math.max(0, Math.min(text.length, utf16Index))
  if (clamped <= 0 || clamped >= text.length) return clamped
  const current = text.charCodeAt(clamped)
  const previous = text.charCodeAt(clamped - 1)
  const splitsPair =
    current >= 0xdc00 && current <= 0xdfff && previous >= 0xd800 && previous <= 0xdbff
  if (!splitsPair) return clamped
  return edge === 'start' ? clamped - 1 : clamped + 1
}

// eslint-disable-next-line react-refresh/only-export-components -- pure helper tested without rendering
export function codepointIndexFromUtf16Offset(text: string, utf16Index: number): number {
  const snapped = snapUtf16ToCodepointBoundary(text, utf16Index, 'start')
  let utf16 = 0
  let codepoints = 0
  for (const sign of text) {
    if (utf16 >= snapped) break
    utf16 += sign.length
    codepoints += 1
  }
  return codepoints
}

/** Convert a DOM UTF-16 selection into an exact half-open Unicode codepoint range. */
// eslint-disable-next-line react-refresh/only-export-components -- pure helper tested without rendering
export function codepointRangeFromUtf16Offsets(
  text: string,
  utf16Start: number,
  utf16End: number,
): { start: number; end: number } {
  const left = Math.min(utf16Start, utf16End)
  const right = Math.max(utf16Start, utf16End)
  const snappedStart = snapUtf16ToCodepointBoundary(text, left, 'start')
  const snappedEnd = snapUtf16ToCodepointBoundary(text, right, 'end')
  return {
    start: codepointIndexFromUtf16Offset(text, snappedStart),
    end: codepointIndexFromUtf16Offset(text, snappedEnd),
  }
}

function utf16OffsetWithin(root: Node, node: Node, offset: number): number {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  let total = 0
  let current = walker.nextNode()
  while (current) {
    if (current === node) return total + offset
    total += current.textContent?.length ?? 0
    current = walker.nextNode()
  }
  if (node === root) return Math.min(offset, total)
  return total
}

function SelectableCodepointText({
  text,
  start,
  end,
  onRange,
  label,
}: {
  text: string
  start: number
  end: number
  onRange: (start: number, end: number) => void
  label: string
}) {
  const rootRef = useRef<HTMLParagraphElement>(null)
  const signs = Array.from(text)
  const applySelection = () => {
    const selection = window.getSelection()
    const root = rootRef.current
    if (!selection || selection.rangeCount === 0 || selection.isCollapsed || !root) return
    if (!selection.anchorNode || !selection.focusNode) return
    if (!root.contains(selection.anchorNode) || !root.contains(selection.focusNode)) return
    const range = selection.getRangeAt(0)
    const utf16Start = utf16OffsetWithin(root, range.startContainer, range.startOffset)
    const utf16End = utf16OffsetWithin(root, range.endContainer, range.endOffset)
    const next = codepointRangeFromUtf16Offsets(text, utf16Start, utf16End)
    if (next.end > next.start) onRange(next.start, next.end)
  }
  return (
    <p
      ref={rootRef}
      className="mt-serif an-select-text"
      aria-label={label}
      onMouseUp={applySelection}
      onKeyUp={applySelection}
    >
      {signs.map((sign, index) => {
        const selected = end > start && index >= start && index < end
        return (
          <span
            key={`${sign}-${index}`}
            data-codepoint-index={index}
            className={selected ? 'an-selected' : undefined}
            style={selected ? { background: 'rgba(255, 214, 102, 0.55)' } : undefined}
            onClick={() => onRange(index, index + 1)}
          >
            {sign}
          </span>
        )
      })}
    </p>
  )
}

function TargetSpanPicker({
  text,
  start,
  end,
  onStart,
  onEnd,
}: {
  text: string
  start: number
  end: number
  onStart: (value: number) => void
  onEnd: (value: number) => void
}) {
  const signs = Array.from(text)
  const safeEnd = end
  const utf16Start = utf16Offset(text, start)
  const utf16End = utf16Offset(text, safeEnd)
  const preview = sliceByUtf16FromCodepoints(text, start, safeEnd)
  const codepointPreview = sliceByCodepoints(text, start, safeEnd)
  return (
    <section className="ov-sec an-target" aria-label="Цель оценки">
      <h3>
        Цель оценки <small>необязательно, знаки Unicode</small>
      </h3>
      <p className="ov-note">Выделите фрагмент в тексте или задайте границы числами.</p>
      <SelectableCodepointText
        text={text}
        start={start}
        end={safeEnd}
        label="Текст цели оценки"
        onRange={(nextStart, nextEnd) => {
          onStart(nextStart)
          onEnd(nextEnd)
        }}
      />
      <div className="vw-acts an-span">
        <input
          className="vw-in"
          type="number"
          aria-label="Начало цели"
          min={0}
          max={signs.length}
          value={start}
          onChange={(event) => onStart(Number(event.target.value))}
        />
        <input
          className="vw-in"
          type="number"
          aria-label="Конец цели"
          min={0}
          max={signs.length}
          value={safeEnd}
          onChange={(event) => onEnd(Number(event.target.value))}
        />
        <button
          type="button"
          className="vw-btn"
          onClick={() => {
            onStart(0)
            onEnd(0)
          }}
        >
          Без цели
        </button>
      </div>
      <p className="ov-note">
        Кодовые точки {start}–{safeEnd}, UTF-16 {utf16Start}–{utf16End}
      </p>
      {start === 0 && safeEnd === 0 ? (
        <p className="ov-note">Цель не указана.</p>
      ) : (
        <blockquote className="mt-serif">«{preview || codepointPreview || 'пустой фрагмент'}»</blockquote>
      )}
    </section>
  )
}

function AnnotationEditor(
  props: AnnotationDeskProps & {
    unit: AnnotationUnit
    targetStart: number
    targetEnd: number
    onTargetStart: (value: number) => void
    onTargetEnd: (value: number) => void
    onSave: () => void
  },
) {
  const { unit } = props
  const text = Array.from(unit.text)
  const safeEnd = props.end || text.length
  const whole = props.start === 0 && safeEnd === text.length
  const frozen = props.activeSet?.status === 'frozen'
  const saved = props.unitContext?.judgments.find(
    (item) =>
      item.task === props.kind && item.slot === props.slot && item.status !== 'NOT_ANNOTATED',
  )
  const present = !props.usesTaskJudgments || props.judgmentStatus === 'PRESENT'
  const toneUnit = toneCensusUnit(props)
  const protocol = String(props.activeSet?.sampling_spec?.judgment_protocol ?? '')
  const contextMessages = visibleContextMessages(props)
  const showTarget = present && !saved && !frozen && props.kind === 'tone_of_thing'
  return (
    <>
      <h2>Реплика в контексте</h2>
      {toneUnit ? (
        <p className="ov-note">
          {protocolRu(protocol || 'single_reader_census_v1')}. Класс признака и слой выборки читателю
          не показывают.
        </p>
      ) : null}
      <Alert what="Контекст не загрузился" error={props.contextError} />
      {props.unitContext ? (
        <ol className="an-context" aria-label="Соседние реплики">
          {contextMessages.map((message) => (
            <li key={message.message_id} className={message.labelable ? 'here' : undefined}>
              <div className="vw-by">
                <b>{message.sender_name}</b>
                <span>{dateTimeRu(message.sent_at)}</span>
                <span>{ROLES[message.context_role]}</span>
              </div>
              <p>{message.text || 'Без текста'}</p>
            </li>
          ))}
        </ol>
      ) : (
        <ol className="an-context">
          <li className="here">
            <p>{unit.text}</p>
          </li>
        </ol>
      )}
      {present && !saved && !frozen && !toneUnit ? props.targetPicker : null}
      {showTarget ? (
        <TargetSpanPicker
          text={unit.text}
          start={props.targetStart}
          end={props.targetEnd}
          onStart={props.onTargetStart}
          onEnd={props.onTargetEnd}
        />
      ) : null}
      <div className="an-form">
        {present ? (
          <>
            <h3>
              Граница фрагмента{' '}
              <small>
                знаки {props.start}–{safeEnd}
                {whole ? ', вся реплика' : ''}
              </small>
            </h3>
            {showTarget ? null : (
              <SelectableCodepointText
                text={unit.text}
                start={props.start}
                end={safeEnd}
                label="Текст реплики для выделения"
                onRange={(nextStart, nextEnd) => {
                  props.onStartChange(nextStart)
                  props.onEndChange(nextEnd)
                }}
              />
            )}
            <div className="vw-acts an-span">
              <input
                className="vw-in"
                type="number"
                aria-label="Начало"
                min={0}
                max={text.length}
                value={props.start}
                onChange={(event) => props.onStartChange(Number(event.target.value))}
              />
              <input
                className="vw-in"
                type="number"
                aria-label="Конец"
                min={1}
                max={text.length}
                value={safeEnd}
                onChange={(event) => props.onEndChange(Number(event.target.value))}
              />
              <button
                type="button"
                className="vw-btn"
                onClick={() => {
                  props.onStartChange(0)
                  props.onEndChange(text.length)
                }}
              >
                Весь текст
              </button>
            </div>
            {whole ? null : (
              <blockquote className="mt-serif">
                «{text.slice(props.start, safeEnd).join('') || 'пустой фрагмент'}»
              </blockquote>
            )}
          </>
        ) : null}
        <div className="vw-form an-fields">
          <label>
            Что размечаем
            <select value={props.kind} onChange={(event) => props.onKindChange(event.target.value)}>
              {props.tasks.map((task) => (
                <option value={task} key={task}>
                  {kindRu(task)}
                </option>
              ))}
            </select>
          </label>
          {props.usesTaskJudgments ? (
            <label>
              Есть ли это в реплике
              <select
                value={props.judgmentStatus}
                onChange={(event) =>
                  props.onJudgmentStatusChange(event.target.value as 'PRESENT' | 'ABSENT' | 'ABSTAIN')
                }
              >
                {(['PRESENT', 'ABSENT', 'ABSTAIN'] as const).map((status) => (
                  <option key={status} value={status}>
                    {ANSWERS[status]}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {present ? (
            <label>
              Метка
              <select value={props.label} onChange={(event) => props.onLabelChange(event.target.value)}>
                {labelsOf(props.kind).map(([code, name]) => (
                  <option key={code} value={code}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        {props.draftAnnotations.length ? (
          <ul className="an-drafts" aria-label="Фрагменты этого решения">
            {props.draftAnnotations.map((draft) => (
              <li key={draft.draft_id}>
                <b>{valueRu(draft.kind, draft.value)}</b>
                <span className="mt-serif">
                  «{text.slice(draft.spans[0]?.start_codepoint, draft.spans[0]?.end_codepoint).join('')}»
                </span>
                <button type="button" className="ov-link" onClick={() => props.onRemoveDraft(draft.draft_id)}>
                  Убрать
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        <div className="vw-acts">
          <button
            type="button"
            className="vw-btn primary"
            onClick={props.onSave}
            disabled={props.annotatePending || Boolean(saved) || frozen}
          >
            Сохранить решение
          </button>
          {props.usesTaskJudgments && present && !saved && !frozen ? (
            <button type="button" className="vw-btn" onClick={props.onAddDraft}>
              <Plus size={15} aria-hidden="true" /> Ещё один фрагмент
            </button>
          ) : null}
        </div>
        {frozen ? (
          <p className="ov-note">Набор заморожен, менять его нельзя.</p>
        ) : saved ? (
          <p className="ov-note">
            Это решение уже сохранено, изменить его нельзя. Выберите, что разметить дальше.
          </p>
        ) : props.draftAnnotations.length ? (
          <p className="ov-note">Сохранятся только фрагменты из списка.</p>
        ) : null}
        {props.draftError ? (
          <p className="mt-error" role="alert">
            {props.draftError}
          </p>
        ) : null}
        <Alert what="Решение не сохранено" error={props.annotateError} />
      </div>
    </>
  )
}

function ReviewPanel(props: AnnotationDeskProps) {
  const annotations = props.selectedUnit?.annotations ?? []
  return (
    <section aria-label="Проверка">
      <h2>Проверка</h2>
      <div className="vw-form">
        <label>
          Аннотатор
          <input
            className="vw-in"
            value={props.annotator}
            onChange={(event) => props.onAnnotatorChange(event.target.value)}
          />
        </label>
        <label>
          Проверяющий
          <input
            className="vw-in"
            value={props.reviewer}
            onChange={(event) => props.onReviewerChange(event.target.value)}
          />
        </label>
      </div>
      {annotations.length ? (
        <ul className="an-tasks">
          {annotations.map((annotation) => (
            <li key={annotation.id}>
              <b>{kindRu(annotation.kind)}</b>
              <span>{valueRu(annotation.kind, annotation.value)}</span>
              {annotation.review ? (
                <small>{decisionRu(annotation.review)}</small>
              ) : (
                <ReviewButtons
                  disabled={props.reviewPending}
                  onDecide={(decision) => props.onReview(annotation.id, decision)}
                />
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p>Решений об этой реплике ещё нет.</p>
      )}
      <Alert what="Проверка не сохранена" error={props.reviewError} />
      <p className="an-blind">
        Чтобы заморозить набор, нужно подтвердить решение по каждой реплике.
      </p>
    </section>
  )
}

function JudgmentPanel(props: AnnotationDeskProps) {
  const judgments = props.unitContext?.judgments ?? []
  const final = props.slot === 'FINAL'
  return (
    <section aria-label="Решения">
      <h2>{final ? 'Решения и итог' : 'Ваши решения'}</h2>
      <ul className="an-tasks">
        {props.tasks.map((task) => {
          const made = judgments.filter((item) => item.task === task && item.status !== 'NOT_ANNOTATED')
          const progress = props.statistics?.task_completion?.[task]
          return (
            <li key={task}>
              <span className="an-task">
                <i className={made.some((item) => item.slot === props.slot) ? 'done' : undefined} />
                {kindRu(task)}
                {progress ? (
                  <small>
                    {intRu(progress.completed)} из {intRu(progress.required)}
                  </small>
                ) : null}
              </span>
              {made.map((item) => (
                <small key={item.id}>{judgmentRu(item, final)}</small>
              ))}
            </li>
          )
        })}
      </ul>
      <p className="ov-note">
        {props.statistics?.task_completion ? 'Числа справа — итоговые решения по всему набору.' : ''}
      </p>
      <div className="vw-form">
        <label>
          {final ? 'Кто согласует' : SLOTS[props.slot]}
          <input
            className="vw-in"
            value={final ? props.reviewer : props.annotator}
            onChange={(event) =>
              final
                ? props.onReviewerChange(event.target.value)
                : props.onAnnotatorChange(event.target.value)
            }
          />
        </label>
      </div>
      <p className="an-blind">
        {!final
          ? 'Слепой режим: решения второго аннотатора и итог скрыты, чтобы вы не подстраивались.'
          : props.singleFinal
            ? 'Набор размечает один человек, поэтому проверить совпадение решений нельзя.'
            : 'Итог можно записать, когда готовы все независимые решения. Согласовать должен третий человек.'}
      </p>
    </section>
  )
}

function judgmentRu(item: GoldTaskJudgment, withAuthor: boolean): string {
  const labels = item.annotations.map((annotation) => valueRu(annotation.kind, annotation.value))
  const answer = `${ANSWERS[item.status]}${labels.length ? `: ${labels.join(', ')}` : ''}`
  return withAuthor
    ? `${SLOTS[item.slot]}${item.annotator ? ` (${item.annotator})` : ''}. ${answer}`
    : answer
}
