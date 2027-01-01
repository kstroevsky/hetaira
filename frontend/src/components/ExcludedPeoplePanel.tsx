import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  addExcludedPerson,
  deleteCorpus,
  deleteExcludedPerson,
  fetchExcludedPeople,
  fetchExcludedPersonPlaces,
  markExcludedPersonChecked,
} from '../api/client'
import { invalidateAfterExclusionMutation } from '../api/queryOptions'
import type { Corpus, ExcludedPerson, ExcludedPersonPlaces } from '../api/types'

const CHECKLIST = [
  'Импортируйте JSON-экспорт в новый корпус.',
  'Проверьте, что у человека там 0 сообщений.',
  'Откройте «Участники» → «Мой план» в новом корпусе и перенесите план из старого корпуса.',
  'Удалите каждый старый корпус и каждый срез, где человек ещё есть. Вместе с корпусом уйдут связи аккаунтов, сохранённые исследования и заметки этого корпуса.',
  'Если сервер MCP запущен с постоянным --corpus-id, укажите новый номер корпуса.',
  'Ничего не удаляет корпус само. Удаление закончено, когда список мест пуст.',
  'Затем снова запустите проверку на прошлых данных и отметьте просьбу выполненной командой /removed.',
]

const LIMITS = [
  'Удаление не достаёт тексты других людей, где человека упоминают, имя в «переслано от» и записи в служебных событиях других людей.',
  'Исходные файлы экспорта на диске владельца, другие базы на этом компьютере и резервные копии тоже остаются.',
  'Если участник удалил одно сообщение в Telegram, архив владельца хранит его, если оно было в более раннем экспорте. Такое сообщение помечено как recovered_deleted.',
]

