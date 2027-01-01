import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it } from 'vitest'

import type { AnnotationSet, AnnotationUnit, AnnotationUnitContext } from '../api/types'
import {
  AnnotationDesk,
  codepointRangeFromUtf16Offsets,
} from './AnnotationDesk'
import { labelsOf, TONE_TASKS } from './ui/annotationLabels'

afterEach(() => {
  cleanup()
})

const TONE_SET: AnnotationSet = {
  id: 'set-tone',
  corpus_id: 'c1',
  snapshot_id: 'snap-1',
  name: 'перепись тона',
  language: 'ru',
  codebook_key: 'tone-ru',
  codebook_version: '0.2.0',
  codebook_artifact_hash: 'a'.repeat(64),
  status: 'draft',
  target_size: 1,
  sampling_spec: {
    judgment_protocol: 'single_reader_census_v1',
    context_policy: { next_turns: 0 },
  },
  manifest_hash: null,
  frozen_at: null,
  created_at: '2026-01-01T00:00:00Z',
}

function unit(text: string): AnnotationUnit {
  return {
    id: 'unit-1',
    ordinal: 1,
    object_type: 'message',
    object_id: 'msg-1',
    revision_id: 'rev-1',
    group_id: 'g1',
    split: 'census' as AnnotationUnit['split'],
    strata: { cell: 'play', cue_class: 'play' },
    status: 'pending',
    sender_id: 'p1',
    sent_at: '2024-03-01T12:00:00Z',
    text,
    text_hash: 'b'.repeat(64),
    annotations: [],
  }
}

function context(text: string): AnnotationUnitContext {
  return {
    unit_id: 'unit-1',
    annotation_set_id: 'set-tone',
    split: 'census' as AnnotationUnitContext['split'],
    strata: { cell: 'sharp', cue_class: 'sharp' },
    slot: 'FINAL',
    blind: true,
    anchor_message_id: 'msg-1',
    anchor_conversation_id: 'conv-1',
    anchor_revision_id: 'rev-1',
    episode_id: 'ep-1',
    episode_size: 1,
    context_policy: { next_turns: 0, previous_turns: 1 },
    messages: [
      {
        message_id: 'msg-1',
        sender_id: 'p1',
        sender_name: 'Аня',
        sent_at: '2024-03-01T12:00:00Z',
        text,
        context_role: 'anchor',
        labelable: true,
      },
    ],
    judgments: [],
  }
}

const noop = () => undefined

function StatefulDesk({ text, kind }: { text: string; kind: string }) {
  const selected = unit(text)
  const [start, setStart] = useState(0)
  const [end, setEnd] = useState(Array.from(text).length)
  return (
    <AnnotationDesk
      sets={[TONE_SET]}
      activeSetId={TONE_SET.id}
      activeSet={TONE_SET}
      statistics={undefined}
      usesTaskJudgments
      singleFinal
      unitContext={context(text)}
      units={[selected]}
      unitsLoading={false}
      selectedUnit={selected}
      tasks={[...TONE_TASKS]}
      kind={kind}
      label={labelsOf(kind)[0]?.[0] ?? ''}
      start={start}
      end={end}
      annotator="владелец"
      reviewer="владелец"
      slot="FINAL"
      judgmentStatus="PRESENT"
      draftAnnotations={[]}
      draftError=""
      freezePending={false}
      annotatePending={false}
      reviewPending={false}
      freezeError={null}
      contextError={null}
      annotateError={null}
      reviewError={null}
      targetPicker={<div>На какую реплику отвечает</div>}
      onSetChange={noop}
      onUnitSelect={noop}
      onKindChange={noop}
      onLabelChange={noop}
      onStartChange={setStart}
      onEndChange={setEnd}
      onAnnotatorChange={noop}
      onReviewerChange={noop}
      onSlotChange={noop}
      onJudgmentStatusChange={noop}
      onAddDraft={noop}
      onRemoveDraft={noop}
      onAnnotate={noop}
      onReview={noop}
      onFreeze={noop}
    />
  )
}

