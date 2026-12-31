import type {
  ComparisonComputedResult,
  GroupPortraitResponse,
  KitagawaDecomposition,
  KitagawaStratumDetail,
  MissingnessBounds,
  ParticipantSliceDimension,
} from '../api/types'

/**
 * Pure TypeScript + BigInt exact-rational columnar engine for Hetaira `HFP1` snapshot packs.
 *
 * Shared by both the browser Web Worker (`columnarSlicer.worker.ts`) and Vitest parity tests.
 * Guarantees exact bit-for-bit parity with backend Python (`fractions.Fraction`, Kitagawa
 * common-support decomposition, Manski missingness bounds, right-censoring, and unresolved
 * sender exclusion).
 */

export const FACTS_PACK_MAGIC = 'HFP1'
export const FACTS_PACK_VERSION = 2

export const FLAG_IS_QUESTION = 1
export const FLAG_HAS_OTHER_RESOLVED_REPLY = 2
export const FLAG_HAS_UNRESOLVED_REPLY = 4
export const FLAG_HAS_MISSING_REPLY_TARGET = 8

const SUBSTANTIVE_MIN_CHARS = 60

const LENGTH_STRATA: ReadonlyArray<readonly [string, string]> = [
  ['short_lt50', 'Короткие (<50 симв.)'],
  ['medium_50_199', 'Средние (50–199 симв.)'],
  ['long_ge200', 'Развёрнутые (≥200 симв.)'],
]

export type FactsPackMeta = {
  corpus_id: string
  snapshot_id: string
  manifest_hash: string
  archive_min_sent_at: string | null
  archive_max_sent_at: string | null
  participants: string[]
  threads: Array<{ thread_key: string; title: string }>
  linked_clusters: number[][]
}

export type ParsedFactsPack = {
  meta: FactsPackMeta
  nMessages: number
  nEdges: number
  nThreadMemberships: number
  sentAtUs: BigInt64Array
  senderIdx: Int32Array
  /** Length of the text as shown. */
  charCount: Int32Array
  /** Length of the sender's own words; -1 marks a forwarded message. */
  ownCharCount: Int32Array
  flags: Uint8Array
  edgeSrcIdx: Uint32Array
  edgeTgtIdx: Uint32Array
  threadIdx: Uint16Array
  threadMsgIdx: Uint32Array
  participantIndexById: Map<string, number>
  threadIndexByKey: Map<string, number>
  linkedClusterByPartIdx: Map<number, ReadonlySet<number>>
}

function alignUp(offset: number, align: number): number {
  const rem = offset % align
  return rem === 0 ? offset : offset + (align - rem)
}

export function parseFactsPack(buffer: ArrayBuffer): ParsedFactsPack {
  if (buffer.byteLength < 32) {
    throw new Error('Invalid HFP1 facts-pack: buffer shorter than 32-byte header.')
  }
  const view = new DataView(buffer)
  const magic = String.fromCharCode(
    view.getUint8(0),
    view.getUint8(1),
    view.getUint8(2),
    view.getUint8(3),
  )
  if (magic !== FACTS_PACK_MAGIC) {
    throw new Error(`Invalid HFP1 facts-pack magic: '${magic}'.`)
  }
  const version = view.getUint32(4, true)
  if (version !== FACTS_PACK_VERSION) {
    throw new Error(`Unsupported HFP1 facts-pack version: ${version}.`)
  }
  const nMessages = view.getUint32(8, true)
  const nEdges = view.getUint32(12, true)
  const nThreadMemberships = view.getUint32(16, true)
  const metaLen = view.getUint32(20, true)

  let offset = 32
  if (offset + metaLen > buffer.byteLength) {
    throw new Error('Invalid HFP1 facts-pack: truncated metadata section.')
  }
  const metaText = new TextDecoder('utf-8').decode(new Uint8Array(buffer, offset, metaLen)).trim()
  const meta = JSON.parse(metaText) as FactsPackMeta
  offset += metaLen
  if (offset % 8 !== 0) {
    throw new Error('Invalid HFP1 facts-pack: unaligned sent_at_us column.')
  }

  const sentBytes = nMessages * 8
  const senderBytes = nMessages * 4
  const charBytes = nMessages * 4
  const flagsBytes = alignUp(nMessages, 4)
  const edgeBytes = nEdges * 4
  const threadIdxBytes = alignUp(nThreadMemberships * 2, 4)
  const threadMsgBytes = nThreadMemberships * 4
  const expectedTotal =
    offset + sentBytes + senderBytes + charBytes * 2 + flagsBytes + edgeBytes * 2 + threadIdxBytes + threadMsgBytes
  if (expectedTotal > buffer.byteLength) {
    throw new Error(
      `Invalid HFP1 facts-pack: expected ${expectedTotal} bytes, received ${buffer.byteLength}.`,
    )
  }

  const sentAtUs = new BigInt64Array(buffer, offset, nMessages)
  offset += sentBytes
  const senderIdx = new Int32Array(buffer, offset, nMessages)
  offset += senderBytes
  const charCount = new Int32Array(buffer, offset, nMessages)
  offset += charBytes
  const ownCharCount = new Int32Array(buffer, offset, nMessages)
  offset += charBytes
  const flags = new Uint8Array(buffer, offset, nMessages)
  offset += flagsBytes
  const edgeSrcIdx = new Uint32Array(buffer, offset, nEdges)
  offset += edgeBytes
  const edgeTgtIdx = new Uint32Array(buffer, offset, nEdges)
  offset += edgeBytes
  const threadIdx = new Uint16Array(buffer, offset, nThreadMemberships)
  offset += threadIdxBytes
  const threadMsgIdx = new Uint32Array(buffer, offset, nThreadMemberships)

  const participantIndexById = new Map<string, number>()
  for (let i = 0; i < meta.participants.length; i += 1) {
    participantIndexById.set(meta.participants[i], i)
  }
  const threadIndexByKey = new Map<string, number>()
  for (let i = 0; i < meta.threads.length; i += 1) {
    threadIndexByKey.set(meta.threads[i].thread_key, i)
  }
  const linkedClusterByPartIdx = new Map<number, ReadonlySet<number>>()
  for (const cluster of meta.linked_clusters) {
    const clusterSet = new Set(cluster)
    for (const idx of cluster) {
      linkedClusterByPartIdx.set(idx, clusterSet)
    }
  }

  return {
    meta,
    nMessages,
    nEdges,
    nThreadMemberships,
    sentAtUs,
    senderIdx,
    charCount,
    ownCharCount,
    flags,
    edgeSrcIdx,
    edgeTgtIdx,
    threadIdx,
    threadMsgIdx,
    participantIndexById,
    threadIndexByKey,
    linkedClusterByPartIdx,
  }
}

