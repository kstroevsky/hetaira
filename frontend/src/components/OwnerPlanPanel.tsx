import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  AssistantRequestError,
  closeOwnerGoal,
  copyOwnerAssistant,
  createOwnerGoal,
  deleteOwnerProfile,
  fetchCorpusParticipants,
  fetchOwnerGoals,
  fetchOwnerProfile,
  fetchOwnerReport,
  fetchOwnerSteps,
  planOwnerSteps,
  saveOwnerProfile,
  updateOwnerStep,
} from '../api/client'
import { LIVE_COORDINATION_QUERY } from '../api/queryOptions'
import type {
  Corpus,
  OwnerGoalKind,
  OwnerGoalRead,
  OwnerPersonRead,
  OwnerReportRead,
  OwnerStepRead,
  OwnerStepState,
} from '../api/types'
import { intRu, ppRu, shareRu } from './ui/formatRu'
import { ListSearch } from './ui/ReadingKit'
import { SkeletonDetail } from './ui/Skeleton'

const GOAL_LABELS: Record<OwnerGoalKind, string> = {
  known_by_more: 'Чтобы меня знало больше людей',
  helpful: 'Быть полезным в чате',
  admin_path: 'Помогать с устройством чата',
  welcome_people: 'Встречать новых людей',
  custom: 'Своя цель',
}

const STEP_STATE_LABELS: Record<OwnerStepState, string> = {
  proposed: 'Предложен',
  accepted: 'Принят',
  done: 'Сделан',
  skipped: 'Пропущен',
}

const ADMIN_LIST = [
  'Спросить владельца чата напрямую, какая помощь нужна.',
  'Взять организационную работу или работу над правилами.',
  'Участвовать в разных видах разговоров.',
  'Объяснять, что вы меняете и почему.',
  'Благодарить людей.',
  'Не обострять конфликты.',
  'Не вести кампанию.',
]

const SHARE_KEYS = new Set(['reply_share', 'reactions_per_message', 'top_ten_share'])

type OwnerPlanPanelProps = {
  corpusId: string
  snapshotId?: string
  corpora: Corpus[]
  suggestedParticipantId?: string
  onClose: () => void
}

function emptySharedWorkQuestion(step: OwnerStepRead): boolean {
  return step.kind === 'shared_work' && !step.shared_work_text
}

function formatWhen(iso: string | null | undefined): string {
  if (!iso) return 'даты последнего сообщения нет'
  const date = new Date(/T[\d:.]+$/.test(iso) ? `${iso}Z` : iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(date)
}

function errorText(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return 'Не удалось выполнить запрос.'
}

function formatMeasure(key: string, value: number | null, count: number, cases: number | null): string {
  if (SHARE_KEYS.has(key) && (cases === null || cases < 10 || value === null)) {
    return cases === null ? `${intRu(count)}` : `${intRu(count)} из ${intRu(cases)}`
  }
  if (value === null) return '—'
  if (SHARE_KEYS.has(key)) return shareRu(value)
  return Number.isInteger(value) ? intRu(value) : String(value)
}

function mondayOf(isoDate: string): string {
  return isoDate.slice(0, 10)
}

function mondayInTimeZone(timeZone: string, now = new Date()): string {
  let zone = timeZone
  try {
    Intl.DateTimeFormat('en-US', { timeZone: zone }).format(now)
  } catch {
    zone = 'UTC'
  }
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: zone,
    weekday: 'short',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now)
  const lookup = Object.fromEntries(parts.map((part) => [part.type, part.value]))
  const weekday = lookup.weekday ?? 'Mon'
  const year = Number(lookup.year)
  const month = Number(lookup.month)
  const day = Number(lookup.day)
  const dow = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 }[weekday] ?? 1
  const utcMidnight = Date.UTC(year, month - 1, day)
  const mondayOffset = dow === 0 ? 6 : dow - 1
  return new Date(utcMidnight - mondayOffset * 86_400_000).toISOString().slice(0, 10)
}