it('maps UTF-16 selection offsets across an emoji onto exact codepoints 0..13', () => {
  const text = 'спасибо 😀 всё'
  expect(Array.from(text)).toHaveLength(13)
  expect(text.length).toBe(14)
  expect(codepointRangeFromUtf16Offsets(text, 0, text.length)).toEqual({ start: 0, end: 13 })
  const emojiUtf16 = text.indexOf('😀')
  expect(codepointRangeFromUtf16Offsets(text, emojiUtf16, emojiUtf16 + 2)).toEqual({
    start: 8,
    end: 9,
  })
  expect(codepointRangeFromUtf16Offsets(text, emojiUtf16 + 1, emojiUtf16 + 1)).toEqual({
    start: 8,
    end: 9,
  })
  const afterEmoji = emojiUtf16 + 2
  expect(codepointRangeFromUtf16Offsets(text, afterEmoji, text.length)).toEqual({
    start: 9,
    end: 13,
  })
  expect(text.slice(8, 9)).not.toBe('😀')
})

it('lets a click on the token after an emoji set the target codepoint range', () => {
  const text = 'спасибо 😀 всё'
  render(<StatefulDesk text={text} kind="tone_of_thing" />)
  const picker = screen.getByLabelText('Текст цели оценки')
  const afterEmoji = picker.querySelector('[data-codepoint-index="9"]')
  expect(afterEmoji?.textContent).toBe(' ')
  fireEvent.click(afterEmoji!)
  expect((screen.getByLabelText('Начало цели') as HTMLInputElement).value).toBe('9')
  expect((screen.getByLabelText('Конец цели') as HTMLInputElement).value).toBe('10')
  fireEvent.click(picker.querySelector('[data-codepoint-index="8"]')!)
  expect((screen.getByLabelText('Начало цели') as HTMLInputElement).value).toBe('8')
  expect((screen.getByLabelText('Конец цели') as HTMLInputElement).value).toBe('9')
  expect(screen.getByText('«😀»')).toBeTruthy()
  expect(screen.getByText('Кодовые точки 8–9, UTF-16 8–10')).toBeTruthy()
})

it('keeps numeric target inputs as a keyboard fallback after highlight', () => {
  render(<StatefulDesk text="спасибо 😀 всё" kind="tone_of_thing" />)
  fireEvent.change(screen.getByLabelText('Начало цели'), { target: { value: '0' } })
  fireEvent.change(screen.getByLabelText('Конец цели'), { target: { value: '13' } })
  expect(screen.getByText('Кодовые точки 0–13, UTF-16 0–14')).toBeTruthy()
})

it('syncs fragment numeric inputs when a non-target token is clicked', () => {
  render(<StatefulDesk text="спасибо 😀 всё" kind="tone_key" />)
  const surface = screen.getByLabelText('Текст реплики для выделения')
  fireEvent.click(surface.querySelector('[data-codepoint-index="10"]')!)
  expect((screen.getByLabelText('Начало') as HTMLInputElement).value).toBe('10')
  expect((screen.getByLabelText('Конец') as HTMLInputElement).value).toBe('11')
})

it('reads a drag selection through window.getSelection and stores codepoints', () => {
  const text = 'спасибо 😀 всё'
  render(<StatefulDesk text={text} kind="tone_of_thing" />)
  const picker = screen.getByLabelText('Текст цели оценки')
  const startNode = picker.querySelector('[data-codepoint-index="8"]')?.firstChild
  const endNode = picker.querySelector('[data-codepoint-index="12"]')?.firstChild
  expect(startNode).toBeTruthy()
  expect(endNode).toBeTruthy()
  const range = document.createRange()
  range.setStart(startNode!, 0)
  range.setEnd(endNode!, endNode!.textContent?.length ?? 1)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
  fireEvent.mouseUp(picker)
  expect((screen.getByLabelText('Начало цели') as HTMLInputElement).value).toBe('8')
  expect((screen.getByLabelText('Конец цели') as HTMLInputElement).value).toBe('13')
})