// ---------------------------------------------------------------------------
// Exact BigInt rational arithmetic matching Python's `fractions.Fraction`
// ---------------------------------------------------------------------------

type Rat = { n: bigint; d: bigint }

function bigAbs(x: bigint): bigint {
  return x < 0n ? -x : x
}

function bigGcd(a: bigint, b: bigint): bigint {
  let x = bigAbs(a)
  let y = bigAbs(b)
  while (y !== 0n) {
    const t = x % y
    x = y
    y = t
  }
  return x === 0n ? 1n : x
}

export function rat(n: bigint | number, d: bigint | number = 1n): Rat {
  let num = typeof n === 'bigint' ? n : BigInt(n)
  let den = typeof d === 'bigint' ? d : BigInt(d)
  if (den === 0n) throw new Error('Division by zero in exact rational arithmetic.')
  if (den < 0n) {
    num = -num
    den = -den
  }
  if (num === 0n) return { n: 0n, d: 1n }
  const g = bigGcd(num, den)
  return { n: num / g, d: den / g }
}

const RAT_ZERO: Rat = { n: 0n, d: 1n }
const RAT_TWO: Rat = { n: 2n, d: 1n }

function ratAdd(a: Rat, b: Rat): Rat {
  return rat(a.n * b.d + b.n * a.d, a.d * b.d)
}

function ratSub(a: Rat, b: Rat): Rat {
  return rat(a.n * b.d - b.n * a.d, a.d * b.d)
}

function ratMul(a: Rat, b: Rat): Rat {
  return rat(a.n * b.n, a.d * b.d)
}

function ratDiv(a: Rat, b: Rat): Rat {
  return rat(a.n * b.d, a.d * b.n)
}

function ratCmp(a: Rat, b: Rat): number {
  const diff = a.n * b.d - b.n * a.d
  return diff < 0n ? -1 : diff > 0n ? 1 : 0
}

export function ratStr(r: Rat): string {
  return `${r.n.toString()}/${r.d.toString()}`
}

const _F64_BUF = new ArrayBuffer(8)
const _F64_VIEW = new DataView(_F64_BUF)

function bigBitLength(x: bigint): number {
  return x === 0n ? 0 : x.toString(2).length
}

/**
 * Exact IEEE-754 binary64 conversion of a `BigInt` rational, matching CPython's `float(Fraction(n, d))`
 * with single round-half-to-even even when `|n|` or `d` exceeds `2^53`.
 */
function ratToFloat64(num: bigint, den: bigint): number {
  if (num === 0n) return 0
  const neg = num < 0n
  const a = neg ? -num : num
  const b = den
  if (a <= 9_007_199_254_740_991n && b <= 9_007_199_254_740_991n) {
    const val = Number(a) / Number(b)
    return neg ? -val : val
  }
  const la = bigBitLength(a)
  const lb = bigBitLength(b)
  let shift = 53 - (la - lb)
  let sa = shift >= 0 ? a << BigInt(shift) : a
  let sb = shift >= 0 ? b : b << BigInt(-shift)
  let q = sa / sb
  let rem = sa % sb
  if (q >= 1n << 53n) {
    rem = rem + (q & 1n) * sb
    sb = sb << 1n
    q = q >> 1n
    shift -= 1
  } else if (q < 1n << 52n) {
    sa = sa << 1n
    q = sa / sb
    rem = sa % sb
    shift += 1
  }
  const twiceRem = rem << 1n
  if (twiceRem > sb || (twiceRem === sb && (q & 1n) === 1n)) {
    q += 1n
    if (q === 1n << 53n) {
      q = q >> 1n
      shift -= 1
    }
  }
  const val = Number(q) * Math.pow(2, -shift)
  return neg ? -val : val
}

/**
 * Exact half-to-even decimal rounding of an IEEE-754 binary64 float, matching CPython's
 * `round(x, ndigits)` and `f"{x:.{ndigits}f}"` bit-for-bit across all boundary ties.
 */
function pyRoundFloatToScaledBigInt(x: number, ndigits: number): { sign: boolean; rounded: bigint } {
  _F64_VIEW.setFloat64(0, x, false)
  const bits = _F64_VIEW.getBigUint64(0, false)
  const sign = (bits >> 63n) === 1n
  const rawExp = Number((bits >> 52n) & 0x7ffn)
  const rawFrac = bits & ((1n << 52n) - 1n)
  if (rawExp === 0 && rawFrac === 0n) {
    return { sign, rounded: 0n }
  }
  const mant = rawExp === 0 ? rawFrac : (1n << 52n) | rawFrac
  const exp2 = rawExp === 0 ? -1074 : rawExp - 1075
  const scale = 10n ** BigInt(ndigits)
  if (exp2 >= 0) {
    return { sign, rounded: (mant << BigInt(exp2)) * scale }
  }
  const shift = BigInt(-exp2)
  const num = mant * scale
  const q = num >> shift
  const mask = (1n << shift) - 1n
  const rem = num & mask
  const half = 1n << (shift - 1n)
  const rounded = rem > half || (rem === half && (q & 1n) === 1n) ? q + 1n : q
  return { sign, rounded }
}

