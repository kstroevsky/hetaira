import { useQuery } from '@tanstack/react-query'
import { Check, Clock, Download } from 'lucide-react'
import { useMemo, useState } from 'react'

import { fetchCapabilities } from '../api/client'
import type { CapabilityInventory, CapabilityRecord } from '../api/types'
import { ArtifactDetails } from './ArtifactDetails'
import { CAPABILITY_DEFERRED, CAPABILITY_DONE } from './capabilityText'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { DEFAULT_COLLECTION_PAGE_SIZE, usePagedItems } from './pagedCollection'
import { countRu } from './ui/formatRu'
import { Fold, MethodFigure, MethodLoading, MethodPage, MethodTable } from './ui/MethodFrame'

const LABEL = 'Возможности и зрелость'

type View = 'active' | 'deferred' | 'historical'

const TRANCHES = ['A', 'B', 'C', 'D', 'E', 'F']
const ROLE: Record<string, string> = {
  PRODUCTION: 'Рабочий',
  BASELINE: 'Базовый',
  CHALLENGER: 'Пробный',
}

const doneRu = (record: CapabilityRecord) => CAPABILITY_DONE[record.id] ?? record.intended_behavior
const deferredRu = (record: CapabilityRecord): [string, string] =>
  CAPABILITY_DEFERRED[record.id] ?? [record.intended_behavior, record.unlock_condition ?? '—']

function Evaluation({ record }: { record: CapabilityRecord }) {
  if (record.evaluation_state === 'UNEVALUATED')
    return <span className="ov-note">не оценивалось</span>
  return (
    <span className="vw-chip acc">
      <Check size={13} aria-hidden="true" />
      {record.evaluation_state === 'VALIDATED' ? 'подтверждено' : 'сверено'}
    </span>
  )
}

/** The registry's own words and the evidence behind one record. */
function RecordFacts({ record }: { record: CapabilityRecord }) {
  const facts: Array<[string, string | null]> = [
    ['Запись в реестре', record.intended_behavior],
    ['Почему отложено', record.deferral_reason],
    ['Условие в реестре', record.unlock_condition],
    ['Область', record.parent_id],
    [
      'Транш',
      record.implementation_chronology && record.implementation_chronology !== record.tranche
        ? `${record.tranche} (сделано в ${record.implementation_chronology})`
        : record.tranche,
    ],
    ['Исполнитель', record.producer],
    ['Настройка', record.configuration],
    ['Коммит', record.implementation_commit],
    ['Где сделано', record.implementation_evidence.join(', ')],
    ['Тесты', record.tests.join(', ')],
    ['Зависит от', record.dependencies.join(', ')],
    ['Аудит', record.audit_ids.join(', ')],
    [
      'Статусы',
      [
        record.implementation_state,
        record.method_role,
        record.evaluation_state,
        record.promotion_state,
        record.contract_state,
      ].join(', '),
    ],
    ['Источник', record.source_reference],
  ]
  return (
    <dl className="ov-dl">
      {facts.map(([name, text]) =>
        text ? (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{text}</dd>
          </div>
        ) : null,
      )}
    </dl>
  )
}

/** The sentence opens its own evidence, so a row stays one line high. */
function RecordLine({ record, text }: { record: CapabilityRecord; text: string }) {
  return (
    <details className="cap-more">
      <summary>{text}</summary>
      <RecordFacts record={record} />
    </details>
  )
}

function ShareRow({ name, count, total, accent }: { name: string; count: number; total: number; accent?: boolean }) {
  return (
    <li>
      <span>{name}</span>
      <span className="lab-units" aria-hidden="true">
        {Array.from({ length: total }, (_, index) => (
          <i key={index} className={index >= count ? 'empty' : accent ? 'accent' : ''} />
        ))}
      </span>
      <b>
        {count} из {total}
      </b>
    </li>
  )
}

function download(data: CapabilityInventory) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'capabilities.json'
  link.click()
  URL.revokeObjectURL(url)
}

