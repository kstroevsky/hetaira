import { useQuery } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { useMemo, useState } from 'react'

import { fetchCapabilities } from '../api/client'
import type { CapabilityRecord } from '../api/types'
import { MethodPageHeader } from './charts/MethodChrome'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { MetricTip } from './MetricTip'
import { DEFAULT_COLLECTION_PAGE_SIZE, usePagedItems } from './pagedCollection'

type CapabilityViewTab = 'active' | 'deferred' | 'historical'

const APPROVED_TRANCHES = ['ALL', 'A', 'B', 'C', 'D', 'E', 'F'] as const

export function CapabilitiesWorkbench({
  pageSize = DEFAULT_COLLECTION_PAGE_SIZE,
}: {
  pageSize?: number
}) {
  const [tab, setTab] = useState<CapabilityViewTab>('active')
  const [trancheFilter, setTrancheFilter] = useState<string>('ALL')
  const [parentFilter, setParentFilter] = useState<string>('ALL')
  const [searchQuery, setSearchQuery] = useState('')
  const [expandedId, setExpandedId] = useState<string | null>(null)

  const capabilitiesQuery = useQuery({
    queryKey: ['capabilities-inventory'],
    queryFn: fetchCapabilities,
  })

  const data = capabilitiesQuery.data

  const filteredRecords = useMemo(() => {
    if (!data) return [] as CapabilityRecord[]
    const base =
      tab === 'deferred'
        ? data.deferred_children
        : tab === 'historical'
          ? data.children.filter((record) => !record.counts_as_current_obligation)
          : data.children.filter((record) => record.counts_as_current_obligation)

    const normalizedQuery = searchQuery.trim().toLowerCase()
    return base.filter((record) => {
      if (tab === 'active' && trancheFilter !== 'ALL' && record.tranche !== trancheFilter) {
        return false
      }
      if (parentFilter !== 'ALL' && record.parent_id !== parentFilter) {
        return false
      }
      if (!normalizedQuery) return true
      const haystack = [
        record.id,
        record.canonical_requirement_id,
        record.parent_id ?? '',
        record.intended_behavior,
        record.producer,
        record.configuration,
        record.deferral_reason ?? '',
        record.unlock_condition ?? '',
        ...record.audit_ids,
      ]
        .join(' ')
        .toLowerCase()
      return haystack.includes(normalizedQuery)
    })
  }, [data, parentFilter, searchQuery, tab, trancheFilter])

  const pagination = usePagedItems(filteredRecords, pageSize)

  if (capabilitiesQuery.isLoading) {
    return <main className="capabilities-workbench">Загружаем канонический реестр возможностей…</main>
  }
  if (capabilitiesQuery.error) {
    return (
      <main className="capabilities-workbench">
        <p className="annotation-error">
          Не удалось загрузить реестр возможностей: {String(capabilitiesQuery.error)}
        </p>
      </main>
    )
  }
  if (!data) return null

  const { denominators } = data
  const historicalCount = denominators.active_capability_children.historical_stage_records

  return (
    <main className="capabilities-workbench hx-method-page" aria-label="Канонический реестр возможностей">
      <MethodPageHeader
        title="Реестр возможностей и научной зрелости"
        crumb="Возможности"
        lead="Статус реализации и прохождение тестов отделены от научной валидации и повышения метода. Охват областей NLP-01…NLP-22 показывает широту архитектуры, а не знаменатель завершения обязательств."
        statusBadge={
          <span className="hx-chip">
            <ShieldCheck size={13} aria-hidden="true" /> GOV-01 · CLOSE-01 · {data.projection_version}
          </span>
        }
        actions={<MethodTip tip="capabilityInventory" />}
      />

      <div className="hx-method-body">
        <section className="hx-fig" aria-label="Визуальная сводка научной зрелости">
          <header className="hx-fig-head">
            <h3>
              Реализация ≠ валидация: из {denominators.scientific_maturity.total_current_children}{' '}
              активных методов повышено {denominators.scientific_maturity.promoted}
            </h3>
            <p className="hx-fig-sub">
              Каждый квадрат — текущая дочерняя запись реестра. Зелёный/бирюзовый — прошла эталонную
              оценку; полый — без независимой оценки; ноль повышенных (PROMOTED).
            </p>
          </header>
          <div className="hx-units md" aria-hidden="true">
            {Array.from({ length: denominators.scientific_maturity.validated }).map((_, i) => (
              <i key={`val-${i}`} className="hx-u-pro" />
            ))}
            {Array.from({ length: denominators.scientific_maturity.reference_evaluated }).map((_, i) => (
              <i key={`ref-${i}`} className="hx-u-accent" />
            ))}
            {Array.from({ length: denominators.scientific_maturity.unevaluated }).map((_, i) => (
              <i key={`unev-${i}`} className="hx-u-hollow" />
            ))}
          </div>
          <div className="hx-legend-key">
            <span>
              <i className="hx-mk pro" /> VALIDATED: {denominators.scientific_maturity.validated}
            </span>
            <span>
              <i className="hx-mk accent" /> REFERENCE_EVALUATED:{' '}
              {denominators.scientific_maturity.reference_evaluated}
            </span>
            <span>
              <i className="hx-mk hollow" /> UNEVALUATED: {denominators.scientific_maturity.unevaluated}
            </span>
          </div>
        </section>

      <section className="capabilities-denominators" aria-label="Явные знаменатели реестра">
        <article className="capability-stat-card">
          <span className="method-heading">
            Охват областей (breadth)
            <MetricTip title="Охват областей">
              {denominators.source_area_breadth.note}
            </MetricTip>
          </span>
          <strong>
            {denominators.source_area_breadth.areas_with_active_children} /{' '}
            {denominators.source_area_breadth.total_parent_areas}
          </strong>
          <small>только широта областей, не знаменатель готовности</small>
        </article>

        <article className="capability-stat-card">
          <span className="method-heading">
            Активные обязательства
            <MetricTip title="Активные обязательства плана">
              Число канонических обязательств плана продолжения, отображённых на текущие
              дочерние записи без двойного учёта исторических стадий.
            </MetricTip>
          </span>
          <strong>
            {denominators.active_continuation_obligations.implemented} /{' '}
            {denominators.active_continuation_obligations.total}
          </strong>
          <small>
            текущих дочерних записей: {denominators.active_capability_children.current_obligation_children}{' '}
            · исторических стадий: {historicalCount}
          </small>
        </article>

        <article className="capability-stat-card">
          <span className="method-heading">
            Научная оценка
            <MetricTip title="Независимое измерение оценки">
              REFERENCE_EVALUATED относится к узким инженерным/модельным эталонным проверкам, а
              не к полной лингвистической или причинной валидации. VALIDATED требует независимого
              прохождения всех ворот.
            </MetricTip>
          </span>
          <strong>
            {denominators.scientific_maturity.reference_evaluated} /{' '}
            {denominators.scientific_maturity.total_current_children} ref-eval
          </strong>
          <small>
            UNEVALUATED: {denominators.scientific_maturity.unevaluated} · VALIDATED:{' '}
            {denominators.scientific_maturity.validated}
          </small>
        </article>

        <article className="capability-stat-card">
          <span className="method-heading">
            Статус повышения (promotion)
            <MetricTip title="Статус научного повышения">
              Ни одна запись не получает статус PROMOTED автоматически по факту реализации или
              зелёного набора регрессионных тестов.
            </MetricTip>
          </span>
          <strong>
            {denominators.scientific_maturity.promoted} /{' '}
            {denominators.scientific_maturity.total_current_children} promoted
          </strong>
          <small>PROVISIONAL: {denominators.scientific_maturity.provisional}</small>
        </article>

        <article className="capability-stat-card">
          <span className="method-heading">
            Отложенные альтернативы
            <MetricTip title="Отложенные методы и ограничения">
              Сохранённые альтернативы NLP-01-LATER…NLP-22-LATER и явные барьеры DEFER-LLM,
              DEFER-CAUSAL, DEFER-CALIBRATION остаются неактивными до выполнения условий
              разблокировки.
            </MetricTip>
          </span>
          <strong>{denominators.deferred_obligations.total}</strong>
          <small>
            challengers: {denominators.deferred_obligations.deferred_challengers} · guardrails:{' '}
            {denominators.deferred_obligations.deferred_guardrails}
          </small>
        </article>

        <article className="capability-stat-card">
          <span className="method-heading">
            Покрытие аудита
            <MetricTip title="Покрытие идентификаторов аудита">
              Число канонических пунктов аудита AUD-01…AUD-40, связанных с записями реестра.
            </MetricTip>
          </span>
          <strong>
            {denominators.audit_coverage.mapped_audits} /{' '}
            {denominators.audit_coverage.total_canonical_audits}
          </strong>
          <small>
            транши A–F:{' '}
            {Object.entries(denominators.tranche_counts)
              .map(([tranche, count]) => `${tranche}:${count}`)
              .join(' · ')}
          </small>
        </article>
      </section>

      <section className="capabilities-controls" aria-label="Фильтры реестра возможностей">
        <div className="capabilities-tabs" role="tablist" aria-label="Разделы реестра">
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'active'}
            className={tab === 'active' ? 'active' : ''}
            onClick={() => {
              setTab('active')
              pagination.setPage(0)
            }}
          >
            Активные ({denominators.active_capability_children.current_obligation_children})
          </button>
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'deferred'}
            className={tab === 'deferred' ? 'active' : ''}
            onClick={() => {
              setTab('deferred')
              pagination.setPage(0)
            }}
          >
            Отложенные ({denominators.deferred_obligations.total})
          </button>
          <button
            role="tab"
            type="button"
            aria-selected={tab === 'historical'}
            className={tab === 'historical' ? 'active' : ''}
            onClick={() => {
              setTab('historical')
              pagination.setPage(0)
            }}
          >
            Исторические стадии ({historicalCount})
          </button>
        </div>

        <div className="capabilities-filter-row">
          {tab === 'active' ? (
            <label>
              Транш (A–F)
              <select
                aria-label="Фильтр по траншу"
                value={trancheFilter}
                onChange={(event) => {
                  setTrancheFilter(event.target.value)
                  pagination.setPage(0)
                }}
              >
                {APPROVED_TRANCHES.map((tranche) => (
                  <option key={tranche} value={tranche}>
                    {tranche === 'ALL'
                      ? 'Все транши'
                      : `Транш ${tranche} (${denominators.tranche_counts[tranche] ?? 0})`}
                  </option>
                ))}
              </select>
            </label>
          ) : null}

          <label>
            Область NLP
            <select
              aria-label="Фильтр по области NLP"
              value={parentFilter}
              onChange={(event) => {
                setParentFilter(event.target.value)
                pagination.setPage(0)
              }}
            >
              <option value="ALL">Все области</option>
              {data.parent_ids.map((parentId) => (
                <option key={parentId} value={parentId}>
                  {parentId}
                </option>
              ))}
            </select>
          </label>

          <label className="capabilities-search-field">
            Поиск
            <input
              aria-label="Поиск по реестру возможностей"
              value={searchQuery}
              onChange={(event) => {
                setSearchQuery(event.target.value)
                pagination.setPage(0)
              }}
              placeholder="ID, producer, AUD-33, условие разблокировки…"
            />
          </label>
        </div>
      </section>

      <section className="capabilities-list" aria-label="Список записей реестра">
        {pagination.items.length === 0 ? (
          <p className="capabilities-empty">По текущим фильтрам записей не найдено.</p>
        ) : (
          pagination.items.map((record) => {
            const isExpanded = expandedId === record.id
            return (
              <article className="capability-record-card" key={record.id}>
                <div className="capability-record-head">
                  <div>
                    <strong>{record.id}</strong>
                    {record.canonical_requirement_id !== record.id ? (
                      <span className="capability-badge">{record.canonical_requirement_id}</span>
                    ) : null}
                    {record.parent_id ? (
                      <span className="capability-badge subtle">{record.parent_id}</span>
                    ) : null}
                    <span className="capability-badge subtle">
                      Транш {record.tranche}
                      {record.implementation_chronology &&
                      record.implementation_chronology !== record.tranche
                        ? ` (реализация: ${record.implementation_chronology})`
                        : ''}
                    </span>
                    {!record.counts_as_current_obligation ? (
                      <span className="capability-badge warning">
                        Историческая стадия · заменена {record.superseded_by}
                      </span>
                    ) : null}
                  </div>
                  <div className="capability-lifecycle-pills">
                    <span className="capability-badge">{record.implementation_state}</span>
                    <span className="capability-badge subtle">{record.method_role}</span>
                    <span className="capability-badge subtle">{record.evaluation_state}</span>
                    <span className="capability-badge warning">{record.promotion_state}</span>
                  </div>
                </div>

                <p className="capability-behavior">{record.intended_behavior}</p>

                {record.disposition === 'deferred' ? (
                  <div className="capability-deferred-box">
                    <div>
                      <strong>Причина отложения:</strong> {record.deferral_reason}
                    </div>
                    <div>
                      <strong>Условие разблокировки:</strong> {record.unlock_condition}
                    </div>
                  </div>
                ) : null}

                <div className="capability-meta-line">
                  <span>
                    <strong>Producer:</strong> <code>{record.producer}</code>
                  </span>
                  {record.implementation_commit ? (
                    <span>
                      <strong>Commit:</strong> <code>{record.implementation_commit}</code>
                    </span>
                  ) : null}
                  {record.audit_ids.length > 0 ? (
                    <span>
                      <strong>Аудит:</strong> {record.audit_ids.join(', ')}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    className="capability-drill-btn"
                    aria-expanded={isExpanded}
                    onClick={() => setExpandedId(isExpanded ? null : record.id)}
                  >
                    {isExpanded ? 'Скрыть доказательства' : 'Показать доказательства'}
                  </button>
                </div>

                {isExpanded ? (
                  <div className="capability-drill-panel">
                    <div>
                      <strong>Источник:</strong> <code>{record.source_reference}</code> · роль в
                      реестре: <code>{record.ledger_role}</code> · контракт:{' '}
                      <code>{record.contract_state}</code>
                    </div>
                    <div>
                      <strong>Конфигурация:</strong> {record.configuration}
                    </div>
                    <div>
                      <strong>Зависимости:</strong>{' '}
                      {record.dependencies.length > 0 ? record.dependencies.join(', ') : '—'}
                    </div>
                    <div>
                      <strong>Доказательства реализации:</strong>{' '}
                      {record.implementation_evidence.length > 0
                        ? record.implementation_evidence.join('; ')
                        : '— (не реализовано, отложено)'}
                    </div>
                    <div>
                      <strong>Тесты:</strong>{' '}
                      {record.tests.length > 0 ? record.tests.join(', ') : '—'}
                    </div>
                  </div>
                ) : null}
              </article>
            )
          })
        )}
      </section>

      <CollectionPagination label="capabilities" pagination={pagination} />

      <details className="technical-payload-details">
        <summary className="method-heading">
          Полный технический JSON реестра <MethodTip tip="technicalResult" />
        </summary>
        <pre>{JSON.stringify(data, null, 2)}</pre>
      </details>
      </div>
    </main>
  )
}