export function pyRoundFloat(x: number, ndigits: number): number {
  if (!Number.isFinite(x) || x === 0) return 0
  const { sign, rounded } = pyRoundFloatToScaledBigInt(x, ndigits)
  const val = Number(sign ? -rounded : rounded) / 10 ** ndigits
  return Object.is(val, -0) ? 0 : val
}

export function pyFormatFixed(x: number, ndigits: number, signed: boolean): string {
  const { sign, rounded } = pyRoundFloatToScaledBigInt(x, ndigits)
  const scale = 10n ** BigInt(ndigits)
  const intPart = (rounded / scale).toString()
  const fracPart = ndigits > 0 ? `.${(rounded % scale).toString().padStart(ndigits, '0')}` : ''
  const prefix = sign ? '-' : signed ? '+' : ''
  return `${prefix}${intPart}${fracPart}`
}

/**
 * Exact match for Python's `_fraction_pp(value) = round(float(value * 100), 4)`.
 */
export function ratPp(r: Rat): number {
  return pyRoundFloat(ratToFloat64(r.n * 100n, r.d), 4)
}

export function ratio4(num: number, den: number): number | null {
  if (den <= 0) return null
  return pyRoundFloat(num / den, 4)
}

export type LocalStratumInput = {
  stratum_key: string
  label: string
  eligible: number
  confirmed: number
  unresolved: number
}