export function ExcludedPeoplePanel({
  corpora,
  onDeletedCorpus,
}: {
  corpora: Corpus[]
  onDeletedCorpus?: (corpusId: string) => void
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [externalId, setExternalId] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [pendingDelete, setPendingDelete] = useState<string | null>(null)

  const peopleQuery = useQuery({
    queryKey: ['excluded-people'],
    queryFn: ({ signal }) => fetchExcludedPeople(signal),
    enabled: open,
  })
  const selected = peopleQuery.data?.find((item) => item.id === selectedId) ?? peopleQuery.data?.[0]
  const placesQuery = useQuery({
    queryKey: ['excluded-people-places', selected?.id ?? ''],
    queryFn: ({ signal }) => fetchExcludedPersonPlaces(selected!.id, signal),
    enabled: open && Boolean(selected?.id),
  })

  const addMutation = useMutation({
    mutationFn: () => addExcludedPerson({ external_id: externalId.trim() }),
    onSuccess: (result) => {
      setExternalId('')
      setSelectedId(result.stored[0]?.id ?? '')
      void invalidateAfterExclusionMutation(
        queryClient,
        corpora.map((corpus) => corpus.id),
      )
    },
  })
  const removeMutation = useMutation({
    mutationFn: (id: string) => deleteExcludedPerson(id),
    onSuccess: () => {
      setSelectedId('')
      void invalidateAfterExclusionMutation(
        queryClient,
        corpora.map((corpus) => corpus.id),
      )
    },
  })
  const checkMutation = useMutation({
    mutationFn: ({ personId, corpusId }: { personId: string; corpusId: string }) =>
      markExcludedPersonChecked(personId, corpusId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['excluded-people-places'] })
    },
  })
  const deleteCorpusMutation = useMutation({
    mutationFn: ({ corpusId, confirm }: { corpusId: string; confirm: boolean }) =>
      deleteCorpus(corpusId, confirm),
    onSuccess: (_result, variables) => {
      setPendingDelete(null)
      onDeletedCorpus?.(variables.corpusId)
      void queryClient.invalidateQueries({ queryKey: ['excluded-people-places'] })
      void queryClient.invalidateQueries({ queryKey: ['corpora'] })
    },
  })

  return (
    <section className="ex-panel" aria-label="Удаление участника из архива">
      <button type="button" className="vw-btn" onClick={() => setOpen((value) => !value)}>
        {open ? 'Скрыть удаление участника' : 'Удаление участника из архива'}
      </button>
      {open ? (
        <div className="ex-body">
          <p>
            Сообщения в архиве нельзя стереть по одному. Человека убирают повторным импортом JSON
            без него, затем удаляют старые корпуса.
          </p>
          <form
            onSubmit={(event) => {
              event.preventDefault()
              if (externalId.trim()) addMutation.mutate()
            }}
          >
            <label>
              Номер участника
              <input
                value={externalId}
                onChange={(event) => setExternalId(event.target.value)}
                placeholder="user123 или 123"
              />
            </label>
            <button type="submit" className="vw-btn" disabled={addMutation.isPending}>
              Исключить из следующих импортов
            </button>
          </form>
          {addMutation.isError ? (
            <p role="alert">
              {addMutation.error instanceof Error ? addMutation.error.message : 'Не удалось сохранить'}
            </p>
          ) : null}
          {peopleQuery.isLoading ? <p>Загружаем список исключённых…</p> : null}
          {peopleQuery.isError ? (
            <p role="alert">
              Не удалось загрузить список.{' '}
              <button type="button" onClick={() => void peopleQuery.refetch()}>
                Повторить
              </button>
            </p>
          ) : null}
          {peopleQuery.data?.length === 0 ? <p>Пока никого не исключали.</p> : null}
          {peopleQuery.data && peopleQuery.data.length > 0 ? (
            <ul>
              {peopleQuery.data.map((person: ExcludedPerson) => (
                <li key={person.id}>
                  <button type="button" onClick={() => setSelectedId(person.id)}>
                    {person.external_id}
                  </button>
                  <button
                    type="button"
                    onClick={() => removeMutation.mutate(person.id)}
                    disabled={removeMutation.isPending}
                  >
                    Убрать из списка
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          {selected && placesQuery.isLoading ? (
            <p role="status">Загружаем, где человек ещё есть…</p>
          ) : null}
          {selected && placesQuery.isError ? (
            <p role="alert">
              Не удалось загрузить список мест, где человек ещё есть. Человек может оставаться в
              архиве.{' '}
              <button type="button" onClick={() => void placesQuery.refetch()}>
                Повторить
              </button>
            </p>
          ) : null}
          {selected && placesQuery.data ? (
            <PlacesBlock
              person={selected}
              places={placesQuery.data}
              corpora={corpora}
              pendingDelete={pendingDelete}
              busy={deleteCorpusMutation.isPending || checkMutation.isPending}
              onAskDelete={setPendingDelete}
              onCancelDelete={() => setPendingDelete(null)}
              onConfirmDelete={(corpus) =>
                deleteCorpusMutation.mutate({
                  corpusId: corpus.id,
                  confirm: !corpus.is_date_slice,
                })
              }
              onMarkChecked={(corpusId) =>
                checkMutation.mutate({ personId: selected.id, corpusId })
              }
            />
          ) : null}
          {deleteCorpusMutation.isError ? (
            <p role="alert">Не удалось удалить корпус. Человек может оставаться в архиве.</p>
          ) : null}
          {checkMutation.isError ? (
            <p role="alert">
              Не удалось отметить архив проверенным. Человек может оставаться в архиве.
            </p>
          ) : null}
          {removeMutation.isError ? (
            <p role="alert">Не удалось убрать человека из списка. Человек может оставаться в архиве.</p>
          ) : null}
          <h3>Что сделать</h3>
          <ol>
            {CHECKLIST.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ol>
          <h3>Чего удаление не достаёт</h3>
          <ul>
            {LIMITS.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}

function PlacesBlock({
  person,
  places,
  corpora,
  pendingDelete,
  busy,
  onAskDelete,
  onCancelDelete,
  onConfirmDelete,
  onMarkChecked,
}: {
  person: ExcludedPerson
  places: ExcludedPersonPlaces
  corpora: Corpus[]
  pendingDelete: string | null
  busy: boolean
  onAskDelete: (corpusId: string) => void
  onCancelDelete: () => void
  onConfirmDelete: (corpus: Corpus) => void
  onMarkChecked: (corpusId: string) => void
}) {
  return (
    <div>
      <h3>Где человек ещё есть: {person.external_id}</h3>
      {places.incomplete_reason ? <p role="status">{places.incomplete_reason}</p> : null}
      {places.finished ? <p>Список мест пуст. Удаление из архивов закончено.</p> : null}
      <ul>
        {places.places.map((place) => {
          const corpus = corpora.find((item) => item.id === place.corpus_id)
          return (
            <li key={place.corpus_id}>
              <strong>{place.corpus_name}</strong>
              {place.is_date_slice ? ' · срез' : ''}
              {` · сообщений: ${place.message_count}`}
              {place.reaction_count ? ` · реакций: ${place.reaction_count}` : ''}
              {place.cannot_verify ? ' · нельзя проверить' : ''}
              {place.cannot_verify ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onMarkChecked(place.corpus_id)}
                >
                  Отметить проверенным
                </button>
              ) : null}
              {corpus && pendingDelete !== place.corpus_id ? (
                <button type="button" disabled={busy} onClick={() => onAskDelete(place.corpus_id)}>
                  Удалить этот корпус
                </button>
              ) : null}
              {corpus && pendingDelete === place.corpus_id ? (
                <p>
                  Вместе с корпусом уйдут связи аккаунтов, сохранённые исследования и заметки.
                  <button type="button" disabled={busy} onClick={() => onConfirmDelete(corpus)}>
                    Подтвердить удаление
                  </button>
                  <button type="button" disabled={busy} onClick={onCancelDelete}>
                    Отмена
                  </button>
                </p>
              ) : null}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
