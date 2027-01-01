import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'

import type { AnnotationSet, AnnotationUnit, AnnotationUnitContext } from '../api/types'
import { AnnotationDesk } from './AnnotationDesk'
import {
  codepointIndexFromUtf16,
  isToneTask,
  KINDS,
  kindRu,
  labelsOf,
  NON_TONE_KINDS,
  protocolRu,
  sliceByCodepoints,
  sliceByUtf16FromCodepoints,
  TONE_TASKS,
  utf16Offset,
} from './ui/annotationLabels'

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

function unit(text: string, extra: Partial<AnnotationUnit> = {}): AnnotationUnit {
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
    ...extra,
  }
}

function context(
  text: string,
  nextTurns: number,
  extraMessages: AnnotationUnitContext['messages'] = [],
): AnnotationUnitContext {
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
    episode_size: 2,
    context_policy: { next_turns: nextTurns, previous_turns: 1 },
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
      ...extraMessages,
    ],
    judgments: [],
  }
}

const noop = () => undefined

const NON_TONE_SET: AnnotationSet = {
  ...TONE_SET,
  id: 'set-gold',
  name: 'обычная разметка',
  codebook_key: 'gold-ru',
  sampling_spec: {
    judgment_protocol: 'single_final_reference_v1',
    required_tasks: ['dialogue_act'],
  },
}

function renderDesk(
  selected: AnnotationUnit,
  unitContext: AnnotationUnitContext,
  kind: string,
  tasks: string[] = [...TONE_TASKS],
  extra: {
    activeSet?: AnnotationSet
    onAnnotate?: (payload?: { target_start: number | null; target_end: number | null }) => void
  } = {},
) {
  const activeSet = extra.activeSet ?? TONE_SET
  return render(
    <AnnotationDesk
      sets={[activeSet]}
      activeSetId={activeSet.id}
      activeSet={activeSet}
      statistics={undefined}
      usesTaskJudgments
      singleFinal
      unitContext={unitContext}
      units={[selected]}
      unitsLoading={false}
      selectedUnit={selected}
      tasks={tasks}
      kind={kind}
      label={labelsOf(kind)[0]?.[0] ?? ''}
      start={0}
      end={Array.from(selected.text).length}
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
      onStartChange={noop}
      onEndChange={noop}
      onAnnotatorChange={noop}
      onReviewerChange={noop}
      onSlotChange={noop}
      onJudgmentStatusChange={noop}
      onAddDraft={noop}
      onRemoveDraft={noop}
      onAnnotate={extra.onAnnotate ?? noop}
      onReview={noop}
      onFreeze={noop}
    />,
  )
}

it('names every tone task and the census protocol in Russian', () => {
  expect(TONE_TASKS).toHaveLength(11)
  for (const task of TONE_TASKS) {
    expect(isToneTask(task)).toBe(true)
    expect(kindRu(task)).not.toBe(task)
    expect(labelsOf(task).length).toBeGreaterThan(0)
  }
  expect(protocolRu('single_reader_census_v1')).toBe('Перепись одного читателя')
  expect(labelsOf('tone_key').map(([code]) => code)).toContain('всерьёз')
  expect(labelsOf('tone_to_person').map(([code]) => code)).toContain('тепло')
  expect(labelsOf('tone_of_thing').map(([code]) => code)).toContain('хорошо')
  expect(labelsOf('tone_attitude').map(([code]) => code)).toContain('judgement')
  expect(labelsOf('tone_engagement').map(([code]) => code)).toContain('hedge')
  expect(labelsOf('tone_reaction_move').map(([code]) => code)).toContain('laugh_along')
})

it('converts Unicode codepoints and UTF-16 around an astral emoji', () => {
  const text = 'ок😀да'
  expect(Array.from(text)).toHaveLength(5)
  expect(text.length).toBe(6)
  expect(utf16Offset(text, 2)).toBe(2)
  expect(utf16Offset(text, 3)).toBe(4)
  expect(codepointIndexFromUtf16(text, 4)).toBe(3)
  expect(sliceByCodepoints(text, 2, 3)).toBe('😀')
  expect(sliceByUtf16FromCodepoints(text, 2, 3)).toBe('😀')
  expect(text.slice(2, 3)).not.toBe('😀')
})