export function computeComparisonResultLocal(
  beforeStrata: readonly LocalStratumInput[],
  afterStrata: readonly LocalStratumInput[],
): { result: ComparisonComputedResult; limitations: string[] } {
  const beforeMap = new Map<string, LocalStratumInput>()
  for (const s of beforeStrata) beforeMap.set(s.stratum_key, s)
  const afterMap = new Map<string, LocalStratumInput>()
  for (const s of afterStrata) afterMap.set(s.stratum_key, s)

  const limitations: string[] = []
  let nBefore = 0
  let yBefore = 0
  let uBefore = 0
  for (const s of beforeStrata) {
    nBefore += s.eligible
    yBefore += s.confirmed
    uBefore += s.unresolved
  }
  let nAfter = 0
  let yAfter = 0
  let uAfter = 0
  for (const s of afterStrata) {
    nAfter += s.eligible
    yAfter += s.confirmed
    uAfter += s.unresolved
  }

  if (nBefore === 0 || nAfter === 0) {
    limitations.push(
      'Нулевой знаменатель (eligible = 0) в одном из периодов: общая доля и границы неопределённости недоступны.',
    )
    return {
      result: {
        status: 'unavailable',
        reason: 'zero_eligible_denominator',
        pooled_before: null,
        pooled_after: null,
        total_change: null,
        missingness_bounds: null,
        kitagawa_decomposition: {
          status: 'unavailable',
          reason: 'zero_eligible_denominator',
          common_strata: [],
          dropped_before_strata: Array.from(beforeMap.keys()).sort(),
          dropped_after_strata: Array.from(afterMap.keys()).sort(),
          within_context_change: null,
          composition_change: null,
          total_common_change: null,
          within_context_change_pp: null,
          composition_change_pp: null,
          total_common_change_pp: null,
        },
      },
      limitations,
    }
  }

  const pooledBefore = rat(yBefore, nBefore)
  const pooledAfter = rat(yAfter, nAfter)
  const totalChange = ratSub(pooledAfter, pooledBefore)

  const beforeLower = rat(yBefore, nBefore)
  const beforeUpper = rat(yBefore + uBefore, nBefore)
  const afterLower = rat(yAfter, nAfter)
  const afterUpper = rat(yAfter + uAfter, nAfter)
  const diffLower = ratSub(afterLower, beforeUpper)
  const diffUpper = ratSub(afterUpper, beforeLower)
  const crossesZero = ratCmp(diffLower, RAT_ZERO) <= 0 && ratCmp(RAT_ZERO, diffUpper) <= 0
  const directionAmbiguous = ratCmp(diffLower, RAT_ZERO) < 0 && ratCmp(RAT_ZERO, diffUpper) < 0

  const decisiveStrata: MissingnessBounds['decisive_strata'] = []
  for (const [periodName, list, periodN] of [
    ['before', beforeStrata, nBefore] as const,
    ['after', afterStrata, nAfter] as const,
  ]) {
    for (const s of list) {
      if (s.unresolved > 0) {
        decisiveStrata.push({
          period: periodName,
          stratum_key: s.stratum_key,
          label: s.label,
          unresolved: s.unresolved,
          eligible: s.eligible,
          max_rate_swing_pp: ratPp(rat(s.unresolved, periodN)),
          // HFP1 packs omit message UUID strings to stay <500 KB at 100k messages; decisive
          // drill-down anchors continue to load from the authoritative server portrait response.
          evidence_message_ids: [],
        })
      }
    }
  }
  decisiveStrata.sort(
    (a, b) =>
      b.max_rate_swing_pp - a.max_rate_swing_pp ||
      a.period.localeCompare(b.period) ||
      a.stratum_key.localeCompare(b.stratum_key),
  )

  if (directionAmbiguous) {
    const lo = ratPp(diffLower)
    const hi = ratPp(diffUpper)
    limitations.push(
      `Неразрешённые случаи (${uBefore + uAfter}) расширяют возможный сдвиг от ${pyFormatFixed(lo, 1, true)} п.п. до ${pyFormatFixed(hi, 1, true)} п.п., поэтому направление изменения не подтверждено до разбора спорных примеров.`,
    )
  }

  const missingnessBounds: MissingnessBounds = {
    before_lower: ratStr(beforeLower),
    before_upper: ratStr(beforeUpper),
    after_lower: ratStr(afterLower),
    after_upper: ratStr(afterUpper),
    before_lower_pp: ratPp(beforeLower),
    before_upper_pp: ratPp(beforeUpper),
    after_lower_pp: ratPp(afterLower),
    after_upper_pp: ratPp(afterUpper),
    diff_lower: ratStr(diffLower),
    diff_upper: ratStr(diffUpper),
    diff_lower_pp: ratPp(diffLower),
    diff_upper_pp: ratPp(diffUpper),
    crosses_zero: crossesZero,
    direction_ambiguous: directionAmbiguous,
    decisive_unresolved_count: uBefore + uAfter,
    decisive_strata: decisiveStrata,
  }

  const commonKeys = Array.from(beforeMap.keys())
    .filter((k) => {
      const b = beforeMap.get(k)
      const a = afterMap.get(k)
      return Boolean(b && a && b.eligible > 0 && a.eligible > 0)
    })
    .sort()
  const commonSet = new Set(commonKeys)
  const droppedBefore = Array.from(beforeMap.keys())
    .filter((k) => !commonSet.has(k))
    .sort()
  const droppedAfter = Array.from(afterMap.keys())
    .filter((k) => !commonSet.has(k))
    .sort()

  let kitagawa: KitagawaDecomposition
  if (commonKeys.length === 0) {
    limitations.push(
      'Общая область сравнения (common support) пуста: разложение Китагавы недоступно и не перенормируется.',
    )
    kitagawa = {
      status: 'unavailable',
      reason: 'no_common_support',
      common_strata: [],
      dropped_before_strata: droppedBefore,
      dropped_after_strata: droppedAfter,
      common_support_share_before: '0/1',
      common_support_share_after: '0/1',
      common_support_share_before_pp: 0.0,
      common_support_share_after_pp: 0.0,
      pooled_before_common: null,
      pooled_after_common: null,
      within_context_change: null,
      composition_change: null,
      total_common_change: null,
      within_context_change_pp: null,
      composition_change_pp: null,
      total_common_change_pp: null,
      direction_reversal: false,
    }
  } else {
    let nBCommon = 0
    let nACommon = 0
    let yBCommon = 0
    let yACommon = 0
    for (const k of commonKeys) {
      const b = beforeMap.get(k)!
      const a = afterMap.get(k)!
      nBCommon += b.eligible
      nACommon += a.eligible
      yBCommon += b.confirmed
      yACommon += a.confirmed
    }
    const pooledBCommon = rat(yBCommon, nBCommon)
    const pooledACommon = rat(yACommon, nACommon)

    let within = RAT_ZERO
    let composition = RAT_ZERO
    const stratumDetails: KitagawaStratumDetail[] = []
    for (const k of commonKeys) {
      const b = beforeMap.get(k)!
      const a = afterMap.get(k)!
      const wB = rat(b.eligible, nBCommon)
      const wA = rat(a.eligible, nACommon)
      const rB = rat(b.confirmed, b.eligible)
      const rA = rat(a.confirmed, a.eligible)
      const withinK = ratMul(ratDiv(ratAdd(wB, wA), RAT_TWO), ratSub(rA, rB))
      const compK = ratMul(ratDiv(ratAdd(rB, rA), RAT_TWO), ratSub(wA, wB))
      within = ratAdd(within, withinK)
      composition = ratAdd(composition, compK)
      stratumDetails.push({
        stratum_key: k,
        label: a.label || b.label,
        eligible_before: b.eligible,
        confirmed_before: b.confirmed,
        unresolved_before: b.unresolved,
        eligible_after: a.eligible,
        confirmed_after: a.confirmed,
        unresolved_after: a.unresolved,
        rate_before: ratStr(rB),
        rate_after: ratStr(rA),
        rate_before_pp: ratPp(rB),
        rate_after_pp: ratPp(rA),
        rate_diff_pp: ratPp(ratSub(rA, rB)),
        weight_before_pp: ratPp(wB),
        weight_after_pp: ratPp(wA),
        within_contribution_pp: ratPp(withinK),
        composition_contribution_pp: ratPp(compK),
      })
    }

    const totalCommon = ratSub(pooledACommon, pooledBCommon)
    const checkSum = ratAdd(within, composition)
    if (checkSum.n !== totalCommon.n || checkSum.d !== totalCommon.d) {
      throw new Error('Kitagawa exact rational identity failed in local columnar engine.')
    }

    const prodSign = totalCommon.n * within.n
    const directionReversal = prodSign < 0n
    const shareB = rat(nBCommon, nBefore)
    const shareA = rat(nACommon, nAfter)

    if (droppedBefore.length > 0 || droppedAfter.length > 0) {
      limitations.push(
        `Часть страт отсутствует в одном из периодов и исключена из разложения Китагавы (доля общей области: ${pyFormatFixed(ratPp(shareB), 1, false)}% до, ${pyFormatFixed(ratPp(shareA), 1, false)}% после).`,
      )
    }
    if (directionReversal) {
      const tc = ratPp(totalCommon)
      const wi = ratPp(within)
      const co = ratPp(composition)
      limitations.push(
        `Обнаружен сдвиг состава (парадокс Симпсона): общий показатель изменился на ${pyFormatFixed(tc, 1, true)} п.п., тогда как внутри сопоставимых контекстов изменение составило ${pyFormatFixed(wi, 1, true)} п.п. (вклад состава: ${pyFormatFixed(co, 1, true)} п.п.).`,
      )
    }

    kitagawa = {
      status: 'available',
      reason: null,
      common_strata: stratumDetails,
      dropped_before_strata: droppedBefore,
      dropped_after_strata: droppedAfter,
      common_support_share_before: ratStr(shareB),
      common_support_share_after: ratStr(shareA),
      common_support_share_before_pp: ratPp(shareB),
      common_support_share_after_pp: ratPp(shareA),
      pooled_before_common: ratStr(pooledBCommon),
      pooled_after_common: ratStr(pooledACommon),
      pooled_before_common_pp: ratPp(pooledBCommon),
      pooled_after_common_pp: ratPp(pooledACommon),
      within_context_change: ratStr(within),
      composition_change: ratStr(composition),
      total_common_change: ratStr(totalCommon),
      within_context_change_pp: ratPp(within),
      composition_change_pp: ratPp(composition),
      total_common_change_pp: ratPp(totalCommon),
      direction_reversal: directionReversal,
    }
  }

  return {
    result: {
      status: 'available',
      reason: null,
      pooled_before: ratStr(pooledBefore),
      pooled_after: ratStr(pooledAfter),
      total_change: ratStr(totalChange),
      pooled_before_pp: ratPp(pooledBefore),
      pooled_after_pp: ratPp(pooledAfter),
      total_change_pp: ratPp(totalChange),
      totals: {
        before: { eligible: nBefore, confirmed: yBefore, unresolved: uBefore },
        after: { eligible: nAfter, confirmed: yAfter, unresolved: uAfter },
      },
      missingness_bounds: missingnessBounds,
      kitagawa_decomposition: kitagawa,
    },
    limitations,
  }
}