export function OwnerPlanPanel({
  corpusId,
  snapshotId,
  corpora,
  suggestedParticipantId,
  onClose,
}: OwnerPlanPanelProps) {
  const queryClient = useQueryClient()
  const mountedRef = useRef(true)
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const stillHere = (scope: string) => mountedRef.current && activeCorpusRef.current === scope

  const profileQuery = useQuery({
    queryKey: ['owner-profile', corpusId],
    queryFn: ({ signal }) => fetchOwnerProfile(corpusId, signal),
    ...LIVE_COORDINATION_QUERY,
  })
  const profileReady = profileQuery.data?.kind === 'ready'
  const profile = profileQuery.data?.kind === 'ready' ? profileQuery.data.profile : null

  const participantsQuery = useQuery({
    queryKey: ['corpus-participants', corpusId, snapshotId ?? ''],
    queryFn: ({ signal }) => fetchCorpusParticipants(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId),
  })
  const people = participantsQuery.data?.participants ?? []

  const reportQuery = useQuery({
    queryKey: ['owner-report', corpusId, snapshotId ?? 'latest', profile?.updated_at ?? ''],
    queryFn: ({ signal }) => fetchOwnerReport(corpusId, snapshotId, signal),
    enabled: profileReady,
    ...LIVE_COORDINATION_QUERY,
  })
  const goalsQuery = useQuery({
    queryKey: ['owner-goals', corpusId],
    queryFn: ({ signal }) => fetchOwnerGoals(corpusId, signal),
    enabled: profileReady,
    ...LIVE_COORDINATION_QUERY,
  })
  const stepsQuery = useQuery({
    queryKey: ['owner-steps', corpusId],
    queryFn: ({ signal }) => fetchOwnerSteps(corpusId, 100, signal),
    enabled: profileReady,
    ...LIVE_COORDINATION_QUERY,
  })

  const invalidatePlan = (scope: string) => {
    if (!stillHere(scope)) return
    void queryClient.invalidateQueries({ queryKey: ['owner-profile', scope] })
    void queryClient.invalidateQueries({ queryKey: ['owner-report', scope] })
    void queryClient.invalidateQueries({ queryKey: ['owner-goals', scope] })
    void queryClient.invalidateQueries({ queryKey: ['owner-steps', scope] })
  }

  const loading =
    profileQuery.isLoading ||
    (profileReady && (reportQuery.isLoading || goalsQuery.isLoading || stepsQuery.isLoading))
  const loadError =
    profileQuery.error ||
    (profileReady ? reportQuery.error || goalsQuery.error || stepsQuery.error : null)

  if (profileQuery.isLoading) {
    return (
      <section className="op-panel" aria-label="Мой план">
        <PanelHead onClose={onClose} />
        <p role="status">Загружаем план…</p>
        <SkeletonDetail label="Загружаем план…" />
      </section>
    )
  }

  if (profileQuery.isError) {
    return (
      <section className="op-panel" aria-label="Мой план">
        <PanelHead onClose={onClose} />
        <div className="search-banner error" role="alert">
          Не удалось загрузить план: {errorText(profileQuery.error)}{' '}
          <button type="button" className="vw-btn sm" onClick={() => void profileQuery.refetch()}>
            Повторить
          </button>
        </div>
      </section>
    )
  }

  if (profileQuery.data?.kind === 'missing') {
    return (
      <section className="op-panel" aria-label="Мой план">
        <PanelHead onClose={onClose} />
        <ProfileForm
          corpusId={corpusId}
          people={people.map((item) => ({
            participant_id: item.id,
            display_name: item.display_name,
          }))}
          suggestedIgnored={profileQuery.data.suggested_ignored}
          suggestedParticipantId={suggestedParticipantId}
          otherCorpora={corpora.filter((item) => item.id !== corpusId)}
          peopleLoading={participantsQuery.isLoading}
          peopleError={participantsQuery.isError ? errorText(participantsQuery.error) : null}
          onRetryPeople={() => void participantsQuery.refetch()}
          stillHere={stillHere}
          onSaved={() => invalidatePlan(corpusId)}
        />
      </section>
    )
  }

  if (loading) {
    return (
      <section className="op-panel" aria-label="Мой план">
        <PanelHead onClose={onClose} />
        <p role="status">Загружаем план…</p>
        <SkeletonDetail label="Загружаем план…" />
      </section>
    )
  }

  if (loadError || !profile) {
    return (
      <section className="op-panel" aria-label="Мой план">
        <PanelHead onClose={onClose} />
        <div className="search-banner error" role="alert">
          Не удалось загрузить план: {errorText(loadError)}{' '}
          <button
            type="button"
            className="vw-btn sm"
            onClick={() => {
              void reportQuery.refetch()
              void goalsQuery.refetch()
              void stepsQuery.refetch()
            }}
          >
            Повторить
          </button>
        </div>
      </section>
    )
  }

  const goals = goalsQuery.data ?? []
  const activeGoal = goals.find((item) => item.status === 'active') ?? null
  const steps = stepsQuery.data ?? []
  const report = reportQuery.data
  const currentWeek = mondayInTimeZone(profile.timezone)
  const weekSteps = steps.filter(
    (step) =>
      mondayOf(step.week_start) === currentWeek &&
      activeGoal !== null &&
      step.goal_id === activeGoal.id,
  )
  const earlierSteps = steps.filter((step) => mondayOf(step.week_start) !== currentWeek)

  return (
    <section className="op-panel" aria-label="Мой план">
      <PanelHead onClose={onClose} />
      <p className="ov-note">
        Вы отмечены как {profile.display_name ?? 'участник'}. Часовой пояс: {profile.timezone}.
      </p>
      <ArchiveBlock report={report} />
      <WeekSteps
        corpusId={corpusId}
        snapshotId={snapshotId}
        goal={activeGoal}
        steps={weekSteps}
        report={report}
        stillHere={stillHere}
        onChanged={() => invalidatePlan(corpusId)}
      />
      <GoalBlock
        corpusId={corpusId}
        goals={goals}
        activeGoal={activeGoal}
        stillHere={stillHere}
        onChanged={() => invalidatePlan(corpusId)}
      />
      {report ? <PositionBlock report={report} /> : null}
      {report ? <PatternBlock report={report} /> : null}
      {report ? <CommunityBlock report={report} /> : null}
      <EarlierSteps steps={earlierSteps} />
      <ProfileReset
        corpusId={corpusId}
        stillHere={stillHere}
        onDeleted={() => invalidatePlan(corpusId)}
      />
    </section>
  )
}