it('hides strata, cue class, and the next turn on a census unit', () => {
  const selected = unit('Стенд готов.')
  renderDesk(
    selected,
    context('Стенд готов.', 0, [
      {
        message_id: 'msg-2',
        sender_id: 'p2',
        sender_name: 'Борис',
        sent_at: '2024-03-01T12:01:00Z',
        text: 'Следующий ход не для чтения ключа.',
        context_role: 'next',
        labelable: false,
      },
    ]),
    'tone_key',
  )
  expect(
    screen.getByText(
      'Перепись одного читателя. Класс признака и слой выборки читателю не показывают.',
    ),
  ).toBeTruthy()
  expect(screen.queryByText('Следующий ход не для чтения ключа.')).toBeNull()
  expect(screen.queryByText('play')).toBeNull()
  expect(screen.queryByText('sharp')).toBeNull()
  expect(screen.queryByText(/cue_class/)).toBeNull()
  expect(screen.queryByText('На какую реплику отвечает')).toBeNull()
  expect(screen.getByRole('option', { name: 'Всерьёз' })).toBeTruthy()
  expect(screen.getByRole('option', { name: 'Ключ чтения' })).toBeTruthy()
})

it('keeps the next turn for tone_reaction_move and offers a target span picker', () => {
  const selected = unit('ок😀да')
  renderDesk(
    selected,
    {
      ...context('ок😀да', 1, [
        {
          message_id: 'msg-2',
          sender_id: 'p2',
          sender_name: 'Борис',
          sent_at: '2024-03-01T12:01:00Z',
          text: 'Смех вместе после шутки.',
          context_role: 'next',
          labelable: false,
        },
      ]),
      context_policy: { next_turns: 1 },
    },
    'tone_reaction_move',
  )
  expect(screen.getByText('Смех вместе после шутки.')).toBeTruthy()
  expect(screen.getByRole('option', { name: 'Смех вместе' })).toBeTruthy()

  cleanup()
  renderDesk(selected, context('ок😀да', 0), 'tone_of_thing')
  expect(screen.getByLabelText('Цель оценки')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Начало цели'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Конец цели'), { target: { value: '3' } })
  expect(screen.getByText('«😀»')).toBeTruthy()
  expect(screen.getByText('Кодовые точки 2–3, UTF-16 2–4')).toBeTruthy()
})

it('lifts the Unicode target span into the saved judgment payload', () => {
  const selected = unit('ок😀да')
  const saved: Array<{ target_start: number | null; target_end: number | null }> = []
  renderDesk(selected, context('ок😀да', 0), 'tone_of_thing', [...TONE_TASKS], {
    onAnnotate: (payload) => {
      if (payload) saved.push(payload)
    },
  })
  fireEvent.change(screen.getByLabelText('Начало цели'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Конец цели'), { target: { value: '3' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  expect(saved).toHaveLength(1)
  expect(saved[0]?.target_start).toBe(2)
  expect(saved[0]?.target_end).toBe(3)
})

it('keeps non-tone KINDS fallback and reply-target controls on a gold set', () => {
  expect(Object.keys(KINDS).sort()).toEqual(Object.keys(NON_TONE_KINDS).sort())
  expect(Object.keys(KINDS)).not.toContain('tone_key')
  expect('tone_key' in KINDS).toBe(true)
  const selected = unit('Стенд готов.', { split: 'train' as AnnotationUnit['split'] })
  renderDesk(
    selected,
    {
      ...context('Стенд готов.', 1),
      annotation_set_id: NON_TONE_SET.id,
      split: 'train' as AnnotationUnitContext['split'],
    },
    'dialogue_act',
    ['dialogue_act', 'tone_key'],
    { activeSet: NON_TONE_SET },
  )
  expect(screen.getByText('На какую реплику отвечает')).toBeTruthy()
  expect(
    screen.queryByText(
      'Перепись одного читателя. Класс признака и слой выборки читателю не показывают.',
    ),
  ).toBeNull()
  expect(screen.getByRole('option', { name: 'Речевой акт' })).toBeTruthy()
})