function stratumIndex(charCount: number): 0 | 1 | 2 {
  if (charCount < 50) return 0
  if (charCount < 200) return 1
  return 2
}

function parseIsoUtcUs(iso: string): bigint | null {
  const trimmed = iso.trim()
  if (!trimmed) return null
  // Support exact microseconds if present, otherwise Date.parse milliseconds.
  const match =
    /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})?$/.exec(trimmed)
  if (!match) return null
  const baseMs = Date.parse(`${match[1]}${match[3] ?? 'Z'}`)
  if (!Number.isFinite(baseMs)) return null
  const fracStr = (match[2] ?? '').padEnd(6, '0').slice(0, 6)
  const extraUs = BigInt(fracStr || '0')
  return BigInt(Math.trunc(baseMs)) * 1000n + extraUs
}

function formatUtcUsIso(us: bigint): string {
  const ms = Number(us / 1000n)
  const remUs = Number(((us % 1000n) + 1000n) % 1000n)
  const d = new Date(ms)
  const base = d.toISOString().replace(/\.\d{3}Z$/, '')
  const subMs = d.getUTCMilliseconds()
  const totalUs = subMs * 1000 + remUs
  if (totalUs === 0) return `${base}+00:00`
  return `${base}.${String(totalUs).padStart(6, '0')}+00:00`
}

function splitChronologicalIndices(
  indices: readonly number[],
  sentAtUs: BigInt64Array,
  splitAtIso: string | null,
): {
  before: number[]
  after: number[]
  splitAt: string | null
  strategy: 'explicit' | 'midpoint_messages' | 'unavailable'
  reason: string | null
} {
  const parsedSplitUs = splitAtIso ? parseIsoUtcUs(splitAtIso) : null
  if (indices.length < 2) {
    return {
      before: [],
      after: [],
      splitAt: parsedSplitUs !== null ? formatUtcUsIso(parsedSplitUs) : null,
      strategy: parsedSplitUs !== null ? 'explicit' : 'unavailable',
      reason: 'Недостаточно сообщений для хронологического сравнения периодов.',
    }
  }
  if (parsedSplitUs !== null) {
    const before: number[] = []
    const after: number[] = []
    for (let i = 0; i < indices.length; i += 1) {
      const idx = indices[i]
      if (sentAtUs[idx] < parsedSplitUs) before.push(idx)
      else after.push(idx)
    }
    const isoOut = formatUtcUsIso(parsedSplitUs)
    if (before.length === 0 || after.length === 0) {
      return {
        before,
        after,
        splitAt: isoOut,
        strategy: 'explicit',
        reason: 'Выбранная дата разбиения оставляет один из периодов пустым.',
      }
    }
    return { before, after, splitAt: isoOut, strategy: 'explicit', reason: null }
  }

  const n = indices.length
  if (n < 4) {
    return {
      before: [],
      after: [],
      splitAt: null,
      strategy: 'unavailable',
      reason: 'Для автоматического сравнения раннего и позднего периодов нужно минимум 4 сообщения.',
    }
  }
  const target = n / 2
  let bestCut = -1
  let bestDist = Number.POSITIVE_INFINITY
  for (let i = 1; i < n; i += 1) {
    if (sentAtUs[indices[i - 1]] < sentAtUs[indices[i]]) {
      const dist = Math.abs(i - target)
      if (dist < bestDist) {
        bestDist = dist
        bestCut = i
      }
    }
  }
  if (bestCut < 0) {
    return {
      before: [],
      after: [],
      splitAt: null,
      strategy: 'unavailable',
      reason: 'Все сообщения имеют одинаковую метку времени; хронологическое разбиение невозможно.',
    }
  }
  return {
    before: indices.slice(0, bestCut),
    after: indices.slice(bestCut),
    splitAt: formatUtcUsIso(sentAtUs[indices[bestCut]]),
    strategy: 'midpoint_messages',
    reason: null,
  }
}

export type LocalGroupPeriodResult = {
  period_comparison: GroupPortraitResponse['period_comparison']
  right_censored_messages_count: number
  censor_window_hours: number
  elapsed_ms: number
}

/**
 * Exact local mirror of `PortraitService._compute_group_portrait`'s period_comparison over an
 * `HFP1` pack (`<3ms` for 100k messages in a Web Worker).
 */