export function CapabilitiesWorkbench({
  pageSize = DEFAULT_COLLECTION_PAGE_SIZE,
}: {
  pageSize?: number
}) {
  const [view, setView] = useState<View>('active')
  const [tranche, setTranche] = useState('')
  const [parent, setParent] = useState('')
  const [search, setSearch] = useState('')
  const { data, error } = useQuery({
    queryKey: ['capabilities-inventory'],
    queryFn: ({ signal }) => fetchCapabilities(signal),
  })

  const lists = useMemo(
    () => ({
      active: data?.children.filter((record) => record.counts_as_current_obligation) ?? [],
      deferred: data?.deferred_children ?? [],
      historical: data?.children.filter((record) => !record.counts_as_current_obligation) ?? [],
    }),
    [data],
  )
  const found = useMemo(() => {
    const query = search.trim().toLowerCase()
    return lists[view].filter(
      (record) =>
        (view !== 'active' || !tranche || record.tranche === tranche) &&
        (!parent || record.parent_id === parent) &&
        (!query ||
          [
            record.id,
            record.canonical_requirement_id,
            record.parent_id,
            record.intended_behavior,
            ...(view === 'deferred' ? deferredRu(record) : [doneRu(record)]),
            record.producer,
            record.configuration,
            record.deferral_reason,
            record.unlock_condition,
            ...record.audit_ids,
          ]
            .join(' ')
            .toLowerCase()
            .includes(query)),
    )
  }, [lists, parent, search, tranche, view])
  const pages = usePagedItems(found, pageSize)

  if (error)
    return (
      <MethodPage label={LABEL} title="Реестр не открылся" lead="Список возможностей не загрузился.">
        <p className="mt-error" role="alert">
          {error.message}
        </p>
      </MethodPage>
    )
  if (!data) return <MethodLoading label={LABEL}>Загружаем реестр…</MethodLoading>

  const total = lists.active.length
  const maturity = data.denominators.scientific_maturity
  const breadth = data.denominators.source_area_breadth
  const audit = data.denominators.audit_coverage
  const duties = data.denominators.active_continuation_obligations
  const implemented = lists.active.filter((record) => record.implementation_state === 'IMPLEMENTED').length
  const inView = new Set(lists[view].map((record) => record.parent_id))
  const parents = data.parent_ids.filter((id) => inView.has(id))
  const reset = <T,>(set: (value: T) => void) => (value: T) => {
    set(value)
    pages.setPage(0)
  }
  const filtered = Boolean(search.trim() || parent || (view === 'active' && tranche))

  return (
    <MethodPage
      label={LABEL}
      title="Возможности и зрелость"
      lead="«Работает» и «научно подтверждено» — разные вещи. Реестр держит их отдельно."
    >
      {view === 'active' ? (
        <MethodFigure
          title={
            <>
              Реализовано {implemented} из {total}, научно подтверждено {maturity.validated}{' '}
              <MethodTip tip="capabilityInventory" />
            </>
          }
          sub={`${countRu(total, 'текущая запись', 'текущие записи', 'текущих записей')} реестра. Каждый квадрат — одна.`}
          cap={`Пунктов плана закрыто: ${duties.implemented} из ${duties.total}. Охват областей: ${breadth.areas_with_active_children} из ${breadth.total_parent_areas}, это ширина архитектуры, а не процент готовности. Пунктов аудита связано с записями: ${audit.mapped_audits} из ${audit.total_canonical_audits}.`}
        >
          <ul className="cap-rows">
            <ShareRow name="Реализовано" count={implemented} total={total} />
            <ShareRow
              name="Сверено с эталоном"
              count={maturity.reference_evaluated}
              total={total}
              accent
            />
            <ShareRow name="Научно подтверждено" count={maturity.validated} total={total} accent />
            <ShareRow name="Повышено до вывода" count={maturity.promoted} total={total} accent />
          </ul>
        </MethodFigure>
      ) : null}

      <section className="ov-sec" aria-label="Записи реестра">
        <div className="vw-seg" role="group" aria-label="Какие записи показать">
          {(
            [
              ['active', 'Текущие'],
              ['deferred', 'Отложенные'],
              ['historical', 'Исторические'],
            ] as const
          ).map(([key, name]) => (
            <button
              key={key}
              type="button"
              aria-pressed={view === key}
              onClick={() => {
                reset(setView)(key)
                setParent('')
              }}
            >
              {name} ({lists[key].length})
            </button>
          ))}
        </div>
        {view === 'deferred' ? (
          <p>Эти методы сознательно не включены. У каждого есть условие, которое откроет работу.</p>
        ) : null}
        {view === 'active' ? <p className="ov-note">Нажмите на строку, чтобы увидеть код, тесты и источник.</p> : null}
        {view === 'historical' ? null : (
          <div className="cap-filters">
            {view === 'active' ? (
              <label>
                Транш
                <select value={tranche} onChange={(event) => reset(setTranche)(event.target.value)}>
                  <option value="">Все</option>
                  {TRANCHES.map((name) => (
                    <option key={name} value={name}>
                      {name} ({data.denominators.tranche_counts[name] ?? 0})
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label>
              Область
              <select value={parent} onChange={(event) => reset(setParent)(event.target.value)}>
                <option value="">Все области</option>
                {parents.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Найти
              <input
                className="vw-in"
                value={search}
                onChange={(event) => reset(setSearch)(event.target.value)}
                placeholder="Код, исполнитель, условие"
              />
            </label>
          </div>
        )}

        {pages.items.length === 0 ? (
          <p role="status">
            {filtered ? 'По этим условиям записей нет.' : 'Записей нет.'}{' '}
            {filtered ? (
              <button
                type="button"
                className="vw-btn sm"
                onClick={() => {
                  setSearch('')
                  setParent('')
                  setTranche('')
                }}
              >
                Сбросить условия
              </button>
            ) : null}
          </p>
        ) : view === 'active' ? (
          <MethodTable
            head={['Код', 'Что сделано', 'Зрелость', 'Сверка с эталоном']}
            minWidth={720}
            rows={pages.items.map((record) => ({
              key: record.id,
              cells: [
                <code>{record.id}</code>,
                <RecordLine record={record} text={doneRu(record)} />,
                ROLE[record.method_role] ?? record.method_role,
                <Evaluation record={record} />,
              ],
            }))}
          />
        ) : view === 'deferred' ? (
          <MethodTable
            head={['Код', 'Что отложено', 'Что откроет путь']}
            minWidth={720}
            rows={pages.items.map((record) => {
              const [what, unlock] = deferredRu(record)
              return {
                key: record.id,
                cells: [
                  <code>{record.id.replace(/-LATER$/, '')}</code>,
                  <RecordLine record={record} text={what} />,
                  unlock,
                ],
              }
            })}
          />
        ) : (
          pages.items.map((record) => (
            <article className="lab-card cap-past" key={record.id}>
              <header>
                <span className="vw-chip past">
                  <Clock size={13} aria-hidden="true" /> Историческая стадия
                </span>
                <code>{record.id}</code>
                {record.superseded_by ? (
                  <span className="ov-note">
                    заменена на <code>{record.superseded_by}</code>
                  </span>
                ) : null}
              </header>
              <h3>{doneRu(record)}</h3>
              <p>
                Запись сохранена, чтобы было видно, почему старые отчёты отличаются. В счёт текущих
                возможностей она не входит.
              </p>
              <RecordFacts record={record} />
            </article>
          ))
        )}
        <CollectionPagination label="записи реестра" pagination={pages} />
      </section>

      <Fold title="Реестр целиком">
        <p>
          <button type="button" className="vw-btn sm" onClick={() => download(data)}>
            <Download size={14} aria-hidden="true" /> Скачать JSON
          </button>{' '}
          <code>{data.projection_version}</code>
        </p>
        <ArtifactDetails value={data} />
      </Fold>
    </MethodPage>
  )
}
