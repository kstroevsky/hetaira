import { useState } from 'react'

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
    alternatives: Array<{
      index: number
      lemma: string
      opencorpora_pos: string | null
      upos: string
      grammemes: string[]
      score: number
      analyzer_methods: string[]
    }>
  }
}

export type TokenOriginKind = 'dict' | 'guessed' | 'unparsed' | 'punct'

const PUNCT_ONLY_RE = /^[\p{P}\p{S}]+$/u

const UPOS_RU: Record<string, string> = {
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
}

export function classifyTokenOrigin(token: LinguisticToken): TokenOriginKind {
  if (token.upos === 'PUNCT' || PUNCT_ONLY_RE.test(token.text.trim())) {
    return 'punct'
  }
  const morph = token.morphology
  if (!morph || morph.status !== 'available' || morph.alternatives.length === 0 || token.upos === 'X') {
    return 'unparsed'
  }
  const selected =
    morph.alternatives.find((alt) => alt.index === morph.selected_index) ?? morph.alternatives[0]
  const methods = selected?.analyzer_methods ?? []
  if (methods.length === 0) return 'dict'
  const isDictionary = methods.every(
    (m) => m === 'DictionaryAnalyzer' || m.toLowerCase() === 'dictionaryanalyzer',
  )
  const isFake = methods.some(
    (m) =>
      m.toLowerCase().includes('fake') ||
      m.toLowerCase().includes('unknown') ||
      m.toLowerCase().includes('suffix') ||
      m.toLowerCase().includes('prefix'),
  )
  if (isFake) {
    return 'guessed'
  }
  return isDictionary ? 'dict' : 'guessed'
}

function posLabel(upos: string): string {
  return UPOS_RU[upos] ?? upos.toLowerCase()
}

function explainToken(token: LinguisticToken, kind: TokenOriginKind): string {
  if (kind === 'unparsed') {
    const route = token.language_route?.route
    if (route && route !== 'RUSSIAN') {
      return `Маршрут ${route}: морфология pymorphy3 запускается только на русскоязычных фрагментах.`
    }
    return token.morphology?.reason
      ? `Морфология недоступна (${token.morphology.reason}).`
      : 'В словаре не найдено подходящего разбора.'
  }
  if (kind === 'guessed') {
    const selected =
      token.morphology?.alternatives.find((alt) => alt.index === token.morphology?.selected_index) ??
      token.morphology?.alternatives[0]
    const methods = selected?.analyzer_methods?.join(', ')
    return methods
      ? `Слова нет в словаре — прочитано эвристикой (${methods}). Верна ли догадка, может решить только человек.`
      : 'Слова нет в словаре — прочитано по догадке. Верна ли догадка, может решить только человек.'
  }
  return 'Слово найдено в словаре OpenCorpora / pymorphy3 (выбор первого разбора без учёта контекста).'
}

function pluralizeWords(count: number): string {
  const mod10 = count % 10
  const mod100 = count % 100
  if (mod10 === 1 && mod100 !== 11) return 'слово'
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'слова'
  return 'слов'
}