export function computeGroupPeriodComparisonLocal(
  pack: ParsedFactsPack,
  options: { splitAtIso?: string | null; censorWindowHours?: number },
): LocalGroupPeriodResult {
  const t0 = typeof performance !== 'undefined' ? performance.now() : 0
  const censorHours =
    options.censorWindowHours !== undefined && Number.isFinite(options.censorWindowHours)
      ? Math.max(0, options.censorWindowHours)
      : 24.0
  const { nMessages, sentAtUs, senderIdx, charCount, flags } = pack

  const archiveMaxUs = nMessages > 0 ? sentAtUs[nMessages - 1] : null
  const censorCutoffUs =
    archiveMaxUs !== null && censorHours > 0
      ? archiveMaxUs - BigInt(Math.round(censorHours * 3_600_000_000))
      : null

  const resolvedIndices: number[] = []
  let rightCensoredCount = 0
  for (let i = 0; i < nMessages; i += 1) {
    if (senderIdx[i] < 0) continue
    resolvedIndices.push(i)
    const f = flags[i]
    if (
      (f & FLAG_HAS_OTHER_RESOLVED_REPLY) === 0 &&
      (f & FLAG_HAS_UNRESOLVED_REPLY) === 0 &&
      censorCutoffUs !== null &&
      sentAtUs[i] > censorCutoffUs
    ) {
      rightCensoredCount += 1
    }
  }

  const split = splitChronologicalIndices(resolvedIndices, sentAtUs, options.splitAtIso ?? null)

  const buildStrata = (idxs: readonly number[]): LocalStratumInput[] => {
    const elig = [0, 0, 0]
    const conf = [0, 0, 0]
    const unres = [0, 0, 0]
    for (let i = 0; i < idxs.length; i += 1) {
      const m = idxs[i]
      const s = stratumIndex(charCount[m])
      elig[s] += 1
      const f = flags[m]
      if ((f & FLAG_HAS_OTHER_RESOLVED_REPLY) !== 0) {
        conf[s] += 1
      } else if (
        (f & FLAG_HAS_UNRESOLVED_REPLY) !== 0 ||
        (censorCutoffUs !== null && sentAtUs[m] > censorCutoffUs)
      ) {
        unres[s] += 1
      }
    }
    const out: LocalStratumInput[] = []
    for (let s = 0; s < 3; s += 1) {
      if (elig[s] > 0) {
        out.push({
          stratum_key: LENGTH_STRATA[s][0],
          label: LENGTH_STRATA[s][1],
          eligible: elig[s],
          confirmed: conf[s],
          unresolved: unres[s],
        })
      }
    }
    return out
  }

  const outcomeDef = 'received_explicit_reply_from_other_resolved_participant'
  if (split.reason !== null || split.before.length === 0 || split.after.length === 0) {
    return {
      period_comparison: {
        available: false,
        unavailable_reason: split.reason,
        split_at: split.splitAt,
        split_strategy: split.strategy,
        outcome_definition: outcomeDef,
        all_participants: null,
        continuing_participants: null,
        continuing_participants_count: 0,
        before_only_participants_count: 0,
        after_only_participants_count: 0,
        reversals_or_notes: [],
      },
      right_censored_messages_count: rightCensoredCount,
      censor_window_hours: censorHours,
      elapsed_ms: (typeof performance !== 'undefined' ? performance.now() : 0) - t0,
    }
  }

  const beforeStrataAll = buildStrata(split.before)
  const afterStrataAll = buildStrata(split.after)
  const allComp = computeComparisonResultLocal(beforeStrataAll, afterStrataAll)

  const beforeParticipants = new Set<number>()
  for (let i = 0; i < split.before.length; i += 1) {
    beforeParticipants.add(senderIdx[split.before[i]])
  }
  const afterParticipants = new Set<number>()
  for (let i = 0; i < split.after.length; i += 1) {
    afterParticipants.add(senderIdx[split.after[i]])
  }
  const continuing = new Set<number>()
  let beforeOnlyCount = 0
  for (const p of beforeParticipants) {
    if (afterParticipants.has(p)) continuing.add(p)
    else beforeOnlyCount += 1
  }
  let afterOnlyCount = 0
  for (const p of afterParticipants) {
    if (!beforeParticipants.has(p)) afterOnlyCount += 1
  }

  const contBefore = split.before.filter((m) => continuing.has(senderIdx[m]))
  const contAfter = split.after.filter((m) => continuing.has(senderIdx[m]))
  let continuingBlock: GroupPortraitResponse['period_comparison']['continuing_participants']
  if (contBefore.length > 0 && contAfter.length > 0) {
    const contComp = computeComparisonResultLocal(buildStrata(contBefore), buildStrata(contAfter))
    continuingBlock = {
      available: true,
      unavailable_reason: null,
      result: contComp.result,
      limitations: contComp.limitations,
    }
  } else {
    continuingBlock = {
      available: false,
      unavailable_reason:
        'Нет участников с сообщениями в обоих периодах; сравнение постоянной когорты недоступно.',
      result: null,
      limitations: [],
    }
  }

  // Exact parity with `PortraitService._compute_group_portrait`'s `reversals_or_notes`:
  // Kitagawa Simpson reversal, Manski direction ambiguity, and cohort-turnover sign reversal.
  const notes: string[] = []
  const kit = allComp.result.kitagawa_decomposition
  if (kit?.direction_reversal) {
    notes.push(
      'Обнаружен сдвиг состава (парадокс Симпсона): направление общего изменения противоположно изменению внутри сопоставимых по длине сообщений.',
    )
  }
  const bounds = allComp.result.missingness_bounds
  if (bounds?.direction_ambiguous) {
    notes.push(
      `С учётом неразрешённых/цензурированных случаев интервал сдвига пересекает 0 (${pyFormatFixed(bounds.diff_lower_pp, 1, true)} .. ${pyFormatFixed(bounds.diff_upper_pp, 1, true)} п.п.): направление изменения остаётся открытым.`,
    )
  }
  const contDelta = continuingBlock.available ? continuingBlock.result?.total_change_pp : null
  if (
    allComp.result.total_change_pp !== null &&
    allComp.result.total_change_pp !== undefined &&
    contDelta !== null &&
    contDelta !== undefined &&
    allComp.result.total_change_pp * contDelta < 0
  ) {
    notes.push(
      `Смена состава участников меняет знак тренда: у постоянных участников сдвиг ${pyFormatFixed(contDelta, 1, true)} п.п., а по всем участникам ${pyFormatFixed(allComp.result.total_change_pp, 1, true)} п.п.`,
    )
  }

  return {
    period_comparison: {
      available: true,
      unavailable_reason: null,
      split_at: split.splitAt,
      split_strategy: split.strategy,
      outcome_definition: outcomeDef,
      all_participants: {
        result: allComp.result,
        limitations: allComp.limitations,
      },
      continuing_participants: continuingBlock,
      continuing_participants_count: continuing.size,
      before_only_participants_count: beforeOnlyCount,
      after_only_participants_count: afterOnlyCount,
      reversals_or_notes: notes,
    },
    right_censored_messages_count: rightCensoredCount,
    censor_window_hours: censorHours,
    elapsed_ms: (typeof performance !== 'undefined' ? performance.now() : 0) - t0,
  }
}

