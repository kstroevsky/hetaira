import { useQuery } from '@tanstack/react-query'
import { type KeyboardEvent, useMemo, useRef, useState } from 'react'

import { fetchConversationGraph } from '../../api/client'
import { IMMUTABLE_SNAPSHOT_QUERY } from '../../api/queryOptions'
import type {
  RelationshipAlignmentEpisode,
  RelationshipPairAtlas,
  RelationshipPairSummary,
  RelationshipParticipantBadge,
} from '../../api/types'
import type { SourceDeepLink } from '../../sourceLinkState'
import { MarkHint } from './MarkHint'
import { QuoteStrip } from './QuoteStrip'
import { latencyRu, shareRu } from './formatRu'
import { shortColNames, shortRowNames } from './shortNames'
import { useElementWidth } from './useElementWidth'
import { useRovingMarks } from './useRovingMarks'

const MONTHS_GEN = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
]

function formatSessionDateWithYear(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  return `${d.getUTCDate()} ${MONTHS_GEN[d.getUTCMonth()]} ${d.getUTCFullYear()}`
}

/* Compute light/dark shading with WCAG >= 4.55 foreground text contrast */
function srgbLin(c: number): number {
  const v = c / 255
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
}
function hexRgb(hex: string): [number, number, number] {
  return [
    parseInt(hex.slice(1, 3), 16),
    parseInt(hex.slice(3, 5), 16),
    parseInt(hex.slice(5, 7), 16),
  ]
}
function luminance(rgb: [number, number, number]): number {
  return 0.2126 * srgbLin(rgb[0]) + 0.7152 * srgbLin(rgb[1]) + 0.0722 * srgbLin(rgb[2])
}
function contrast(l1: number, l2: number): number {
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
}
const cellShadeCache = new Map<string, { pct: string; fg: string }>()
function computeCellShade(ratio: number, isDark: boolean): { pct: string; fg: string } {
  const bucket = Math.max(0, Math.min(200, Math.round(ratio * 200)))
  const cacheKey = `${isDark ? 1 : 0}:${bucket}`
  const cached = cellShadeCache.get(cacheKey)
  if (cached) return cached
  const acc = hexRgb(isDark ? '#3fb5a9' : '#0e6b65')
  const surf = hexRgb(isDark ? '#15191d' : '#ffffff')
  const onL = luminance(hexRgb(isDark ? '#0b1615' : '#ffffff'))
  const inkL = luminance(hexRgb(isDark ? '#eef2f5' : '#141a1f'))

  let k = (14 + (bucket / 200) * 86) / 100
  const mixL = (t: number) =>
    luminance([
      acc[0] * t + surf[0] * (1 - t),
      acc[1] * t + surf[1] * (1 - t),
      acc[2] * t + surf[2] * (1 - t),
    ])

  while (Math.max(contrast(onL, mixL(k)), contrast(inkL, mixL(k))) < 4.55 && k < 1) {
    k = Math.min(1, k + 0.02)
  }
  const bgL = mixL(k)
  const result = {
    pct: `${Math.round(k * 100)}%`,
    fg: contrast(onL, bgL) >= contrast(inkL, bgL) ? 'var(--on)' : 'var(--ink)',
  }
  cellShadeCache.set(cacheKey, result)
  return result
}

/** The left rail fits eight columns of two digits, or six of three and more. */
const MATRIX_PEOPLE = 8
const MATRIX_PEOPLE_LONG_COUNTS = 6

/** Thousands are shortened so that a count never outgrows its cell. */
function cellCount(count: number): string {
  if (count < 1000) return String(count)
  const thousands = count / 1000
  return `${thousands < 10 ? String(Math.floor(thousands * 10) / 10).replace('.', ',') : Math.floor(thousands)}к`
}