function PanelHead({ onClose }: { onClose: () => void }) {
  return (
    <header className="vw-head">
      <div>
        <h1>Мой план</h1>
        <p className="vw-lead">Где вы стоите в этом чате и не больше трёх шагов на неделю.</p>
      </div>
      <div className="vw-head-side">
        <button type="button" className="vw-btn" onClick={onClose}>
          К участникам
        </button>
      </div>
    </header>
  )
}

function ProfileForm({
  corpusId,
  people,
  suggestedIgnored,
  suggestedParticipantId,
  otherCorpora,
  peopleLoading,
  peopleError,
  onRetryPeople,
  stillHere,
  onSaved,
}: {
  corpusId: string
  people: OwnerPersonRead[]
  suggestedIgnored: OwnerPersonRead[]
  suggestedParticipantId?: string
  otherCorpora: Corpus[]
  peopleLoading: boolean
  peopleError: string | null
  onRetryPeople: () => void
  stillHere: (scope: string) => boolean
  onSaved: () => void
}) {
  const [query, setQuery] = useState('')
  const [participantId, setParticipantId] = useState(suggestedParticipantId ?? '')
  const [includeLinked, setIncludeLinked] = useState(true)
  const [ignored, setIgnored] = useState<string[]>(() =>
    suggestedIgnored.map((item) => item.participant_id),
  )
  const [timezone, setTimezone] = useState(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  )
  const [copyFrom, setCopyFrom] = useState(otherCorpora[0]?.id ?? '')
  const [copyNotice, setCopyNotice] = useState<string | null>(null)

  const suggestedKey = suggestedIgnored.map((item) => item.participant_id).join(',')
  useEffect(() => {
    setParticipantId(suggestedParticipantId ?? '')
    setIgnored(suggestedKey ? suggestedKey.split(',') : [])
    setCopyNotice(null)
  }, [corpusId, suggestedParticipantId, suggestedKey])

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!needle) return people
    return people.filter((item) => item.display_name.toLowerCase().includes(needle))
  }, [people, query])

  const saveMutation = useMutation({
    mutationFn: () =>
      saveOwnerProfile(corpusId, {
        participant_id: participantId,
        include_linked_accounts: includeLinked,
        ignored_participant_ids: ignored.filter((id) => id !== participantId),
        timezone: timezone.trim() || 'UTC',
      }),
    onSuccess: () => {
      if (stillHere(corpusId)) onSaved()
    },
  })
  const copyMutation = useMutation({
    mutationFn: () => copyOwnerAssistant(corpusId, copyFrom),
    onSuccess: (result) => {
      if (!stillHere(corpusId)) return
      setCopyNotice(
        `Перенесено: профилей ${result.profiles}, целей ${result.goals}, шагов ${result.steps}, связей ${result.account_links}.`,
      )
      onSaved()
    },
  })

  return (
    <div className="op-form">
      <h2>Сначала отметьте, кто вы в этом чате</h2>
      {otherCorpora.length > 0 ? (
        <div className="op-copy">
          <label>
            Перенести план из другого корпуса
            <select value={copyFrom} onChange={(event) => setCopyFrom(event.target.value)}>
              {otherCorpora.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="vw-btn"
            disabled={!copyFrom || copyMutation.isPending}
            onClick={() => copyMutation.mutate()}
          >
            Перенести
          </button>
          {copyMutation.isError ? (
            <p role="alert">{errorText(copyMutation.error)}</p>
          ) : null}
          {copyNotice ? <p role="status">{copyNotice}</p> : null}
        </div>
      ) : null}
      {peopleError ? (
        <div className="search-banner error" role="alert">
          Не удалось загрузить участников: {peopleError}{' '}
          <button type="button" className="vw-btn sm" onClick={onRetryPeople}>
            Повторить
          </button>
        </div>
      ) : peopleLoading ? (
        <p role="status">Загружаем участников…</p>
      ) : (
        <>
          <ListSearch
            label="Поиск участника"
            clearLabel="Очистить поиск участника"
            placeholder="Имя участника"
            value={query}
            onChange={setQuery}
          />
          <fieldset>
            <legend>Это я</legend>
            <div className="op-picks" role="listbox" aria-label="Выбор себя">
              {filtered.map((item) => (
                <button
                  key={item.participant_id}
                  type="button"
                  role="option"
                  aria-selected={item.participant_id === participantId}
                  onClick={() => setParticipantId(item.participant_id)}
                >
                  {item.display_name}
                </button>
              ))}
            </div>
            {filtered.length === 0 ? <p>Никого не нашли.</p> : null}
          </fieldset>
        </>
      )}
      <label className="op-check">
        <input
          type="checkbox"
          checked={includeLinked}
          onChange={(event) => setIncludeLinked(event.target.checked)}
        />
        Считать вместе подтверждённые связанные аккаунты
      </label>
      <fieldset>
        <legend>Кого не считать</legend>
        <p className="ov-note">Имена, похожие на ботов, предложены заранее. Подтвердите список сами.</p>
        {people.map((item) => (
          <label key={item.participant_id} className="op-check">
            <input
              type="checkbox"
              checked={ignored.includes(item.participant_id)}
              disabled={item.participant_id === participantId}
              onChange={(event) => {
                setIgnored((current) =>
                  event.target.checked
                    ? [...current, item.participant_id]
                    : current.filter((id) => id !== item.participant_id),
                )
              }}
            />
            {item.display_name}
            {suggestedIgnored.some((row) => row.participant_id === item.participant_id)
              ? ' · предложен'
              : ''}
          </label>
        ))}
      </fieldset>
      <label>
        Часовой пояс
        <input
          value={timezone}
          onChange={(event) => setTimezone(event.target.value)}
          autoComplete="off"
        />
      </label>
      {saveMutation.isError ? <p role="alert">{errorText(saveMutation.error)}</p> : null}
      <button
        type="button"
        className="vw-btn primary"
        disabled={!participantId || saveMutation.isPending}
        onClick={() => saveMutation.mutate()}
      >
        Сохранить, кто я
      </button>
    </div>
  )
}

