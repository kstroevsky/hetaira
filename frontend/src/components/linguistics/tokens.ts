export type LinguisticToken = {
  id: number
  text: string
  lemma: string
  upos: string
  grammemes: string[]
  start_codepoint: number
  end_codepoint: number
  pos_mapping?: string
  language_route?: {
    route: string
    basis: string
    morphology_supported: boolean
    routing_uncertainty?: {
      status: string
      reason: string
      validated_language_id: boolean
    }
  }
  morphology?: {
    status: string
    policy_version: string
    reason?: string
    selection_rule: string | null
    selected_index: number | null
    score_semantics: string
    alternatives: Reading[]
  }
}

type Reading = {
  index: number
  lemma: string
  opencorpora_pos: string | null
  upos: string
  grammemes: string[]
  score: number
  analyzer_methods: string[]
}

export type TokenOriginKind = 'dict' | 'guessed' | 'unparsed' | 'punct'

const PUNCT_ONLY_RE = /^[\p{P}\p{S}]+$/u
/** Readings below this weight are too rare to be offered as another word. */
export const MIN_WEIGHT = 0.01

const POS: Record<string, string> = {
  NOUN: 'сущ.',
  PROPN: 'имя собств.',
  VERB: 'глаг.',
  AUX: 'глаг.',
  ADJ: 'прил.',
  ADV: 'нареч.',
  PRON: 'мест.',
  DET: 'мест.',
  ADP: 'предл.',
  CCONJ: 'союз',
  SCONJ: 'союз',
  PART: 'част.',
  NUM: 'числ.',
  INTJ: 'межд.',
  PUNCT: 'пункт.',
  SYM: 'символ',
  X: 'не разобрано',
  PRTF: 'прич.',
  PRTS: 'прич.',
  GRND: 'дееприч.',
}
const FEATURES: Record<string, string> = {
  Name: 'имя',
  Surn: 'фамилия',
  Patr: 'отчество',
  Geox: 'место',
  Orgn: 'организация',
  Trad: 'марка',
  sing: 'ед. ч.',
  plur: 'мн. ч.',
}
const CASES: Record<string, string> = {
  nomn: 'им.',
  gent: 'род.',
  gen2: 'род.',
  datv: 'дат.',
  accs: 'вин.',
  acc2: 'вин.',
  ablt: 'тв.',
  loct: 'предл.',
  loc2: 'предл.',
  voct: 'зват.',
}

/** «сущ.»: participles are named as such, although the common tag calls them verbs. */
export const posRu = (upos: string, fine?: string | null) =>
  (fine && ['PRTF', 'PRTS', 'GRND'].includes(fine) ? POS[fine] : POS[upos]) ?? upos.toLowerCase()

export const selectedReading = (token: LinguisticToken) =>
  token.morphology?.alternatives.find((item) => item.index === token.morphology?.selected_index) ??
  token.morphology?.alternatives[0]

export function classifyTokenOrigin(token: LinguisticToken): TokenOriginKind {
  if (token.upos === 'PUNCT' || PUNCT_ONLY_RE.test(token.text.trim())) {
    return 'punct'
  }
  const morph = token.morphology
  if (!morph || morph.status !== 'available' || morph.alternatives.length === 0 || token.upos === 'X') {
    return 'unparsed'
  }
  const methods = selectedReading(token)?.analyzer_methods ?? []
  return methods.every((method) => method.toLowerCase() === 'dictionaryanalyzer') ? 'dict' : 'guessed'
}

/** Other dictionary words that fit the same letters. */
export const otherLemmas = (token: LinguisticToken) => [
  ...new Set(
    (token.morphology?.alternatives ?? [])
      .filter((item) => item.score >= MIN_WEIGHT)
      .map((item) => item.lemma)
      .filter((lemma) => lemma && lemma.toLowerCase() !== token.lemma.toLowerCase()),
  ),
]

/** How the program got a word that the dictionary does not have. */
export function guessBasisRu(methods: string[]): string {
  const known: Array<[string, string]> = [
    ['Hyphen', 'Обе части слова есть в словаре'],
    ['KnownPrefix', 'Приставка известна, остальное похоже на слово из словаря'],
    ['UnknownPrefix', 'Конец слова есть в словаре, начала программа не знает'],
    ['KnownSuffix', 'Похоже на слова с таким же концом'],
  ]
  return (
    known.find(([code]) => methods.some((method) => method.startsWith(code)))?.[1] ??
    (methods.join(', ') || 'Не указано')
  )
}

/** Readings as a person would list them: one line per word, its cases joined. */
export function readingsRu(token: LinguisticToken): Array<{ key: string; text: string; chosen: boolean }> {
  const chosen = selectedReading(token)
  const rows = new Map<string, { head: string[]; cases: string[]; tail: string[]; chosen: boolean }>()
  for (const item of token.morphology?.alternatives ?? []) {
    const head = [item.lemma, posRu(item.upos, item.opencorpora_pos)]
    const features = Object.keys(FEATURES).filter((code) => item.grammemes.includes(code))
    const tail = features.map((code) => FEATURES[code])
    const key = `${item === chosen}|${head.join('|')}|${tail.join('|')}`
    const row = rows.get(key) ?? { head, cases: [], tail, chosen: item === chosen }
    const name = item.grammemes.map((code) => CASES[code]).find(Boolean)
    if (name && !row.cases.includes(name)) row.cases.push(name)
    rows.set(key, row)
  }
  return [...rows]
    .map(([key, { head, cases, tail, chosen: first }]) => ({
      key,
      chosen: first,
      text: [
        ...head,
        ...(cases.length
          ? [`${cases.length > 1 ? `${cases.slice(0, -1).join(', ')} или ${cases.at(-1)}` : cases[0]} п.`]
          : []),
        ...tail,
      ].join(', '),
    }))
    .sort((a, b) => Number(b.chosen) - Number(a.chosen))
}
