import { useQuery } from '@tanstack/react-query'

import { fetchCorpusParticipants } from '../api/client'
import type { CorpusParticipantRosterItem } from '../api/types'

export type ParticipantRosterOption = {
  id: string
  label: string
}

type ParticipantRosterSelectProps = {
  corpusId: string
  snapshotId: string
  value: string
  onChange: (participantId: string) => void
  label: string
  ariaLabel?: string
  excludeIds?: string[]
  extraOptions?: ParticipantRosterOption[]
  emptyOptionLabel?: string
  fallbackHint?: string
}

function rosterPersonLabel(
  person: Pick<CorpusParticipantRosterItem, 'id' | 'display_name'>,
): string {
  const name = person.display_name.trim()
  return name || `Участник без имени (${person.id.slice(0, 6)})`
}

export function ParticipantRosterSelect({
  corpusId,
  snapshotId,
  value,
  onChange,
  label,
  ariaLabel,
  excludeIds = [],
  extraOptions = [],
  emptyOptionLabel = 'не выбран',
  fallbackHint = 'Список участников пуст или ещё загружается: можно указать идентификатор вручную.',
}: ParticipantRosterSelectProps) {
  const snapshotReady = snapshotId.trim().length > 0
  const rosterQuery = useQuery({
    queryKey: ['corpus-participants', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchCorpusParticipants(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId && snapshotReady),
    retry: false,
  })
  const excluded = new Set(excludeIds.filter(Boolean))
  const rosterPeople = (rosterQuery.data?.participants ?? []).filter(
    (person) => !excluded.has(person.id),
  )
  const options: ParticipantRosterOption[] = []
  const seen = new Set<string>()
  for (const person of rosterPeople) {
    if (seen.has(person.id)) continue
    seen.add(person.id)
    options.push({ id: person.id, label: rosterPersonLabel(person) })
  }
  for (const extra of extraOptions) {
    if (!extra.id || excluded.has(extra.id) || seen.has(extra.id)) continue
    seen.add(extra.id)
    options.push(extra)
  }
  if (value && !excluded.has(value) && !seen.has(value)) {
    options.push({ id: value, label: value })
  }
  const controlLabel = ariaLabel ?? label
  const rosterEmpty = (rosterQuery.data?.participants ?? []).length === 0
  const rosterFailed =
    rosterQuery.isError || (rosterQuery.isSuccess && rosterQuery.data == null)
  const useFallback =
    rosterFailed ||
    ((rosterQuery.isLoading || rosterEmpty) && extraOptions.length === 0)

  return (
    <div>
      <label>
        {label}{' '}
        {useFallback ? (
          <input
            aria-label={controlLabel}
            value={value}
            onChange={(event) => onChange(event.currentTarget.value)}
          />
        ) : (
          <select
            aria-label={controlLabel}
            value={value}
            onChange={(event) => onChange(event.currentTarget.value)}
          >
            <option value="">{emptyOptionLabel}</option>
            {options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
        )}
      </label>
      {useFallback ? <p className="ov-note">{fallbackHint}</p> : null}
    </div>
  )
}