export function DyadMatrixHeatmap({
  participants,
  pairs,
  selectedPairKey,
  onSelectPair,
}: {
  participants: RelationshipParticipantBadge[]
  pairs: RelationshipPairSummary[]
  selectedPairKey: string
  onSelectPair: (pairKey: string) => void
}) {
  const matrixData = useMemo(() => {
    if (participants.length < 2 || pairs.length === 0) return null

    const directed = new Map<string, number>()
    const degree = new Map<string, number>()
    let maxVal = 1

    for (const pair of pairs) {
      const a = pair.participant_a.id
      const b = pair.participant_b.id
      directed.set(`${a}->${b}`, pair.a_to_b_replies)
      directed.set(`${b}->${a}`, pair.b_to_a_replies)
      degree.set(a, (degree.get(a) ?? 0) + pair.total_directed_replies)
      degree.set(b, (degree.get(b) ?? 0) + pair.total_directed_replies)
      if (pair.a_to_b_replies > maxVal) maxVal = pair.a_to_b_replies
      if (pair.b_to_a_replies > maxVal) maxVal = pair.b_to_a_replies
    }

    const ranked = [...participants].sort(
      (a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0),
    )
    const widest = ranked.slice(0, MATRIX_PEOPLE)
    const longCounts = widest.some((row) =>
      widest.some((col) => (directed.get(`${row.id}->${col.id}`) ?? 0) >= 100),
    )
    const activePeople = longCounts ? ranked.slice(0, MATRIX_PEOPLE_LONG_COUNTS) : widest

    const [selA, selB] = selectedPairKey ? selectedPairKey.split(':') : ['', '']

    return { activePeople, directed, maxVal, selA, selB, truncated: participants.length > activePeople.length }
  }, [participants, pairs, selectedPairKey])

  // The matrix is one Tab stop; arrows move between its cells.
  const [focused, setFocused] = useState('')
  const cells = useRef(new Map<string, HTMLButtonElement>())

  if (!matrixData) return null

  const { activePeople, directed, maxVal, selA, selB, truncated } = matrixData
  const names = activePeople.map((person) => person.display_name)
  const rowNames = shortRowNames(names)
  const colNames = shortColNames(names)
  const last = activePeople.length - 1
  const at = (row: number, col: number) => `${row}:${col}`
  const selectedRow = activePeople.findIndex((person) => person.id === selA)
  const selectedCol = activePeople.findIndex((person) => person.id === selB)
  const inMatrix = focused.split(':').every((index) => index !== '' && Number(index) <= last)
  const tabStop = inMatrix
    ? focused
    : selectedRow >= 0 && selectedCol >= 0
      ? at(selectedRow, selectedCol)
      : at(0, 1)

  const moveFrom = (event: KeyboardEvent, row: number, col: number) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return
    const step = {
      ArrowRight: [0, 1],
      ArrowLeft: [0, -1],
      ArrowDown: [1, 0],
      ArrowUp: [-1, 0],
      Home: [0, 1],
      End: [0, -1],
    }[event.key]
    if (!step) return
    event.preventDefault()
    const [down, right] = step
    let nextRow = row + down
    let nextCol = event.key === 'Home' ? 0 : event.key === 'End' ? last : col + right
    // Nobody answers themselves, so the diagonal has no cell to stop on.
    if (nextRow === nextCol) {
      nextRow += down
      nextCol += right
    }
    cells.current.get(at(nextRow, nextCol))?.focus()
  }

  return (
    <div className="hx-dyad-matrix-wrap">
      <p className="hx-dyad-matrix-caption">
        Строка отвечает столбцу
        {truncated ? `. Показаны ${activePeople.length} самых активных.` : ''}
      </p>
      <div
        className="hx-dyad-matrix"
        style={{
          gridTemplateColumns: `64px repeat(${activePeople.length}, minmax(0, 1fr))`,
        }}
        role="grid"
        aria-label="Матрица направленных ответов между участниками"
      >
        <div className="hx-dm-row" role="row">
          <span role="columnheader">
            <span className="sr-only">Кто отвечает</span>
          </span>
          {activePeople.map((col, c) => (
            <span
              key={col.id}
              className="hx-dm-col"
              role="columnheader"
              aria-label={col.display_name}
              title={col.display_name}
            >
              {colNames[c]}
            </span>
          ))}
        </div>

        {activePeople.map((row, r) => (
          <div className="hx-dm-row" key={row.id} role="row">
            <span
              className="hx-dm-row-label"
              role="rowheader"
              aria-label={row.display_name}
              title={row.display_name}
            >
              {rowNames[r]}
            </span>
            {activePeople.map((col, c) => {
              if (row.id === col.id) return <span key={col.id} className="hx-dm-diag" role="gridcell" />
              const count = directed.get(`${row.id}->${col.id}`) ?? 0
              const [first, second] = [row.id, col.id].sort()
              const canonicalKey = `${first}:${second}`
              const isSelected =
                (row.id === selA && col.id === selB) || (row.id === selB && col.id === selA)
              const light = count > 0 ? computeCellShade(count / maxVal, false) : null
              const dark = count > 0 ? computeCellShade(count / maxVal, true) : null

              return (
                <span key={col.id} className="hx-dm-gridcell" role="gridcell">
                  <button
                    ref={(element) => {
                      if (element) cells.current.set(at(r, c), element)
                      else cells.current.delete(at(r, c))
                    }}
                    type="button"
                    tabIndex={at(r, c) === tabStop ? 0 : -1}
                    aria-current={isSelected ? 'true' : undefined}
                    className={`hx-dm-cell${count > 0 ? ' hx-hc' : ' zero'}${isSelected ? ' selected' : ''}`}
                    title={`${row.display_name} → ${col.display_name}: ${count}`}
                    aria-label={`${row.display_name} отвечает ${col.display_name}: ${count}`}
                    style={
                      light && dark
                        ? ({
                            '--k': light.pct,
                            '--kt': light.fg,
                            '--kd': dark.pct,
                            '--kdt': dark.fg,
                          } as React.CSSProperties)
                        : undefined
                    }
                    onFocus={() => setFocused(at(r, c))}
                    onKeyDown={(event) => moveFrom(event, r, c)}
                    onClick={() => onSelectPair(canonicalKey)}
                  >
                    {count > 0 ? cellCount(count) : '·'}
                  </button>
                </span>
              )
            })}
          </div>
        ))}
      </div>
    </div>
  )
}

