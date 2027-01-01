import type { AnnotationUnit } from '../../api/types'
import { actRu } from './methodLabels'

/** Tasks a person can mark, and the labels the codebook allows for each of them. */
export const TONE_TASKS = [
  'tone_key',
  'tone_to_person',
  'tone_of_thing',
  'tone_acts',
  'tone_engagement',
  'tone_politeness',
  'tone_attitude',
  'tone_reaction_move',
  'tone_voice',
  'tone_frame',
  'tone_sticker_move',
] as const

export const NON_TONE_KINDS: Record<string, string> = {
  dialogue_act: 'Речевой акт',
  proposition: 'Утверждение',
  stance: 'Позиция',
  epistemic_state: 'Уверенность',
  grounding: 'Общее понимание',
  argumentation: 'Аргументация',
  reply_target: 'На что отвечает',
  discourse_relation: 'Связь с репликой',
}

export const TONE_TASK_LABELS: Record<string, string> = {
  tone_key: 'Ключ чтения',
  tone_to_person: 'К человеку',
  tone_of_thing: 'Оценка предмета',
  tone_acts: 'Речевые акты',
  tone_engagement: 'Вовлечение',
  tone_politeness: 'Вежливость',
  tone_attitude: 'Подтип отношения',
  tone_reaction_move: 'Ход реакции',
  tone_voice: 'Голос',
  tone_frame: 'Рамка',
  tone_sticker_move: 'Ход стикера',
}

const ALL_KIND_LABELS: Record<string, string> = { ...NON_TONE_KINDS, ...TONE_TASK_LABELS }

/** `in` includes tone tasks so census required_tasks stay known; Object.keys stays non-tone. */
export const KINDS: Record<string, string> = new Proxy(NON_TONE_KINDS, {
  get(target, prop, receiver) {
    if (typeof prop === 'string' && prop in ALL_KIND_LABELS) return ALL_KIND_LABELS[prop]
    return Reflect.get(target, prop, receiver)
  },
  has(_target, prop) {
    return typeof prop === 'string' && prop in ALL_KIND_LABELS
  },
  ownKeys() {
    return Reflect.ownKeys(NON_TONE_KINDS)
  },
  getOwnPropertyDescriptor(target, prop) {
    if (typeof prop === 'string' && prop in NON_TONE_KINDS) {
      return Reflect.getOwnPropertyDescriptor(target, prop)
    }
    if (typeof prop === 'string' && prop in TONE_TASK_LABELS) {
      return {
        configurable: true,
        enumerable: false,
        value: TONE_TASK_LABELS[prop],
        writable: false,
      }
    }
    return Reflect.getOwnPropertyDescriptor(target, prop)
  },
})

export const PROTOCOLS: Record<string, string> = {
  single_reader_census_v1: 'Перепись одного читателя',
  single_final_reference_v1: 'Один итоговый читатель',
  blind_ab_final_v1: 'Слепая двойная разметка',
  legacy_review: 'Проверка',
}

export const isToneTask = (kind: string) => (TONE_TASKS as readonly string[]).includes(kind)

export const protocolRu = (protocol: string) => PROTOCOLS[protocol] ?? protocol

/** Backend spans are Unicode codepoints; the DOM slices UTF-16 code units. */
export function utf16Offset(text: string, codepointIndex: number): number {
  return Array.from(text).slice(0, Math.max(0, codepointIndex)).join('').length
}

export function codepointIndexFromUtf16(text: string, utf16Index: number): number {
  return Array.from(text.slice(0, Math.max(0, utf16Index))).length
}

export function sliceByCodepoints(text: string, start: number, end: number): string {
  return Array.from(text).slice(start, end).join('')
}

export function sliceByUtf16FromCodepoints(text: string, start: number, end: number): string {
  return text.slice(utf16Offset(text, start), utf16Offset(text, end))
}

