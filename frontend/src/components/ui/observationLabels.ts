/** What the program notes about a message, in the plural: these name rows and groups. */
const OBSERVATIONS: Record<string, string> = {
  dialogue_act: 'Речевые акты',
  proposition: 'Пропозиции',
  stance: 'Позиция',
  epistemic_state: 'Уверенность автора',
  grounding: 'Общее знание',
  argumentation: 'Аргументация',
  linguistic_features: 'Слова и грамматика',
  linguistic_parser_output: 'Синтаксис и роли',
  entity_mention: 'Имена и места',
  coreference_candidates: 'Кто имеется в виду',
  language_routing: 'Язык',
  affect_signal: 'Эмоциональная окраска',
  argument_component: 'Части аргумента',
  argument_relation: 'Связи аргументов',
  argument_relation_candidate: 'Возможные связи аргументов',
  proposition_identity_key: 'Признаки повторения мысли',
  responds_to_candidates: 'Возможные цели ответа',
  discourse_relation: 'Связи с другими репликами',
}

/** What the message says comes before how the program compared it with others. */
export const observationOrder = (kind: string) => {
  const index = Object.keys(OBSERVATIONS).indexOf(kind)
  return index < 0 ? Infinity : index
}

export const observationRu = (kind: string, fallback = kind) => OBSERVATIONS[kind] ?? fallback