function ArchiveBlock({ report }: { report: OwnerReportRead | undefined }) {
  if (!report) return null
  return (
    <section className="op-block" aria-labelledby="op-archive">
      <h2 id="op-archive">Архив</h2>
      <p>Последнее сообщение: {formatWhen(report.archive_last_message_at)}</p>
      {report.warnings.map((warning, index) => (
        <p key={`${warning.code}-${index}`} className="op-warn" role="status">
          {warning.text}
        </p>
      ))}
      {report.notes.map((note, index) => (
        <p key={`note-${index}`} className="ov-note">
          {note}
        </p>
      ))}
    </section>
  )
}

function WeekSteps({
  corpusId,
  snapshotId,
  goal,
  steps,
  report,
  stillHere,
  onChanged,
}: {
  corpusId: string
  snapshotId?: string
  goal: OwnerGoalRead | null
  steps: OwnerStepRead[]
  report: OwnerReportRead | undefined
  stillHere: (scope: string) => boolean
  onChanged: () => void
}) {
  const planMutation = useMutation({
    mutationFn: () =>
      planOwnerSteps(corpusId, {
        goal_id: goal!.id,
        ...(snapshotId ? { snapshot_id: snapshotId } : {}),
      }),
    onSuccess: () => {
      if (stillHere(corpusId)) onChanged()
    },
  })

  return (
    <section className="op-block" aria-labelledby="op-week">
      <h2 id="op-week">Шаги этой недели</h2>
      {!goal ? (
        <p>Сначала выберите одну цель. Без неё шаги не составляются.</p>
      ) : steps.length === 0 ? (
        <div>
          <p>Шагов на этой неделе ещё нет.</p>
          <button
            type="button"
            className="vw-btn primary"
            disabled={planMutation.isPending}
            onClick={() => planMutation.mutate()}
          >
            Составить шаги
          </button>
          {planMutation.isError ? <p role="alert">{errorText(planMutation.error)}</p> : null}
        </div>
      ) : (
        <ol className="op-steps">
          {steps.map((step) => (
            <li key={step.id}>
              <StepCard
                corpusId={corpusId}
                step={step}
                stillHere={stillHere}
                onChanged={onChanged}
              />
            </li>
          ))}
        </ol>
      )}
      {report ? <TrendBlock report={report} /> : null}
    </section>
  )
}

