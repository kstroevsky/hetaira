import { useState } from 'react'

import { countRu } from '../ui/formatRu'
import { MethodFigure, NotAvailable } from '../ui/MethodFrame'
import { pluralRu } from '../ui/pluralRu'
import {
  classifyTokenOrigin,
  guessBasisRu,
  otherLemmas,
  posRu,
  readingsRu,
  selectedReading,
  type LinguisticToken,
  type TokenOriginKind,
} from './tokens'

const wordsRu = (count: number) => countRu(count, 'слово', 'слова', 'слов')

function whyRu(token: LinguisticToken, kind: TokenOriginKind): string {
  if (kind === 'guessed')
    return `В словаре такого слова нет. ${guessBasisRu(selectedReading(token)?.analyzer_methods ?? [])}. Верна ли догадка, может сказать только человек.`
  if (kind === 'dict') return ''
  return token.language_route && token.language_route.route !== 'RUSSIAN'
    ? 'Здесь цифры или латиница, а программа разбирает только русские слова.'
    : 'Программа не нашла для этого слова ни одного разбора.'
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
  others: string[]
  prefix: string
  suffix: string
}

function attachPunctuationToWords(
  classified: Array<{ token: LinguisticToken; kind: TokenOriginKind; others: string[] }>,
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
  const words = attachPunctuationToWords(
    tokens.map((token) => ({
      token,
      kind: classifyTokenOrigin(token),
      others: otherLemmas(token),
    })),
  )
  const firstToRead =
    words.find((item) => item.kind === 'guessed') ??
    words.find((item) => item.kind === 'unparsed') ??
    words.find((item) => item.others.length > 0) ??
    words[0]
  const [selectedId, setSelectedId] = useState<number | null>(firstToRead?.token.id ?? null)
  const active = words.find((item) => item.token.id === selectedId) ?? words[0]

  const total = words.length
  const guessed = words.filter((item) => item.kind === 'guessed').length
  const unparsed = words.filter((item) => item.kind === 'unparsed').length
  const readings = active ? readingsRu(active.token) : []
  const readingCount = active?.token.morphology?.alternatives.length ?? 0
  const who = [messageExternalId ? `№\u00a0${messageExternalId}` : '', messageAuthor].filter(Boolean).join(', ')

  return (
    <MethodFigure
      title={
        total === 0
          ? 'В этой реплике нет слов'
          : guessed
            ? `${wordsRu(guessed)} из ${total} ${pluralRu(guessed, 'прочитано', 'прочитаны', 'прочитано')} по догадке`
            : unparsed
              ? `Программа не разобрала ${wordsRu(unparsed)} из ${total}`
              : total === 1
                ? 'Слово нашлось в словаре'
                : `Все ${wordsRu(total)} нашлись в словаре`
      }
      sub={
        <>
          {`Реплика ${who || 'без автора'}`.replace(/\.?$/, '.')}{' '}
          {total ? 'Под словом часть речи и начальная форма, если она другая.' : ''}{' '}
          {onOpenSource ? (
            <button type="button" className="ov-link" onClick={onOpenSource}>
              Открыть источник
            </button>
          ) : null}
        </>
      }
      cap={
        total
          ? 'Из нескольких разборов программа берёт первый и не смотрит на соседние слова. Есть ли среди разборов неверные, неизвестно: вручную никто не проверял.'
          : undefined
      }
    >
      {active ? (
        <>
          <div className="hx-wds" role="group" aria-label="Слова выбранной реплики" lang="ru">
            {words.map(({ token, kind, others, prefix, suffix }, index) => {
              const pos = posRu(token.upos, selectedReading(token)?.opencorpora_pos)
              const same = token.text.toLowerCase() === token.lemma.toLowerCase()
              return (
                <button
                  key={token.id}
                  type="button"
                  className={`hx-wd ${kind}${active.token.id === token.id ? ' selected' : ''}`}
                  aria-pressed={active.token.id === token.id}
                  tabIndex={active.token.id === token.id ? 0 : -1}
                  onClick={() => setSelectedId(token.id)}
                  onFocus={() => setSelectedId(token.id)}
                  onKeyDown={(event) => {
                    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key]
                    if (!step) return
                    event.preventDefault()
                    const next = event.currentTarget.parentElement?.children[index + step]
                    if (next instanceof HTMLElement) next.focus()
                  }}
                >
                  <span className="hx-wd-surface">
                    {prefix}
                    <b>{token.text}</b>
                    {suffix}
                  </span>
                  <span className="hx-wd-pos">
                    {kind === 'unparsed' ? 'не разобрано' : kind === 'guessed' ? `${pos}, догадка` : pos}
                  </span>
                  {kind !== 'unparsed' && (!same || others.length) ? (
                    <span className="hx-wd-lemma">{token.lemma}</span>
                  ) : null}
                  {others.length ? <span className="hx-wd-lemma or">или {others.join(', ')}</span> : null}
                </button>
              )
            })}
          </div>

          <div className="hx-wd-detail-strip" role="region" aria-label="Разборы выбранного слова" aria-live="polite">
            <span className="hx-wd-detail-word">{active.token.text}</span>
            <span className="hx-wd-detail-meta">
              {readingCount === 0
                ? 'разбора нет'
                : readingCount === 1
                  ? 'разбор один'
                  : `${countRu(readingCount, 'разбор', 'разбора', 'разборов')}, выбран первый`}
            </span>
            {readings.map((reading) => (
              <span key={reading.key} className={`hx-wd-reading${reading.chosen ? ' chosen' : ''}`}>
                <i
                  className={`hx-mk round ${reading.chosen ? (active.kind === 'guessed' ? 'provisional' : '') : 'absent'}`}
                  aria-hidden="true"
                />
                {reading.text}
              </span>
            ))}
            {whyRu(active.token, active.kind) ? (
              <span className="hx-wd-detail-note">{whyRu(active.token, active.kind)}</span>
            ) : null}
          </div>

          <div className="hx-key" aria-label="Условные обозначения разбора слов">
            <span className="hx-key-item">
              <i className="hx-mk line-solid" aria-hidden="true" /> Есть в словаре
            </span>
            {guessed ? (
              <span className="hx-key-item">
                <i className="hx-mk provisional" aria-hidden="true" /> Нет в словаре, прочитано по догадке
              </span>
            ) : null}
            {unparsed ? (
              <span className="hx-key-item">
                <i className="hx-mk unknown" aria-hidden="true" /> Не разобрано
              </span>
            ) : null}
            {words.some((item) => item.others.length) ? (
              <span className="hx-key-item">
                <b>или</b> Подошло и другое слово
              </span>
            ) : null}
            <span className="hx-key-item">Выберите слово, чтобы увидеть все разборы</span>
          </div>
        </>
      ) : (
        <NotAvailable title="Разбирать нечего">
          Нет слов — нет и разбора. Это не значит, что в реплике ничего не было.
        </NotAvailable>
      )}
    </MethodFigure>
  )
}