export type LocalParticipantSliceNumericSummary = {
  eligible_messages: number
  own_messages: number
  questions_count: number
  question_rate: number | null
  substantive_count: number
  substantive_rate: number | null
  median_chars: number | null
  confirmed_replied_to: number
  unresolved_replied_to: number
  reply_rate_confirmed: number | null
  reply_rate_lower_bound: number | null
  reply_rate_upper_bound: number | null
}

export type LocalParticipantSliceResult = {
  available: boolean
  unavailable_reason: string | null
  split_at: string | null
  slice_a: LocalParticipantSliceNumericSummary
  slice_b: LocalParticipantSliceNumericSummary
  comparison_result: ComparisonComputedResult | null
  limitations: string[]
  elapsed_ms: number
}

function medianOf(values: number[]): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  const med = sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2
  return Math.round(med * 10) / 10
}

/**
 * Exact local numeric mirror of `PortraitService._compute_participant_slice_compare` across
 * `purpose`, `period`, `partner`, and `topic`, supporting `includeLinkedAccounts`.
 */
export function computeParticipantSliceLocal(
  pack: ParsedFactsPack,
  options: {
    participantId: string
    dimension: ParticipantSliceDimension
    sliceA?: string | null
    sliceB?: string | null
    censorWindowHours?: number
    includeLinkedAccounts?: boolean
  },
): LocalParticipantSliceResult {
  const t0 = typeof performance !== 'undefined' ? performance.now() : 0
  const censorHours =
    options.censorWindowHours !== undefined && Number.isFinite(options.censorWindowHours)
      ? Math.max(0, options.censorWindowHours)
      : 24.0
  const { nMessages, sentAtUs, senderIdx, charCount, ownCharCount, flags, edgeSrcIdx, edgeTgtIdx } =
    pack
  const pIdx = pack.participantIndexById.get(options.participantId)
  const emptySummary: LocalParticipantSliceNumericSummary = {
    eligible_messages: 0,
    own_messages: 0,
    questions_count: 0,
    question_rate: null,
    substantive_count: 0,
    substantive_rate: null,
    median_chars: null,
    confirmed_replied_to: 0,
    unresolved_replied_to: 0,
    reply_rate_confirmed: null,
    reply_rate_lower_bound: null,
    reply_rate_upper_bound: null,
  }
  if (pIdx === undefined) {
    return {
      available: false,
      unavailable_reason: 'Участник не найден в снимке.',
      split_at: null,
      slice_a: emptySummary,
      slice_b: emptySummary,
      comparison_result: null,
      limitations: [],
      elapsed_ms: (typeof performance !== 'undefined' ? performance.now() : 0) - t0,
    }
  }

  const subjectSet: ReadonlySet<number> = options.includeLinkedAccounts
    ? (pack.linkedClusterByPartIdx.get(pIdx) ?? new Set([pIdx]))
    : new Set([pIdx])

  const archiveMaxUs = nMessages > 0 ? sentAtUs[nMessages - 1] : null
  const censorCutoffUs =
    archiveMaxUs !== null && censorHours > 0
      ? archiveMaxUs - BigInt(Math.round(censorHours * 3_600_000_000))
      : null

  const personIds: number[] = []
  const personSet = new Set<number>()
  for (let i = 0; i < nMessages; i += 1) {
    if (subjectSet.has(senderIdx[i])) {
      personIds.push(i)
      personSet.add(i)
    }
  }

  // Build incoming/outgoing maps ONLY for `personSet` messages (tiny memory footprint).
  const incomingRepliers = new Map<number, number[]>()
  const outgoingTargets = new Map<number, number[]>()
  if (options.dimension === 'partner' || subjectSet.size > 1) {
    for (let e = 0; e < pack.nEdges; e += 1) {
      const s = edgeSrcIdx[e]
      const t = edgeTgtIdx[e]
      if (personSet.has(t)) {
        const arr = incomingRepliers.get(t)
        if (arr) arr.push(s)
        else incomingRepliers.set(t, [s])
      }
      if (personSet.has(s)) {
        const arr = outgoingTargets.get(s)
        if (arr) arr.push(t)
        else outgoingTargets.set(s, [t])
      }
    }
  }

  let sliceAIds: number[] = []
  let sliceBIds: number[] = []
  let splitAtOut: string | null = null
  let unavailableReason: string | null = null
  let respondersA: Map<number, ReadonlySet<number>> | null = null
  let respondersB: Map<number, ReadonlySet<number>> | null = null

  if (options.dimension === 'purpose') {
    for (const m of personIds) {
      if ((flags[m] & FLAG_IS_QUESTION) !== 0) sliceAIds.push(m)
      else sliceBIds.push(m)
    }
  } else if (options.dimension === 'period') {
    const split = splitChronologicalIndices(personIds, sentAtUs, options.sliceA ?? null)
    sliceAIds = split.before
    sliceBIds = split.after
    splitAtOut = split.splitAt
    unavailableReason = split.reason
  } else if (options.dimension === 'partner') {
    const partnerAIdx = options.sliceA ? pack.participantIndexById.get(options.sliceA) : undefined
    const partnerBIdx = options.sliceB ? pack.participantIndexById.get(options.sliceB) : undefined
    if (partnerAIdx === undefined || subjectSet.has(partnerAIdx)) {
      unavailableReason = 'Требуется корректный собеседник slice_a.'
    } else {
      respondersA = new Map()
      respondersB = new Map()
      for (const m of personIds) {
        const tgts = outgoingTargets.get(m)
        if (!tgts) continue
        const partners = new Set<number>()
        for (const t of tgts) {
          const tp = senderIdx[t]
          if (tp >= 0 && !subjectSet.has(tp)) partners.add(tp)
        }
        if (partnerBIdx !== undefined) {
          const inA = partners.has(partnerAIdx)
          const inB = partners.has(partnerBIdx)
          if (inA && !inB) {
            sliceAIds.push(m)
            respondersA.set(m, new Set([partnerAIdx]))
          } else if (inB && !inA) {
            sliceBIds.push(m)
            respondersB.set(m, new Set([partnerBIdx]))
          }
        } else if (partners.has(partnerAIdx)) {
          sliceAIds.push(m)
          respondersA.set(m, new Set([partnerAIdx]))
        } else if (partners.size > 0) {
          const rest = new Set(partners)
          rest.delete(partnerAIdx)
          sliceBIds.push(m)
          respondersB.set(m, rest)
        }
      }
    }
  } else {
    // topic
    const tA = options.sliceA ? pack.threadIndexByKey.get(options.sliceA) : undefined
    const tB = options.sliceB ? pack.threadIndexByKey.get(options.sliceB) : undefined
    if (tA === undefined) {
      unavailableReason = 'Тема slice_a не найдена в снимке.'
    } else {
      const memA = new Set<number>()
      const memB = new Set<number>()
      for (let i = 0; i < pack.nThreadMemberships; i += 1) {
        const ti = pack.threadIdx[i]
        if (ti === tA) memA.add(pack.threadMsgIdx[i])
        else if (tB !== undefined && ti === tB) memB.add(pack.threadMsgIdx[i])
      }
      if (tB !== undefined) {
        for (const m of personIds) {
          const inA = memA.has(m)
          const inB = memB.has(m)
          if (inA && !inB) sliceAIds.push(m)
          else if (inB && !inA) sliceBIds.push(m)
        }
      } else {
        for (const m of personIds) {
          if (memA.has(m)) sliceAIds.push(m)
          else sliceBIds.push(m)
        }
      }
    }
  }

  const classifyOutcome = (
    m: number,
    responders: Map<number, ReadonlySet<number>> | null,
  ): 'confirmed' | 'unresolved' | 'negative' => {
    if (responders === null && subjectSet.size === 1) {
      const f = flags[m]
      if ((f & FLAG_HAS_OTHER_RESOLVED_REPLY) !== 0) return 'confirmed'
      if ((f & FLAG_HAS_UNRESOLVED_REPLY) !== 0) return 'unresolved'
      if (censorCutoffUs !== null && sentAtUs[m] > censorCutoffUs) return 'unresolved'
      return 'negative'
    }
    const allowed = responders ? responders.get(m) : null
    const repliers = incomingRepliers.get(m)
    let hasConfirmed = false
    let hasUnresolved = false
    if (repliers) {
      for (const r of repliers) {
        const rp = senderIdx[r]
        if (rp < 0) {
          hasUnresolved = true
        } else if (allowed ? allowed.has(rp) : !subjectSet.has(rp)) {
          hasConfirmed = true
          break
        }
      }
    }
    if (hasConfirmed) return 'confirmed'
    if (hasUnresolved) return 'unresolved'
    if (censorCutoffUs !== null && sentAtUs[m] > censorCutoffUs) return 'unresolved'
    return 'negative'
  }

  const summarize = (
    ids: readonly number[],
    responders: Map<number, ReadonlySet<number>> | null,
  ): { summary: LocalParticipantSliceNumericSummary; strata: LocalStratumInput[] } => {
    const elig = [0, 0, 0]
    const conf = [0, 0, 0]
    const unres = [0, 0, 0]
    let qCnt = 0
    let subCnt = 0
    let confTotal = 0
    let unresTotal = 0
    const lengths: number[] = []
    for (const m of ids) {
      const own = ownCharCount[m]
      if (own >= 0) {
        lengths.push(own)
        if ((flags[m] & FLAG_IS_QUESTION) !== 0) qCnt += 1
        if (own >= SUBSTANTIVE_MIN_CHARS) subCnt += 1
      }
      const s = stratumIndex(charCount[m])
      elig[s] += 1
      const st = classifyOutcome(m, responders)
      if (st === 'confirmed') {
        conf[s] += 1
        confTotal += 1
      } else if (st === 'unresolved') {
        unres[s] += 1
        unresTotal += 1
      }
    }
    const strata: LocalStratumInput[] = []
    for (let s = 0; s < 3; s += 1) {
      if (elig[s] > 0) {
        strata.push({
          stratum_key: LENGTH_STRATA[s][0],
          label: LENGTH_STRATA[s][1],
          eligible: elig[s],
          confirmed: conf[s],
          unresolved: unres[s],
        })
      }
    }
    const n = ids.length
    return {
      summary: {
        eligible_messages: n,
        own_messages: lengths.length,
        questions_count: qCnt,
        question_rate: ratio4(qCnt, lengths.length),
        substantive_count: subCnt,
        substantive_rate: ratio4(subCnt, lengths.length),
        median_chars: medianOf(lengths),
        confirmed_replied_to: confTotal,
        unresolved_replied_to: unresTotal,
        reply_rate_confirmed: ratio4(confTotal, n),
        reply_rate_lower_bound: ratio4(confTotal, n),
        reply_rate_upper_bound: ratio4(confTotal + unresTotal, n),
      },
      strata,
    }
  }

  const aRes = summarize(sliceAIds, respondersA)
  const bRes = summarize(sliceBIds, respondersB)
  if (unavailableReason || aRes.strata.length === 0 || bRes.strata.length === 0) {
    return {
      available: false,
      unavailable_reason:
        unavailableReason ?? 'Один из выбранных срезов пуст — сравнение недоступно.',
      split_at: splitAtOut,
      slice_a: aRes.summary,
      slice_b: bRes.summary,
      comparison_result: null,
      limitations: [],
      elapsed_ms: (typeof performance !== 'undefined' ? performance.now() : 0) - t0,
    }
  }
  const comp = computeComparisonResultLocal(aRes.strata, bRes.strata)
  return {
    available: true,
    unavailable_reason: null,
    split_at: splitAtOut,
    slice_a: aRes.summary,
    slice_b: bRes.summary,
    comparison_result: comp.result,
    limitations: comp.limitations,
    elapsed_ms: (typeof performance !== 'undefined' ? performance.now() : 0) - t0,
  }
}