function TrendBlock({ report }: { report: OwnerReportRead }) {
  if (report.trend.weeks.length === 0) return null
  return (
    <div className="op-trend">
      <h3>Три числа рядом с шагами</h3>
      <table>
        <thead>
          <tr>
            <th>Неделя</th>
            <th>Вам ответили</th>
            <th>Вы ответили</th>
            <th>Ответили первым</th>
          </tr>
        </thead>
        <tbody>
          {report.trend.weeks.map((week) => (
            <tr key={week.start}>
              <td>{formatWhen(week.start)}</td>
              <td>{intRu(week.people_who_replied_to_me)}</td>
              <td>{intRu(week.people_i_replied_to)}</td>
              <td>{intRu(week.questions_answered_first)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="ov-note">{report.trend.note}</p>
    </div>
  )
}

function StepCard({
  corpusId,
  step,
  stillHere,
  onChanged,
}: {
  corpusId: string
  step: OwnerStepRead
  stillHere: (scope: string) => boolean
  onChanged: () => void
}) {
  const [work, setWork] = useState(step.shared_work_text ?? '')
  const [note, setNote] = useState(step.note ?? '')
  const [openReason, setOpenReason] = useState<string | null>(null)

  useEffect(() => {
    setWork(step.shared_work_text ?? '')
    setNote(step.note ?? '')
  }, [step.id, step.shared_work_text, step.note])

  const mutation = useMutation({
    mutationFn: (payload: Parameters<typeof updateOwnerStep>[2]) =>
      updateOwnerStep(corpusId, step.id, payload),
    onSuccess: () => {
      if (stillHere(corpusId)) onChanged()
    },
  })

  const cautions = step.reasons.filter((reason) => reason.kind === 'caution')
  const others = step.reasons.filter((reason) => reason.kind !== 'caution')
  const canAccept =
    step.state === 'proposed' && (step.kind !== 'shared_work' || Boolean(step.shared_work_text))

  return (
    <article className="op-step">
      <p>
        {emptySharedWorkQuestion(step) ? (
          step.then_text
        ) : (
          <>
            <strong>{step.if_text}</strong> {step.then_text}
          </>
        )}
      </p>
      <p className="ov-note">{STEP_STATE_LABELS[step.state]}</p>
      {cautions.map((reason, index) => (
        <p key={`caution-${step.id}-${index}`} className="op-caution">
          {reason.text}
        </p>
      ))}
      {others.map((reason, index) => {
        const key = `${step.id}-${reason.kind}-${index}`
        const open = openReason === key
        return (
          <div key={key}>
            <button
              type="button"
              className="vw-btn sm"
              aria-expanded={open}
              onClick={() => setOpenReason(open ? null : key)}
            >
              Почему этот шаг
            </button>
            {open ? <p>{reason.text}</p> : null}
          </div>
        )
      })}
      {step.candidates.length > 0 ? (
        <fieldset>
          <legend>Кого выбрать</legend>
          {step.candidates.map((person) => (
            <button
              key={person.participant_id}
              type="button"
              className="vw-btn sm"
              aria-pressed={step.chosen_participant_id === person.participant_id}
              disabled={mutation.isPending || step.state === 'done' || step.state === 'skipped'}
              onClick={() =>
                mutation.mutate({ chosen_participant_id: person.participant_id })
              }
            >
              {person.display_name}
            </button>
          ))}
        </fieldset>
      ) : null}
      {step.kind === 'shared_work' && step.state === 'proposed' ? (
        <label>
          Одно полезное дело
          <input
            value={work}
            maxLength={200}
            onChange={(event) => setWork(event.target.value)}
            onBlur={() => {
              if (work !== (step.shared_work_text ?? '')) {
                mutation.mutate({ shared_work_text: work || null })
              }
            }}
          />
        </label>
      ) : null}
      {step.kind === 'shared_work' && step.state === 'proposed' && !step.shared_work_text ? (
        <p>Какое одно полезное дело для чата вы закончите на этой неделе?</p>
      ) : null}
      <label>
        Заметка
        <input
          value={note}
          maxLength={500}
          onChange={(event) => setNote(event.target.value)}
          onBlur={() => {
            if (note !== (step.note ?? '')) mutation.mutate({ note: note || null })
          }}
        />
      </label>
      <div className="op-actions">
        {step.state === 'proposed' ? (
          <>
            <button
              type="button"
              className="vw-btn"
              disabled={!canAccept || mutation.isPending}
              onClick={() => mutation.mutate({ state: 'accepted' })}
            >
              Принять
            </button>
            <button
              type="button"
              className="vw-btn"
              disabled={mutation.isPending}
              onClick={() => mutation.mutate({ state: 'skipped' })}
            >
              Пропустить
            </button>
          </>
        ) : null}
        {step.state === 'accepted' ? (
          <>
            <button
              type="button"
              className="vw-btn"
              disabled={mutation.isPending}
              onClick={() => mutation.mutate({ state: 'done' })}
            >
              Сделано
            </button>
            <button
              type="button"
              className="vw-btn"
              disabled={mutation.isPending}
              onClick={() => mutation.mutate({ state: 'skipped' })}
            >
              Пропустить
            </button>
          </>
        ) : null}
      </div>
      {mutation.isError ? (
        <p role="alert">
          {mutation.error instanceof AssistantRequestError
            ? mutation.error.message
            : errorText(mutation.error)}
        </p>
      ) : null}
    </article>
  )
}

function GoalBlock({
  corpusId,
  goals,
  activeGoal,
  stillHere,
  onChanged,
}: {
  corpusId: string
  goals: OwnerGoalRead[]
  activeGoal: OwnerGoalRead | null
  stillHere: (scope: string) => boolean
  onChanged: () => void
}) {
  const [kind, setKind] = useState<OwnerGoalKind>('helpful')
  const [text, setText] = useState('')
  const createMutation = useMutation({
    mutationFn: () => createOwnerGoal(corpusId, { kind, text: kind === 'custom' ? text : null }),
    onSuccess: () => {
      if (stillHere(corpusId)) onChanged()
    },
  })
  const closeMutation = useMutation({
    mutationFn: () => closeOwnerGoal(corpusId, activeGoal!.id),
    onSuccess: () => {
      if (stillHere(corpusId)) onChanged()
    },
  })

  return (
    <section className="op-block" aria-labelledby="op-goal">
      <h2 id="op-goal">Цель</h2>
      {activeGoal ? (
        <div>
          <p>
            Сейчас: {GOAL_LABELS[activeGoal.kind]}
            {activeGoal.text ? ` — ${activeGoal.text}` : ''}
          </p>
          {activeGoal.kind === 'admin_path' ? (
            <div>
              <p>Это решение владельца чата. По архиву нельзя посчитать ваши шансы.</p>
              <ul>
                {ADMIN_LIST.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <button
            type="button"
            className="vw-btn"
            disabled={closeMutation.isPending}
            onClick={() => closeMutation.mutate()}
          >
            Закрыть цель
          </button>
          {closeMutation.isError ? <p role="alert">{errorText(closeMutation.error)}</p> : null}
        </div>
      ) : (
        <form
          className="op-form"
          onSubmit={(event) => {
            event.preventDefault()
            createMutation.mutate()
          }}
        >
          <p>Цели пока нет. Можно выбрать одну.</p>
          <label>
            Цель
            <select
              value={kind}
              onChange={(event) => setKind(event.target.value as OwnerGoalKind)}
            >
              {(Object.keys(GOAL_LABELS) as OwnerGoalKind[]).map((item) => (
                <option key={item} value={item}>
                  {GOAL_LABELS[item]}
                </option>
              ))}
            </select>
          </label>
          {kind === 'custom' ? (
            <label>
              Своя формулировка
              <input
                value={text}
                maxLength={500}
                onChange={(event) => setText(event.target.value)}
                required
              />
            </label>
          ) : null}
          <button
            type="submit"
            className="vw-btn primary"
            disabled={createMutation.isPending || (kind === 'custom' && !text.trim())}
          >
            Поставить цель
          </button>
          {createMutation.isError ? <p role="alert">{errorText(createMutation.error)}</p> : null}
        </form>
      )}
      {goals.some((item) => item.status === 'closed') ? (
        <details>
          <summary>Закрытые цели</summary>
          <ul>
            {goals
              .filter((item) => item.status === 'closed')
              .map((item) => (
                <li key={item.id}>
                  {GOAL_LABELS[item.kind]}
                  {item.text ? ` — ${item.text}` : ''}
                </li>
              ))}
          </ul>
        </details>
      ) : null}
    </section>
  )
}

function PositionBlock({ report }: { report: OwnerReportRead }) {
  return (
    <section className="op-block" aria-labelledby="op-position">
      <h2 id="op-position">Моё место</h2>
      {report.position.group_note ? <p>{report.position.group_note}</p> : null}
      <table>
        <thead>
          <tr>
            <th>Мера</th>
            <th>Сейчас</th>
            <th>Раньше</th>
            <th>Другие</th>
          </tr>
        </thead>
        <tbody>
          {report.position.measures.map((measure) => (
            <tr key={measure.key}>
              <td>{measure.label}</td>
              <td>
                {formatMeasure(
                  measure.key,
                  measure.mine.value,
                  measure.mine.count,
                  measure.mine.cases,
                )}
              </td>
              <td>
                {formatMeasure(
                  measure.key,
                  measure.earlier.value,
                  measure.earlier.count,
                  measure.earlier.cases,
                )}
              </td>
              <td>
                {measure.group
                  ? `${formatMeasure(measure.key, measure.group.median, measure.group.median, 10)} (${formatMeasure(measure.key, measure.group.q1, measure.group.q1, 10)}–${formatMeasure(measure.key, measure.group.q3, measure.group.q3, 10)})`
                  : (measure.group_note ?? '—')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

const PATTERN_OUTCOMES = [
  ['reaction', 'реакция'],
  ['reply', 'ответ'],
] as const

function patternEffectText(
  outcome: string,
  effect: { effect: number; low: number; high: number; mine: { count: number; cases: number } },
): string {
  return `${outcome}: ${ppRu(effect.effect * 100)} (от ${ppRu(effect.low * 100, false)} до ${ppRu(effect.high * 100)}); у вас: ${intRu(effect.mine.count)} из ${intRu(effect.mine.cases)}`
}

function PatternBlock({ report }: { report: OwnerReportRead }) {
  return (
    <section className="op-block" aria-labelledby="op-pattern">
      <h2 id="op-pattern">Как бывает в этом чате</h2>
      <p>{report.pattern.note}</p>
      {report.pattern.kinds.length === 0 ? (
        <p>Пока слишком мало данных, чтобы показать устойчивые виды сообщений.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Вид</th>
              <th>Сообщений</th>
              <th>Как бывает</th>
            </tr>
          </thead>
          <tbody>
            {report.pattern.kinds.map((kind) => (
              <tr key={kind.kind}>
                <td>{kind.label}</td>
                <td>{intRu(kind.messages)}</td>
                <td>
                  {PATTERN_OUTCOMES.map(([key, label]) => {
                    const effect = kind.effects[key]
                    return effect ? <div key={key}>{patternEffectText(label, effect)}</div> : null
                  })}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function CommunityBlock({ report }: { report: OwnerReportRead }) {
  const current = report.community.current
  const earlier = report.community.earlier
  return (
    <section className="op-block" aria-labelledby="op-community">
      <h2 id="op-community">Признаки сообщества</h2>
      {!current ? (
        <p>Слишком мало данных за последние недели.</p>
      ) : (
        <ul>
          <li>Писали: {intRu(current.people_who_wrote)}</li>
          <li>
            Доля десяти самых активных:{' '}
            {formatMeasure(
              'top_ten_share',
              current.top_ten_share.value,
              current.top_ten_share.count,
              current.top_ten_share.cases,
            )}
          </li>
          <li>Написали впервые: {intRu(current.newcomers)}</li>
          <li>
            Новичкам ответили:{' '}
            {formatMeasure(
              'reply_share',
              current.newcomers_answered.value,
              current.newcomers_answered.count,
              current.newcomers_answered.cases,
            )}
          </li>
          <li>Новые в активном ядре: {intRu(current.new_in_core)}</li>
        </ul>
      )}
      {earlier ? (
        <p className="ov-note">
          В предыдущие {report.window_days} дней писали {intRu(earlier.people_who_wrote)}.
        </p>
      ) : null}
      {report.community.newcomer_note ? <p>{report.community.newcomer_note}</p> : null}
      <p>{report.community.goal}</p>
    </section>
  )
}

function EarlierSteps({ steps }: { steps: OwnerStepRead[] }) {
  return (
    <section className="op-block" aria-labelledby="op-earlier">
      <h2 id="op-earlier">Прежние шаги</h2>
      {steps.length === 0 ? (
        <p>Прежних шагов пока нет.</p>
      ) : (
        <ul>
          {steps.map((step) => (
            <li key={step.id}>
              {formatWhen(step.week_start)} · {STEP_STATE_LABELS[step.state]} ·{' '}
              {emptySharedWorkQuestion(step) ? step.then_text : `${step.if_text} ${step.then_text}`}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ProfileReset({
  corpusId,
  stillHere,
  onDeleted,
}: {
  corpusId: string
  stillHere: (scope: string) => boolean
  onDeleted: () => void
}) {
  const [ask, setAsk] = useState(false)
  const mutation = useMutation({
    mutationFn: () => deleteOwnerProfile(corpusId),
    onSuccess: () => {
      if (!stillHere(corpusId)) return
      setAsk(false)
      onDeleted()
    },
  })
  return (
    <section className="op-block">
      {ask ? (
        <p>
          Удалить профиль, цели и шаги этого корпуса?
          <button
            type="button"
            className="vw-btn danger"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            Удалить план
          </button>
          <button type="button" className="vw-btn" onClick={() => setAsk(false)}>
            Отмена
          </button>
        </p>
      ) : (
        <button type="button" className="vw-btn" onClick={() => setAsk(true)}>
          Сбросить план
        </button>
      )}
      {mutation.isError ? <p role="alert">{errorText(mutation.error)}</p> : null}
    </section>
  )
}