const LABELS: Record<string, Array<[string, string]>> = {
  dialogue_act: ['ASSERT', 'QUESTION', 'PROPOSE', 'AGREE', 'DISAGREE', 'COMMIT', 'ACKNOWLEDGE'].map(
    (code) => [code, actRu(code)],
  ),
  proposition: [
    ['claim', 'Тезис'],
    ['proposal', 'Предложение'],
  ],
  stance: [
    ['support', 'За'],
    ['oppose', 'Против'],
    ['suspend', 'Воздерживается'],
  ],
  epistemic_state: [
    ['COMMITTED', 'Уверен'],
    ['UNCERTAIN', 'Сомневается'],
  ],
  grounding: [
    ['ACKNOWLEDGED', 'Понял'],
    ['CLARIFICATION_REQUESTED', 'Просит уточнить'],
    ['REPAIRED', 'Исправляет недопонимание'],
  ],
  argumentation: [
    ['SUPPORTS', 'Поддерживает'],
    ['ATTACKS', 'Возражает'],
  ],
  reply_target: [['RESPONDS_TO', 'Отвечает']],
  discourse_relation: [
    ['ANSWERS', 'Отвечает на вопрос'],
    ['ELABORATES', 'Развивает'],
    ['CONTRASTS', 'Противопоставляет'],
    ['ACKNOWLEDGES', 'Принимает к сведению'],
    ['CORRECTS', 'Исправляет'],
    ['CLARIFIES', 'Уточняет'],
    ['ACCEPTS', 'Принимает'],
    ['REJECTS', 'Отклоняет'],
  ],
  tone_key: [
    ['всерьёз', 'Всерьёз'],
    ['в шутку', 'В шутку'],
    ['оба чтения возможны', 'Оба чтения возможны'],
    ['не понять', 'Не понять'],
  ],
  tone_to_person: [
    ['тепло', 'Тепло'],
    ['ровно', 'Ровно'],
    ['колко', 'Колко'],
    ['собеседника нет', 'Собеседника нет'],
    ['не понять', 'Не понять'],
  ],
  tone_of_thing: [
    ['хорошо', 'Хорошо'],
    ['плохо', 'Плохо'],
    ['и так и так', 'И так и так'],
    ['без оценки', 'Без оценки'],
    ['не понять', 'Не понять'],
  ],
  tone_acts: [
    ['благодарит', 'Благодарит'],
    ['извиняется', 'Извиняется'],
    ['приветствует', 'Приветствует'],
    ['поддерживает', 'Поддерживает'],
    ['заботится', 'Заботится'],
    ['сглаживает', 'Сглаживает'],
    ['поддразнивает', 'Поддразнивает'],
    ['спорит', 'Спорит'],
    ['repair_ask', 'Переспрос'],
    ['sequence-close', 'Закрывает ход'],
  ],
  tone_engagement: [
    ['bare', 'Без оговорки'],
    ['deny', 'Отрицает'],
    ['concede', 'Уступает'],
    ['report_voice', 'Чужой голос'],
    ['hedge', 'Оговорка'],
    ['не понять', 'Не понять'],
  ],
  tone_politeness: [
    ['on_record', 'Прямо'],
    ['positive', 'Через близость'],
    ['negative', 'Через свободу адресата'],
    ['off_record', 'Намёком'],
  ],
  tone_attitude: [
    ['affect', 'Чувство пишущего'],
    ['judgement', 'Оценка человека'],
    ['appreciation', 'Оценка вещи'],
    ['не понять', 'Не понять'],
  ],
  tone_reaction_move: [
    ['backchannel', 'Кивок'],
    ['laugh_along', 'Смех вместе'],
    ['support', 'Поддержка'],
    ['agree', 'Согласие'],
    ['close', 'Закрытие'],
    ['ironize', 'Ирония'],
    ['affiliate', 'Присоединение'],
    ['unclear', 'Неясно'],
  ],
  tone_voice: [
    ['self', 'Свой голос'],
    ['quoted', 'Цитата'],
    ['forwarded', 'Пересылка'],
    ['mimic', 'Передразнивание'],
    ['meme_cliche', 'Общая фраза чата'],
    ['register_shift', 'Сдвиг регистра'],
    ['unclear', 'Неясно'],
  ],
  tone_frame: [
    ['moral', 'Как надо'],
    ['ironic', 'Стёб'],
    ['technical', 'Как устроено'],
    ['personal', 'Про нас'],
    ['cynical', 'Всё равно'],
    ['none', 'Рамки нет'],
    ['unclear', 'Неясно'],
  ],
  tone_sticker_move: [
    ['backchannel', 'Кивок'],
    ['laugh_along', 'Смех вместе'],
    ['support', 'Поддержка'],
    ['agree', 'Согласие'],
    ['close', 'Закрытие'],
    ['ironize', 'Ирония'],
    ['affiliate', 'Присоединение'],
    ['unclear', 'Неясно'],
  ],
}

export const kindRu = (kind: string) => ALL_KIND_LABELS[kind] ?? kind

export type ToneJudgmentPayload = {
  target_start: number | null
  target_end: number | null
}

export function validatedTargetSpan(
  start: number,
  end: number,
  codepointLen: number,
): ToneJudgmentPayload {
  if (
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    start < end &&
    end <= codepointLen
  ) {
    return { target_start: start, target_end: end }
  }
  return { target_start: null, target_end: null }
}
export const labelsOf = (kind: string) => LABELS[kind] ?? []

/** A saved value in words: the codebook label, whichever field the task keeps it in. */
export function valueRu(kind: string, value: Record<string, unknown>): string {
  const code = String(value.label ?? value.position ?? value.relation_type ?? value.type ?? '')
  const found = labelsOf(kind).find(([item]) => item.toLowerCase() === code.toLowerCase())
  return found?.[1] ?? (code || 'метка не указана')
}

export const SPLITS: Record<string, string> = {
  train: 'Обучение',
  development: 'Настройка',
  test: 'Проверка',
  pending: 'Ещё не распределены',
  census: 'Перепись',
}
export const SET_STATUS: Record<string, string> = { draft: 'черновик', frozen: 'заморожен' }
export const isMarked = (unit: AnnotationUnit) =>
  unit.status === 'annotated' || unit.status === 'reviewed'

const DECISIONS: Record<string, string> = {
  confirmed: 'Подтверждено',
  disputed: 'Оспорено',
  rejected: 'Отклонено',
}
export const decisionRu = (review: { decision: string; reviewer: string }) =>
  `${DECISIONS[review.decision] ?? review.decision}, ${review.reviewer}`