function pluralizeReadings(count: number): string {
  const mod10 = count % 10
  const mod100 = count % 100
  if (mod10 === 1 && mod100 !== 11) return `${count} разбор`
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} разбора`
  return `${count} разборов`
}

type WordReadingStripProps = {
  tokens: LinguisticToken[]
  messageAuthor?: string
  messageExternalId?: string
  onOpenSource?: () => void
}

const OPENING_PUNCT_RE = /^[([{"«„‘]+$/

type WordWithAffixes = {
  token: LinguisticToken
  kind: TokenOriginKind
  competingLemmas: string[]
  prefix: string
  suffix: string
}

function attachPunctuationToWords(
  classified: Array<{ token: LinguisticToken; kind: TokenOriginKind; competingLemmas: string[] }>,
): WordWithAffixes[] {
  const words: WordWithAffixes[] = []
  let pendingPrefix = ''

  for (const item of classified) {
    if (item.kind === 'punct') {
      const p = item.token.text.trim()
      if (!p) continue
      if (OPENING_PUNCT_RE.test(p) || words.length === 0) {
        pendingPrefix += p
      } else {
        const last = words[words.length - 1]
        // Keep a thin space before em-dash / en-dash, attach commas/periods/closing parens tightly
        last.suffix += /^[—–-]$/.test(p) ? ` ${p}` : p
      }
      continue
    }
    words.push({
      ...item,
      prefix: pendingPrefix,
      suffix: '',
    })
    pendingPrefix = ''
  }

  if (pendingPrefix && words.length > 0) {
    words[words.length - 1].suffix += pendingPrefix
  }
  return words
}

export function WordReadingStrip({
  tokens,
  messageAuthor,
  messageExternalId,
  onOpenSource,
}: WordReadingStripProps) {
  const classified = tokens.map((token) => ({
    token,
    kind: classifyTokenOrigin(token),
    competingLemmas: Array.from(
      new Set(
        (token.morphology?.alternatives ?? [])
          .map((alt) => alt.lemma)
          .filter((lem) => lem && lem.toLowerCase() !== token.lemma.toLowerCase()),
      ),
    ),
  }))

  const wordItems = attachPunctuationToWords(classified)
  const defaultSelectedId =
    wordItems.find((item) => item.kind === 'guessed')?.token.id ??
    wordItems.find((item) => item.kind === 'unparsed')?.token.id ??
    wordItems.find((item) => item.competingLemmas.length > 0)?.token.id ??
    wordItems[0]?.token.id ??
    null

  const [selectedTokenId, setSelectedTokenId] = useState<number | null>(defaultSelectedId)
  const activeItem =
    wordItems.find((item) => item.token.id === selectedTokenId) ?? wordItems[0] ?? null

  const dictCount = wordItems.filter((c) => c.kind === 'dict').length
  const guessedCount = wordItems.filter((c) => c.kind === 'guessed').length
  const unparsedCount = wordItems.filter((c) => c.kind === 'unparsed').length
  const total = wordItems.length

  const headline =
    total === 0
      ? 'В этой реплике нет слов для разбора'
      : guessedCount > 0
        ? `${guessedCount} ${pluralizeWords(guessedCount)} из ${total} прочитано по догадке`
        : unparsedCount > 0
          ? `Программа не разобрала ${unparsedCount} ${pluralizeWords(unparsedCount)} из ${total}`
          : `Все ${total} ${pluralizeWords(total)} нашлись в словаре`

  const handleKeyNav = (wordIndex: number, key: string) => {
    if (wordItems.length === 0) return
    if (key === 'ArrowRight') {
      const next = wordItems[(wordIndex + 1) % wordItems.length]
      setSelectedTokenId(next.token.id)
    } else if (key === 'ArrowLeft') {
      const prev = wordItems[(wordIndex - 1 + wordItems.length) % wordItems.length]
      setSelectedTokenId(prev.token.id)
    }
  }

  return (
    <section className="hx-fig" aria-label="Пословный разбор реплики">
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', flexWrap: 'wrap' }}>
        <div>
          <h2>{headline}</h2>
          <p>
            {messageAuthor ? `${messageAuthor}` : 'Реплика'}
            {messageExternalId ? ` · #${messageExternalId}` : ''}. Каждое слово показано один раз:
            под ним часть речи, начальная форма и возможные альтернативы.
          </p>
        </div>
        {onOpenSource ? (
          <button type="button" className="secondary-small" onClick={onOpenSource}>
            Открыть источник
          </button>
        ) : null}
      </header>

      {total > 0 ? (
        <>
          <div className="hx-wds" role="group" aria-label="Слова выбранной реплики">
            {wordItems.map(({ token, kind, competingLemmas, prefix, suffix }, wordIndex) => {
              const isSelected = activeItem?.token.id === token.id
              const sameLemma = token.text.toLowerCase() === token.lemma.toLowerCase()
              const posText =
                kind === 'unparsed'
                  ? 'не разобрано'
                  : kind === 'guessed'
                    ? `${posLabel(token.upos)}, догадка`
                    : posLabel(token.upos)

              return (
                <button
                  key={token.id}
                  type="button"
                  className={`hx-wd ${kind === 'guessed' ? 'guessed' : kind === 'unparsed' ? 'unparsed' : ''}${isSelected ? ' selected' : ''}`.trim()}
                  aria-pressed={isSelected}
                  onClick={() => setSelectedTokenId(token.id)}
                  onFocus={() => setSelectedTokenId(token.id)}
                  onKeyDown={(event) => handleKeyNav(wordIndex, event.key)}
                >
                  <span className="hx-wd-surface">
                    {prefix ? <span className="hx-wd-punct">{prefix}</span> : null}
                    <b>{token.text}</b>
                    {suffix ? <span className="hx-wd-punct">{suffix}</span> : null}
                  </span>
                  <span className="hx-wd-pos">{posText}</span>
                  {kind !== 'unparsed' && (!sameLemma || competingLemmas.length > 0) ? (
                    <span className="hx-wd-lemma">{token.lemma}</span>
                  ) : null}
                  {competingLemmas.length > 0 ? (
                    <span
                      className="hx-wd-alt"
                      title={`Другие варианты: ${competingLemmas.join(', ')}`}
                    >
                      <small className="hx-wd-alt-count">+{competingLemmas.length} вар.</small>
                    </span>
                  ) : null}
                </button>
              )
            })}
          </div>

          {activeItem ? (
            <div className="hx-wd-detail-strip" role="region" aria-label="Разборы выбранного слова" aria-live="polite">
              <span className="hx-wd-detail-word">{activeItem.token.text}</span>
              <span className="hx-wd-detail-meta">
                {activeItem.kind === 'unparsed'
                  ? 'разбора нет'
                  : (activeItem.token.morphology?.alternatives.length ?? 0) > 1
                    ? `${pluralizeReadings(activeItem.token.morphology!.alternatives.length)}, выбран первый`
                    : 'разбор один'}
              </span>
              <span className="hx-wd-detail-meta mono-num">
                знаки {activeItem.token.start_codepoint}:{activeItem.token.end_codepoint}
              </span>
              {activeItem.token.morphology?.alternatives &&
              activeItem.token.morphology.alternatives.length > 0 ? (
                <div style={{ flexBasis: '100%', display: 'flex', flexWrap: 'wrap', gap: '6px 14px', fontSize: '13px' }}>
                  {activeItem.token.morphology.alternatives.slice(0, 6).map((alt) => {
                    const isPrimary = alt.index === activeItem.token.morphology?.selected_index
                    return (
                      <span
                        key={`${activeItem.token.id}-${alt.index}`}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                      >
                        <i
                          className={`hx-mk round ${isPrimary ? (activeItem.kind === 'guessed' ? 'provisional' : '') : 'absent'}`.trim()}
                          aria-hidden="true"
                        />
                        <span>
                          <strong>{alt.lemma}</strong> ({posLabel(alt.upos)}
                          {alt.grammemes.length > 0 ? `, ${alt.grammemes.slice(0, 3).join(', ')}` : ''})
                        </span>
                      </span>
                    )
                  })}
                </div>
              ) : null}
              <span className="hx-wd-detail-note">
                {explainToken(activeItem.token, activeItem.kind)}
              </span>
            </div>
          ) : null}

          <div className="hx-key" aria-label="Условные обозначения разбора слов">
            <span className="hx-key-item">
              <i className="hx-mk line-solid" aria-hidden="true" /> Есть в словаре ({dictCount})
            </span>
            <span className="hx-key-item">
              <i className="hx-mk provisional" aria-hidden="true" /> Нет в словаре, догадка ({guessedCount})
            </span>
            <span className="hx-key-item">
              <i className="hx-mk unknown" aria-hidden="true" /> Не разобрано ({unparsedCount})
            </span>
            <span className="hx-key-item" style={{ color: 'var(--ink-3)' }}>
              Прочитано неверно: <strong>неизвестно</strong> (нужна ручная проверка)
            </span>
          </div>
        </>
      ) : null}
    </section>
  )
}
