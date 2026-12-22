import type { AnnotationUnit } from '../../api/types'
import { actRu } from './methodLabels'

/** Tasks a person can mark, and the labels the codebook allows for each of them. */
export const KINDS: Record<string, string> = {
  dialogue_act: 'Речевой акт',
  proposition: 'Утверждение',
  stance: 'Позиция',
  epistemic_state: 'Уверенность',
  grounding: 'Общее понимание',
  argumentation: 'Аргументация',
  reply_target: 'На что отвечает',
  discourse_relation: 'Связь с репликой',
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
}

export const kindRu = (kind: string) => KINDS[kind] ?? kind
export const labelsOf = (kind: string) => LABELS[kind] ?? []

/** A saved value in words: the codebook label, whichever field the task keeps it in. */
export function valueRu(kind: string, value: Record<string, unknown>): string {
  const code = String(value.label ?? value.position ?? value.relation_type ?? value.type ?? '')
  const found = labelsOf(kind).find(([item]) => item.toLowerCase() === code.toLowerCase())
  return found?.[1] ?? (code || 'метка не указана')
}

export const SPLITS: Record<AnnotationUnit['split'], string> = {
  train: 'Обучение',
  development: 'Настройка',
  test: 'Проверка',
  pending: 'Ещё не распределены',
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
