import type { EvidenceSetItem } from '../../api/types'
import { archiveTalks } from '../search/archiveTalks'
import { dayRu, dayShortRu, timeRu } from '../ui/formatRu'

/** Wider tables stop being readable at a glance, so long archives are grouped by time instead. */
const MAX_COLUMNS = 8
const YEAR_MS = 365 * 86_400_000

type Dated = { id: string; sent_at: string }

export type EvidenceColumn = {
  key: string
  /** Short name in the table head. */
  label: string
  /** Name inside a sentence. */
  name: string
  messageIds: Set<string>
}

export type EvidenceColumns = {
  columns: EvidenceColumn[]
  unit: 'talk' | 'period'
  /** False when the archive could not be read whole: silent columns are then unknown, not empty. */
  whole: boolean
}

const MONTHS =
  'январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь'.split(' ')

const PERIODS: Array<(iso: string) => string> = [
  (iso) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`,
  (iso) => `${Math.ceil(Number(iso.slice(5, 7)) / 3)} квартал ${iso.slice(0, 4)}`,
  (iso) => `${iso.slice(0, 4)} год`,
]

function groupBy(messages: Dated[], name: (iso: string) => string): EvidenceColumn[] {
  const groups = new Map<string, EvidenceColumn>()
  for (const { id, sent_at } of messages) {
    const label = name(sent_at)
    const group = groups.get(label)
    if (group) group.messageIds.add(id)
    else groups.set(label, { key: label, label, name: label, messageIds: new Set([id]) })
  }
  return [...groups.values()]
}

function talkColumns(messages: Dated[]): EvidenceColumn[] {
  const talks = archiveTalks(messages)
  const days = talks.map((talk) => dayRu(talk.from))
  const withYear =
    talks.length > 1 &&
    new Date(talks[talks.length - 1].from).getTime() - new Date(talks[0].from).getTime() > YEAR_MS
  return talks.map((talk, index) => {
    const repeated = days.indexOf(days[index]) !== days.lastIndexOf(days[index])
    const suffix =
      (withYear ? ` ${talk.from.slice(0, 4)}` : '') + (repeated ? `, ${timeRu(talk.from)}` : '')
    return {
      key: talk.from,
      label: dayShortRu(talk.from) + suffix,
      name: days[index] + suffix,
      messageIds: new Set(talk.messages.map((message) => message.id)),
    }
  })
}

/** Columns are conversations of the archive, or months, quarters, years when there are too many. */
export function evidenceColumns(
  items: EvidenceSetItem[],
  snapshotMessages: Dated[] | undefined,
): EvidenceColumns {
  const known = new Set(snapshotMessages?.map((message) => message.id))
  const dated = items.flatMap((item) =>
    item.message_id && item.sent_at ? [{ id: item.message_id, sent_at: item.sent_at }] : [],
  )
  const whole = dated.length > 0 && dated.every((item) => known.has(item.id))
  const base = [
    ...new Map(
      (whole && snapshotMessages ? snapshotMessages : dated).map((message) => [message.id, message]),
    ).values(),
  ].sort((a, b) => new Date(a.sent_at).getTime() - new Date(b.sent_at).getTime())

  const talks = talkColumns(base)
  if (talks.length <= MAX_COLUMNS) return { columns: talks, unit: 'talk', whole }
  const grouped = PERIODS.map((name) => groupBy(base, name))
  return {
    columns: grouped.find((columns) => columns.length <= MAX_COLUMNS) ?? grouped[2],
    unit: 'period',
    whole,
  }
}

/** Says where the conclusions have no support; nothing is claimed about an archive not read whole. */
export function evidenceMapTitle(
  { columns, unit, whole }: EvidenceColumns,
  used: (column: EvidenceColumn) => boolean,
): string {
  if (!whole) return 'Когда сказаны реплики-доказательства'
  const silent = columns.filter((column) => !used(column))
  if (silent.length === 0) {
    return unit === 'talk'
      ? 'Доказательства есть в каждом разговоре архива'
      : 'Доказательства есть в каждом периоде архива'
  }
  const largest = Math.max(...columns.map((column) => column.messageIds.size))
  const longest = silent.find((column) => column.messageIds.size === largest)
  if (longest && columns.length > 1) {
    return unit === 'talk'
      ? `Из самого длинного разговора, ${longest.name}, не взято ни одного доказательства`
      : `За самый насыщенный период, ${longest.name}, нет ни одного доказательства`
  }
  if (silent.length === 1) {
    return unit === 'talk'
      ? `Из разговора ${silent[0].name} не взято ни одного доказательства`
      : `За ${silent[0].name} нет ни одного доказательства`
  }
  return unit === 'talk'
    ? `Без доказательств остались ${silent.length} из ${columns.length} разговоров`
    : `Без доказательств остались ${silent.length} из ${columns.length} периодов`
}