type LadderKind = 'con' | 'pro' | 'cla' | 'mix' | 'none'

type LadderTurn = {
  messageId: string
  revisionId: string
  externalId?: string
  speakerId: string
  sentAt: string
  ts: number
  kind: LadderKind
  label: string
  excerpt: string
  sourceAnchor: SourceDeepLink
}

const SESSION_GAP_MS = 8 * 60 * 60 * 1000
const LADDER_LIMIT = 28

export function ChronologicalLadderSvg({
  corpusId,
  atlas,
  topicThreadKey,
  hasWorkspaceMessages,
  onOpenSourceAnchor,
}: {
  corpusId: string
  atlas: RelationshipPairAtlas
  topicThreadKey: string
  hasWorkspaceMessages: boolean
  onOpenSourceAnchor: (link: SourceDeepLink) => void
}) {
  const [showAll, setShowAll] = useState(false)
  const [figureRef, figureWidth] = useElementWidth<HTMLElement>()
  // Drawn at its real width, so the text keeps its size on a narrow screen.
  const W = figureWidth > 0 ? Math.min(440, Math.max(260, figureWidth)) : 440
  // Share unified conversation-graph cache entry with ParticipantScoreSvg & ConversationGraphWorkbench
  const graphQuery = useQuery({
    queryKey: ['conversation-graph', corpusId, ''],
    queryFn: ({ signal }) => fetchConversationGraph(corpusId, undefined, signal),
    enabled: Boolean(corpusId && hasWorkspaceMessages && !topicThreadKey),
    retry: false,
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const matchingGraph =
    !topicThreadKey &&
    graphQuery.data &&
    graphQuery.data.run?.snapshot_id === atlas.snapshot_id &&
    Array.isArray(graphQuery.data.messages) &&
    graphQuery.data.messages.length > 0
      ? graphQuery.data
      : null

  const ladder = useMemo(() => {
    const aId = atlas.participant_a.id
    const bId = atlas.participant_b.id

    // Collect labeled alignment episodes, merging dual labels on the same message_id
    const labelsByMsg = new Map<
      string,
      {
        agree: boolean
        disagree: boolean
        repair: boolean
        ep: RelationshipAlignmentEpisode
      }
    >()

    const register = (eps: RelationshipAlignmentEpisode[], bucket: 'agree' | 'disagree' | 'repair') => {
      for (const ep of eps) {
        if (
          !(
            (ep.speaker_id === aId && ep.target_speaker_id === bId) ||
            (ep.speaker_id === bId && ep.target_speaker_id === aId)
          )
        ) {
          continue
        }
        const cur = labelsByMsg.get(ep.message_id) ?? {
          agree: false,
          disagree: false,
          repair: false,
          ep,
        }
        cur[bucket] = true
        labelsByMsg.set(ep.message_id, cur)
      }
    }

    register(atlas.expressed_alignment.agreeing_episodes, 'agree')
    register(atlas.expressed_alignment.disagreeing_episodes, 'disagree')
    register(atlas.expressed_alignment.uncertain_or_repair_episodes, 'repair')

    const turnsByMsg = new Map<string, LadderTurn>()
    const noneLabel =
      atlas.expressed_alignment.status === 'unavailable' ? 'ещё не считали' : 'без метки'

    const resolveKind = (entry: {
      agree: boolean
      disagree: boolean
      repair: boolean
    }): { kind: LadderKind; label: string } => {
      if (entry.agree && entry.disagree) return { kind: 'mix', label: 'согласие и возражение' }
      if (entry.disagree) return { kind: 'con', label: 'возражение' }
      if (entry.agree) return { kind: 'pro', label: 'согласие' }
      if (entry.repair) return { kind: 'cla', label: 'уточнение' }
      return { kind: 'none', label: noneLabel }
    }

    // 1. Add all directed explicit replies from matching conversation-graph (exact snapshot!)
    if (matchingGraph) {
      const msgMap = new Map(matchingGraph.messages.map((m) => [m.id, m]))
      for (const edge of matchingGraph.explicit_replies) {
        const src = msgMap.get(edge.source_message_id)
        const tgt = msgMap.get(edge.target_message_id)
        if (!src || !tgt) continue
        const isPair =
          (src.sender_id === aId && tgt.sender_id === bId) ||
          (src.sender_id === bId && tgt.sender_id === aId)
        if (!isPair || !src.sender_id) continue

        const labeled = labelsByMsg.get(src.id)
        const resolved = labeled ? resolveKind(labeled) : { kind: 'none' as LadderKind, label: noneLabel }
        turnsByMsg.set(src.id, {
          messageId: src.id,
          revisionId: src.revision_id,
          externalId: src.external_id,
          speakerId: src.sender_id,
          sentAt: src.sent_at,
          ts: new Date(src.sent_at).getTime(),
          kind: resolved.kind,
          label: resolved.label,
          excerpt: src.text,
          sourceAnchor: {
            corpusId,
            snapshotId: atlas.snapshot_id,
            messageId: src.id,
            revisionId: src.revision_id,
          },
        })
      }
    }

    // 2. Ensure every labeled episode is present even when conversation-graph isn't loaded
    for (const [msgId, entry] of labelsByMsg.entries()) {
      if (turnsByMsg.has(msgId)) continue
      const resolved = resolveKind(entry)
      turnsByMsg.set(msgId, {
        messageId: msgId,
        revisionId: entry.ep.revision_id,
        speakerId: entry.ep.speaker_id,
        sentAt: entry.ep.sent_at,
        ts: new Date(entry.ep.sent_at).getTime(),
        kind: resolved.kind,
        label: resolved.label,
        excerpt: entry.ep.excerpt,
        sourceAnchor: {
          corpusId: entry.ep.source_anchor.corpus_id,
          snapshotId: entry.ep.source_anchor.snapshot_id,
          messageId: entry.ep.source_anchor.message_id,
          revisionId: entry.ep.source_anchor.revision_id,
        },
      })
    }

    const allTurns = Array.from(turnsByMsg.values()).sort(
      (x, y) => x.ts - y.ts || x.messageId.localeCompare(y.messageId),
    )
    const sortedTurns = showAll ? allTurns : allTurns.slice(0, LADDER_LIMIT)

    if (sortedTurns.length === 0) return null

    const xa = W < 380 ? 62 : 84
    const xb = W - xa
    const rows: Array<
      | { type: 'session'; label: string; y: number }
      | { type: 'turn'; turn: LadderTurn; y: number }
    > = []

    let y = 50
    let prevTs: number | null = null
    for (const turn of sortedTurns) {
      if (prevTs === null || turn.ts - prevTs > SESSION_GAP_MS) {
        if (prevTs !== null) y += 20
        rows.push({ type: 'session', label: formatSessionDateWithYear(turn.sentAt), y })
        y += 30
      }
      prevTs = turn.ts
      rows.push({ type: 'turn', turn, y })
      y += 46
    }

    const hasCon = sortedTurns.some((t) => t.kind === 'con' || t.kind === 'mix')
    const hasPro = sortedTurns.some((t) => t.kind === 'pro')
    const hasAgreement = hasPro || sortedTurns.some((t) => t.kind === 'mix')
    const hasCla = sortedTurns.some((t) => t.kind === 'cla')
    const hasNone = sortedTurns.some((t) => t.kind === 'none')

    const headline =
      hasCon && hasAgreement
        ? 'Среди ответов есть и возражения, и согласие'
        : hasCon
          ? 'Среди ответов есть возражения'
          : hasAgreement
            ? 'Среди ответов есть согласие'
            : 'Кто кому отвечал'

    return { W, H: y + 8, xa, xb, rows, total: sortedTurns.length, available: allTurns.length, hasCon, hasPro, hasCla, hasNone, headline }
  }, [atlas, corpusId, matchingGraph, showAll, W])

  const turnsById = useMemo(
    () =>
      new Map(
        (ladder?.rows ?? []).flatMap((row) =>
          row.type === 'turn' ? [[row.turn.messageId, row.turn] as const] : [],
        ),
      ),
    [ladder],
  )
  const marks = useRovingMarks(
    useMemo(() => [...turnsById.keys()], [turnsById]),
    (id) => {
      const turn = turnsById.get(id)
      if (turn) onOpenSourceAnchor(turn.sourceAnchor)
    },
  )

  if (!ladder) {
    return (
      <section ref={figureRef} className="hx-fig" aria-label="Схема обмена между участниками">
        <header className="hx-fig-head">
          <h3>
            {atlas.engagement.total_directed_replies === 0
              ? 'Прямых ответов в этом снимке нет'
              : `${atlas.participant_a.display_name} (${atlas.engagement.a_to_b_replies}) ↔ ${atlas.participant_b.display_name} (${atlas.engagement.b_to_a_replies})`}
          </h3>
          <p className="hx-fig-sub">
            {atlas.engagement.total_directed_replies === 0
              ? 'Участники могут присутствовать в общих сессиях без прямых направленных ответов.'
              : 'Запустите граф разговора или разметку согласия, чтобы увидеть хронологическую лестницу каждого ответа.'}
          </p>
        </header>
      </section>
    )
  }

  const activeTurn = marks.activeId === null ? undefined : turnsById.get(marks.activeId)
  const speakerNameOf = (turn: LadderTurn) =>
    turn.speakerId === atlas.participant_a.id
      ? atlas.participant_a.display_name
      : atlas.participant_b.display_name

  const colorFor = (kind: LadderKind) => {
    if (kind === 'con') return 'var(--con)'
    if (kind === 'pro') return 'var(--pro)'
    if (kind === 'cla' || kind === 'mix') return 'var(--ink)'
    return 'var(--ink-3)'
  }

  return (
    <section ref={figureRef} className="hx-fig hx-ladder-fig" aria-label="Хронологическая лестница обмена">
      <header className="hx-fig-head">
        <h3>{ladder.headline}</h3>
        <p className="hx-fig-sub">Стрелка идёт от ответившего к адресату. Время течёт вниз.</p>
      </header>

      <div className="hx-ladder-svg-wrap">
        <svg
          viewBox={`0 0 ${ladder.W} ${ladder.H}`}
          className="hx-ladder-svg"
          role="group"
          aria-label={`Обмен ответами между ${atlas.participant_a.display_name} и ${atlas.participant_b.display_name}: ${ladder.total}`}
        >
          {/* Vertical rails */}
          <line
            x1={ladder.xa}
            x2={ladder.xa}
            y1={34}
            y2={ladder.H - 16}
            stroke="var(--line-2)"
            strokeWidth="2"
          />
          <line
            x1={ladder.xb}
            x2={ladder.xb}
            y1={34}
            y2={ladder.H - 16}
            stroke="var(--line-2)"
            strokeWidth="2"
          />
          <text
            x={atlas.participant_a.display_name.length > 12 ? 2 : ladder.xa}
            y={22}
            textAnchor={atlas.participant_a.display_name.length > 12 ? 'start' : 'middle'}
            fontSize="14.5"
            fontWeight="600"
            fill="var(--ink)"
          >
            {atlas.participant_a.display_name}
          </text>
          <text
            x={atlas.participant_b.display_name.length > 12 ? ladder.W - 2 : ladder.xb}
            y={22}
            textAnchor={atlas.participant_b.display_name.length > 12 ? 'end' : 'middle'}
            fontSize="14.5"
            fontWeight="600"
            fill="var(--ink)"
          >
            {atlas.participant_b.display_name}
          </text>

          {ladder.rows.map((row, idx) => {
            if (row.type === 'session') {
              return (
                <g key={`sess-${idx}`}>
                  <rect
                    x={ladder.W / 2 - 74}
                    y={row.y - 12}
                    width={148}
                    height={22}
                    rx={11}
                    fill="var(--surface)"
                  />
                  <text
                    x={ladder.W / 2}
                    y={row.y + 4}
                    textAnchor="middle"
                    fontSize="13"
                    fill="var(--ink-3)"
                  >
                    {row.label}
                  </text>
                </g>
              )
            }

            const { turn, y } = row
            const fromLeft = turn.speakerId === atlas.participant_a.id
            const x1 = fromLeft ? ladder.xa : ladder.xb
            const x2 = fromLeft ? ladder.xb : ladder.xa
            const dir = fromLeft ? 1 : -1
            const col = colorFor(turn.kind)
            const isLabeled = turn.kind !== 'none'

            return (
              <g
                key={`turn-${turn.messageId}`}
                className="hx-ladder-row"
                {...marks.markProps(
                  turn.messageId,
                  `${turn.externalId ? `№ ${turn.externalId}, ` : ''}${speakerNameOf(turn)}, ${formatSessionDateWithYear(turn.sentAt)}. ${turn.label}. ${turn.excerpt.slice(0, 200)}`,
                )}
              >
                <rect
                  x={2}
                  y={y - 15}
                  width={ladder.W - 4}
                  height={40}
                  rx={6}
                  fill="transparent"
                  className="hx-ladder-hit"
                />
                <line
                  x1={x1 + 7 * dir}
                  y1={y}
                  x2={x2 - 14 * dir}
                  y2={y + 14}
                  stroke={col}
                  strokeWidth="2.4"
                  strokeDasharray={isLabeled ? undefined : '4 4'}
                />
                <path
                  d={`M${x2 - 5 * dir} ${y + 14.5}l${-11 * dir} -5.5v11Z`}
                  fill={col}
                />
                {turn.kind === 'con' || turn.kind === 'mix' ? (
                  <path
                    d={`M${x1} ${y - 8}L${x1 + 8} ${y}L${x1} ${y + 8}L${x1 - 8} ${y}Z`}
                    fill={col}
                  />
                ) : turn.kind === 'pro' ? (
                  <rect x={x1 - 6.5} y={y - 6.5} width={13} height={13} rx={2} fill={col} />
                ) : (
                  <circle
                    cx={x1}
                    cy={y}
                    r={5}
                    fill={isLabeled ? col : 'var(--hole)'}
                    stroke={col}
                    strokeWidth="1.6"
                  />
                )}

                {turn.externalId ? (
                  <text
                    x={fromLeft ? x1 - 14 : x1 + 14}
                    y={y + 4.5}
                    textAnchor={fromLeft ? 'end' : 'start'}
                    fontSize="12.5"
                    fill="var(--ink-3)"
                  >
                    № {turn.externalId}
                  </text>
                ) : null}

                <text
                  x={ladder.W / 2}
                  y={y - 1}
                  textAnchor="middle"
                  fontSize="13.5"
                  fontWeight={isLabeled ? '600' : '400'}
                  fill={col}
                  paintOrder="stroke"
                  stroke="var(--surface)"
                  strokeWidth="4"
                  strokeLinejoin="round"
                >
                  {turn.label}
                </text>
                <title>
                  {turn.externalId ? `№ ${turn.externalId} · ` : ''}
                  {turn.label}: {turn.excerpt.slice(0, 140)}
                </title>
              </g>
            )
          })}
        </svg>
      </div>

      <QuoteStrip
        floating
        quote={
          activeTurn
            ? {
                head: (
                  <>
                    <b>{speakerNameOf(activeTurn)}</b>
                    {activeTurn.externalId ? ` · № ${activeTurn.externalId}` : ''} ·{' '}
                    <span>{formatSessionDateWithYear(activeTurn.sentAt)}</span> ·{' '}
                    <span className="hx-chip">{activeTurn.label}</span>
                  </>
                ),
                text: activeTurn.excerpt,
              }
            : null
        }
      />

      <div className="hx-ribbon-key">
        {ladder.hasCon ? (
          <span>
            <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M10 2L18 10L10 18L2 10Z" fill="var(--con)" />
            </svg>
            Возражение
          </span>
        ) : null}
        {ladder.hasPro ? (
          <span>
            <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true">
              <rect x="3" y="3" width="14" height="14" rx="2.5" fill="var(--pro)" />
            </svg>
            Согласие
          </span>
        ) : null}
        {ladder.hasCla ? (
          <span>
            <i className="hx-mk hx-mk-line" /> Уточнение
          </span>
        ) : null}
        {ladder.hasNone ? (
          <span>
            <i className="hx-mk hx-mk-dashline" />{' '}
            {atlas.expressed_alignment.status === 'unavailable'
              ? 'Согласие и возражение ещё не считали'
              : 'Метки нет'}
          </span>
        ) : null}
        <MarkHint on="на строку" what="ответ" />
      </div>
      {ladder.available > LADDER_LIMIT ? (
        <p className="ov-note">
          {showAll
            ? `Показаны все ответы: ${ladder.available}. `
            : `Показаны первые ${LADDER_LIMIT} из ${ladder.available} ответов. `}
          <button type="button" className="ov-link" onClick={() => setShowAll((prev) => !prev)}>
            {showAll ? 'Свернуть' : 'Показать все'}
          </button>
        </p>
      ) : null}
    </section>
  )
}

function UnitSquaresRow({
  filled,
  total,
  variant = 'accent',
}: {
  filled: number
  total: number
  variant?: 'accent' | 'con' | 'pro' | 'ink' | 'hollow'
}) {
  const safeTotal = Math.max(0, total)
  const safeFilled = Math.max(0, Math.min(filled, safeTotal))
  if (safeTotal === 0) return null

  // For compact counts (<= 36) render exact 1:1 isotype squares; above 36 fall back to proportional bar
  if (safeTotal > 36) {
    const pct = (safeFilled / safeTotal) * 100
    return (
      <div className="hx-rng" aria-hidden="true">
        <i className="hx-rng-fill" style={{ width: `${pct}%` }} />
      </div>
    )
  }

  return (
    <span className={`hx-units ${variant === 'accent' ? 'sm' : 'md'}`} aria-hidden="true">
      {Array.from({ length: safeFilled }).map((_, i) => (
        <i key={`f-${i}`} className={`hx-u-${variant}`} />
      ))}
      {Array.from({ length: safeTotal - safeFilled }).map((_, i) => (
        <i key={`e-${i}`} className="hx-u-hollow" />
      ))}
    </span>
  )
}

export function PairIsotypeSummary({ atlas }: { atlas: RelationshipPairAtlas }) {
  const aName = atlas.participant_a.display_name
  const bName = atlas.participant_b.display_name
  const aToB = atlas.engagement.a_to_b_replies
  const bToA = atlas.engagement.b_to_a_replies
  const totalDir = atlas.engagement.total_directed_replies

  const balanceTitle =
    totalDir === 0
      ? 'Прямых ответов нет'
      : totalDir <= 2
        ? 'Ответов мало'
        : Math.abs(aToB - bToA) <= 1 || Math.min(aToB, bToA) / Math.max(1, aToB, bToA) >= 0.65
          ? 'Отвечают почти поровну'
          : 'Отвечают неровно'

  // Count unique labeled messages to compute exact "Без метки" count
  const uniqueLabeledIds = new Set<string>([
    ...atlas.expressed_alignment.agreeing_episodes.map((e) => e.message_id),
    ...atlas.expressed_alignment.disagreeing_episodes.map((e) => e.message_id),
    ...atlas.expressed_alignment.uncertain_or_repair_episodes.map((e) => e.message_id),
  ])
  const labeledMsgCount = uniqueLabeledIds.size
  const unlabeledCount = Math.max(0, totalDir - labeledMsgCount)

  return (
    <div className="vw-stack">
      <section className="hx-people-col" aria-label="Симметрия ответов пары">
        <header className="hx-people-col-head">
          <h3>{balanceTitle}</h3>
          <p>Закрашены ответы, данные именно в этой паре.</p>
        </header>

        <div className="hx-pair-dir-list">
          <div className="hx-pair-dir-item">
            <div className="hx-pair-dir-top">
              <b>
                {aName} → {bName}
              </b>
              <span className="hx-num">
                {atlas.baseline.a_full_snapshot_to_b_replies} из{' '}
                {atlas.baseline.a_total_explicit_replies}
              </span>
            </div>
            <UnitSquaresRow
              filled={atlas.baseline.a_full_snapshot_to_b_replies}
              total={Math.max(
                atlas.baseline.a_total_explicit_replies,
                atlas.baseline.a_full_snapshot_to_b_replies,
              )}
              variant="accent"
            />
            <p className="hx-pair-dir-meta">
              {shareRu(atlas.baseline.a_share_directed_to_b)} всех ответов, обычная пауза{' '}
              {latencyRu(atlas.engagement.median_a_to_b_latency_seconds)}
            </p>
          </div>

          <div className="hx-pair-dir-item">
            <div className="hx-pair-dir-top">
              <b>
                {bName} → {aName}
              </b>
              <span className="hx-num">
                {atlas.baseline.b_full_snapshot_to_a_replies} из{' '}
                {atlas.baseline.b_total_explicit_replies}
              </span>
            </div>
            <UnitSquaresRow
              filled={atlas.baseline.b_full_snapshot_to_a_replies}
              total={Math.max(
                atlas.baseline.b_total_explicit_replies,
                atlas.baseline.b_full_snapshot_to_a_replies,
              )}
              variant="accent"
            />
            <p className="hx-pair-dir-meta">
              {shareRu(atlas.baseline.b_share_directed_to_a)} всех ответов, обычная пауза{' '}
              {latencyRu(atlas.engagement.median_b_to_a_latency_seconds)}
            </p>
          </div>
        </div>

        <p className="hx-people-col-foot">
          Начали разговор: {aName} {atlas.engagement.a_initiations}, {bName}{' '}
          {atlas.engagement.b_initiations}. Обменов от трёх реплик:{' '}
          {atlas.engagement.sustained_exchange_count}. Ответов от 60 символов:{' '}
          {atlas.engagement.substantive_turn_count}
          {atlas.engagement.substantive_turn_share !== null
            ? ` (${shareRu(atlas.engagement.substantive_turn_share)})`
            : ''}
          .
        </p>
      </section>

      {atlas.expressed_alignment.status === 'observed' ? (
        <section className="hx-people-col hx-pair-align-col" aria-label="Согласие и возражение">
          <header className="hx-people-col-head">
            <h3>Согласие и возражение</h3>
            <p>
              Метки есть у {labeledMsgCount} из {totalDir} ответов.
            </p>
          </header>

          <div className="hx-align-isotype-rows">
            {(
              [
                ['Возражение', atlas.expressed_alignment.disagreeing_count, 'con'],
                ['Согласие', atlas.expressed_alignment.agreeing_count, 'pro'],
                ['Уточнение', atlas.expressed_alignment.uncertain_or_repair_count, 'ink'],
                ['Без метки', unlabeledCount, 'hollow'],
              ] as const
            ).map(([label, count, variant]) => (
              <div className="hx-align-iso-row" key={label}>
                <span className="hx-align-iso-lbl">{label}</span>
                <span className="hx-align-iso-sq">
                  {count > 0 ? (
                    <UnitSquaresRow
                      filled={variant === 'hollow' ? 0 : count}
                      total={count}
                      variant={variant}
                    />
                  ) : (
                    <span className="hx-align-iso-none">—</span>
                  )}
                </span>
                <b className="hx-num">{count}</b>
              </div>
            ))}
          </div>

          {atlas.expressed_alignment.agreeing_count +
            atlas.expressed_alignment.disagreeing_count +
            atlas.expressed_alignment.uncertain_or_repair_count >
          labeledMsgCount ? (
            <p className="hx-people-col-foot">
              Одна реплика может нести сразу две метки (например, согласие с оговоркой).
            </p>
          ) : null}
        </section>
      ) : null}
    </div>
  )
}
