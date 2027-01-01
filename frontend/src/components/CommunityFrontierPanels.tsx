import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'

import {
  createCpieRun,
  createCultureRun,
  createMultiplexRun,
  fetchAliasDiscoveries,
  fetchCultureLineages,
  fetchCultureLore,
  fetchCultureNormIts,
  fetchDisambiguationQueue,
  fetchMergeCandidates,
  fetchMultiplexEdges,
  fetchMultiplexRoleSignatures,
  fetchNilClusters,
  mapProfileErrorRu,
  resolveCpieAlias,
  resolveCpieMerge,
  resolveDisambiguationItem,
  type CpieAliasMergeAction,
  type CpieResolveKind,
  type MultiplexEdge,
  type MultiplexLayer,
} from '../api/profilesClient'
import type { SourceDeepLink } from '../sourceLinkState'
import { ParticipantRosterSelect } from './ParticipantRosterSelect'

type CommunityFrontierPanelsProps = {
  corpusId: string
  snapshotId: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}

type FrontierTab = 'cpie' | 'multiplex' | 'culture'

const TABS: Array<{ id: FrontierTab; label: string }> = [
  { id: 'cpie', label: 'Уточнение упоминаний' },
  { id: 'multiplex', label: 'Многослойный граф' },
  { id: 'culture', label: 'Культура и нормы' },
]

const LAYER_ORDER: Array<{ id: MultiplexLayer; label: string }> = [
  { id: 'reply', label: 'L1 прямые ответы' },
  { id: 'copresence', label: 'L2 совместное присутствие в разговоре' },
  { id: 'reaction', label: 'L3 семантика реакций' },
  { id: 'talk_about', label: 'L4 разговор о человеке' },
  { id: 'stance', label: 'L5 жёстко калиброванная позиция' },
]

const SIGNATURE_LABELS: Record<string, string> = {
  multiplex_degree: 'суммарная степень по слоям снимка',
  layer_overlap: 'перекрытие слоёв',
  versatility: 'разнообразие слоёв',
  participation: 'участие по слоям',
}

const LIFECYCLE_LABELS: Record<string, string> = {
  origin: 'происхождение',
  early_adopt: 'раннее подхватывание',
  cross_cluster: 'переход между кругами',
  peak: 'пик',
  ironic_mutation: 'ироническое изменение',
  fossil: 'окаменевшая форма',
}

function queryErrorText(error: unknown): string {
  return mapProfileErrorRu(error)
}

const CPIE_STATUS_RU: Record<string, string> = {
  pending: 'ожидает решения',
  proposed: 'предложено',
  confirmed: 'подтверждено',
  rejected: 'отклонено',
  open: 'открыто',
  decided: 'решено',
  review: 'на проверке',
  reviewable: 'на проверке',
}

function cpieStatusLabel(status: string): string {
  return CPIE_STATUS_RU[status] ?? 'неизвестный статус'
}

function isCpieReviewable(status: string): boolean {
  return status === 'pending' || status === 'proposed' || status === 'review' || status === 'reviewable'
}

function formatMaybe(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

const SOURCE_ANCHOR_UNAVAILABLE =
  'Открыть первоисточник сейчас нельзя: переход к источнику в этом окне не подключён.'

function CultureCitationButton({
  label,
  link,
  onOpenSourceAnchor,
}: {
  label: string
  link: SourceDeepLink
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  const canOpen = Boolean(onOpenSourceAnchor)
  return (
    <button
      type="button"
      className="ov-link"
      disabled={!canOpen}
      title={canOpen ? undefined : SOURCE_ANCHOR_UNAVAILABLE}
      aria-label={canOpen ? label : `${label}. ${SOURCE_ANCHOR_UNAVAILABLE}`}
      onClick={() => {
        if (!onOpenSourceAnchor) return
        onOpenSourceAnchor(link)
      }}
    >
      {label}
    </button>
  )
}

function hardSignLabel(edge: MultiplexEdge): string | null {
  if (edge.layer !== 'stance') return null
  if (edge.sign_basis !== 'hard') return null
  if (edge.sign === 1) return 'жёсткое согласие'
  if (edge.sign === -1) return 'жёсткое несогласие'
  if (edge.sign === 0) return 'жёсткий знак не выставлен'
  return 'неразрешено'
}

export function CommunityFrontierPanels({
  corpusId,
  snapshotId,
  onOpenSourceAnchor,
}: CommunityFrontierPanelsProps) {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<FrontierTab>('cpie')
  const [targets, setTargets] = useState<Record<string, string>>({})
  const snapshotReady = snapshotId.trim().length > 0

  const queueQuery = useQuery({
    queryKey: ['cpie-queue', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchDisambiguationQueue(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const aliasQuery = useQuery({
    queryKey: ['cpie-aliases', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchAliasDiscoveries(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const mergeQuery = useQuery({
    queryKey: ['cpie-merges', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchMergeCandidates(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const nilQuery = useQuery({
    queryKey: ['cpie-nil', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchNilClusters(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const edgesQuery = useQuery({
    queryKey: ['multiplex-edges', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchMultiplexEdges(corpusId, snapshotId, undefined, signal),
    enabled: snapshotReady,
  })
  const signaturesQuery = useQuery({
    queryKey: ['multiplex-signatures', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchMultiplexRoleSignatures(corpusId, snapshotId, undefined, signal),
    enabled: snapshotReady,
  })
  const lineagesQuery = useQuery({
    queryKey: ['culture-lineages', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchCultureLineages(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const loreQuery = useQuery({
    queryKey: ['culture-lore', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchCultureLore(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const itsQuery = useQuery({
    queryKey: ['culture-its', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchCultureNormIts(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })

  const resolveMutation = useMutation({
    mutationFn: (payload: { itemId: string; kind: CpieResolveKind; target_id?: string }) =>
      resolveDisambiguationItem(corpusId, payload.itemId, {
        snapshot_id: snapshotId,
        kind: payload.kind,
        target_id: payload.target_id,
        actor: 'owner',
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cpie-queue', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['cpie-aliases', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['cpie-merges', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['cpie-nil', corpusId, snapshotId] })
    },
  })
  const invalidateCpieScope = (vars: { corpusId: string; snapshotId: string }) => {
    void queryClient.invalidateQueries({
      queryKey: ['cpie-aliases', vars.corpusId, vars.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['cpie-merges', vars.corpusId, vars.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['cpie-queue', vars.corpusId, vars.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['cpie-nil', vars.corpusId, vars.snapshotId],
    })
  }
  const aliasResolveMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      snapshotId: string
      id: string
      action: CpieAliasMergeAction
    }) => resolveCpieAlias(vars.corpusId, vars.id, vars.action),
    onSuccess: (_data, vars) => {
      invalidateCpieScope(vars)
    },
  })
  const mergeResolveMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      snapshotId: string
      id: string
      action: CpieAliasMergeAction
    }) => resolveCpieMerge(vars.corpusId, vars.id, vars.action),
    onSuccess: (_data, vars) => {
      invalidateCpieScope(vars)
    },
  })
  const cpieRunMutation = useMutation({
    mutationFn: () => createCpieRun(corpusId, snapshotId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cpie-queue', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['cpie-aliases', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['cpie-merges', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['cpie-nil', corpusId, snapshotId] })
    },
  })
  const multiplexRunMutation = useMutation({
    mutationFn: () => createMultiplexRun(corpusId, snapshotId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['multiplex-edges', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['multiplex-signatures', corpusId, snapshotId] })
    },
  })
  const cultureRunMutation = useMutation({
    mutationFn: () => createCultureRun(corpusId, { snapshot_id: snapshotId }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['culture-lineages', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['culture-lore', corpusId, snapshotId] })
      void queryClient.invalidateQueries({ queryKey: ['culture-its', corpusId, snapshotId] })
    },
  })

  const edgesByLayer = useMemo(() => {
    const grouped: Record<string, MultiplexEdge[]> = {
      reply: [],
      copresence: [],
      reaction: [],
      talk_about: [],
      stance: [],
    }
    for (const edge of edgesQuery.data?.items ?? []) {
      const layer = edge.layer in grouped ? edge.layer : 'reply'
      grouped[layer] = [...(grouped[layer] ?? []), edge]
    }
    return grouped
  }, [edgesQuery.data])

  const openQueue = (queueQuery.data?.items ?? []).filter((item) => item.status === 'open')
  const loadingAny =
    snapshotReady &&
    (queueQuery.isLoading ||
      edgesQuery.isLoading ||
      lineagesQuery.isLoading ||
      itsQuery.isLoading)
  const firstError =
    queueQuery.error ??
    aliasQuery.error ??
    mergeQuery.error ??
    nilQuery.error ??
    edgesQuery.error ??
    signaturesQuery.error ??
    lineagesQuery.error ??
    loreQuery.error ??
    itsQuery.error ??
    resolveMutation.error ??
    cpieRunMutation.error ??
    multiplexRunMutation.error ??
    cultureRunMutation.error

  return (
    <section className="portrait-panel" aria-label="Методы сообщества">
      <header className="ov-head">
        <h3>Методы сообщества</h3>
        <p className="ov-note">Уточнение имён, слои связей и память норм этого снимка.</p>
      </header>
      {!snapshotReady ? (
        <p className="search-banner error" role="alert">
          Снимок не выбран: запросы методов сообщества не отправляются.
        </p>
      ) : null}
      {loadingAny ? (
        <p className="ov-note" role="status">
          Загрузка методов сообщества…
        </p>
      ) : null}
      {firstError ? (
        <p className="search-banner error" role="alert">
          {queryErrorText(firstError)}
        </p>
      ) : null}
      <div role="tablist" aria-label="Разделы методов сообщества">
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            className="vw-btn sm"
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === 'cpie' ? (
        <section aria-label="Уточнение упоминаний">
          <h4>Кого имеют в виду?</h4>
          <p>
            <button
              type="button"
              className="vw-btn sm"
              disabled={!snapshotReady || cpieRunMutation.isPending}
              onClick={() => cpieRunMutation.mutate()}
            >
              Рассчитать CPIE
            </button>
          </p>
          {cpieRunMutation.isError ? (
            <p className="search-banner error" role="alert">
              {queryErrorText(cpieRunMutation.error)}
            </p>
          ) : null}
          {openQueue.length === 0 ? (
            <p className="ov-note">Нет открытых неоднозначных имён</p>
          ) : null}
          <ul>
            {openQueue.map((item) => (
              <li key={item.id}>
                <strong>{item.surface_nfc}</strong>
                <span>
                  {' '}
                  · говорящий {item.speaker_id} · упоминаний {item.mention_count} · энтропия{' '}
                  {item.entropy}
                </span>
                <ParticipantRosterSelect
                  corpusId={corpusId}
                  snapshotId={snapshotId}
                  value={targets[item.id] ?? ''}
                  onChange={(participantId) => {
                    setTargets((current) => ({
                      ...current,
                      [item.id]: participantId,
                    }))
                  }}
                  label={`Идентификатор участника для подтверждения: ${item.surface_nfc} (${item.id})`}
                />
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={!targets[item.id]}
                  onClick={() =>
                    resolveMutation.mutate({
                      itemId: item.id,
                      kind: 'member',
                      target_id: targets[item.id],
                    })
                  }
                >
                  Подтвердить
                </button>
                <button
                  type="button"
                  className="vw-btn sm"
                  onClick={() => resolveMutation.mutate({ itemId: item.id, kind: 'nil' })}
                >
                  Отметить как внешнего
                </button>
                <button
                  type="button"
                  className="vw-btn sm"
                  onClick={() => resolveMutation.mutate({ itemId: item.id, kind: 'ambiguous' })}
                >
                  Оставить неоднозначным
                </button>
              </li>
            ))}
          </ul>

          <h5>Найденные имена</h5>
          <p>
            <span className="ov-note">автосвязывание отключено</span>
          </p>
          {aliasResolveMutation.isError ? (
            <p className="search-banner error" role="alert">
              Не удалось обработать найденное имя. {queryErrorText(aliasResolveMutation.error)}
            </p>
          ) : null}
          <ul>
            {(aliasQuery.data?.items ?? []).map((item) => (
              <li key={item.id}>
                {item.surface_nfc} → {item.proposed_participant_id} · {cpieStatusLabel(item.status)} ·
                дней {item.day_count}
                {isCpieReviewable(item.status) ? (
                  <>
                    {' '}
                    <button
                      type="button"
                      className="vw-btn sm"
                      aria-label={`Подтвердить имя ${item.surface_nfc}`}
                      disabled={aliasResolveMutation.isPending}
                      onClick={() =>
                        aliasResolveMutation.mutate({
                          corpusId,
                          snapshotId,
                          id: item.id,
                          action: 'confirm',
                        })
                      }
                    >
                      Подтвердить
                    </button>
                    <button
                      type="button"
                      className="vw-btn sm"
                      aria-label={`Отклонить имя ${item.surface_nfc}`}
                      disabled={aliasResolveMutation.isPending}
                      onClick={() =>
                        aliasResolveMutation.mutate({
                          corpusId,
                          snapshotId,
                          id: item.id,
                          action: 'reject',
                        })
                      }
                    >
                      Отклонить
                    </button>
                  </>
                ) : null}
              </li>
            ))}
          </ul>

          <h5>Кандидаты на объединение учётных записей</h5>
          <p>
            <span className="ov-note">автосвязывание отключено</span>
          </p>
          {mergeResolveMutation.isError ? (
            <p className="search-banner error" role="alert">
              Не удалось обработать кандидата на объединение.{' '}
              {queryErrorText(mergeResolveMutation.error)}
            </p>
          ) : null}
          <ul>
            {(mergeQuery.data?.items ?? []).map((item) => (
              <li key={item.id}>
                {item.participant_a_id} ↔ {item.participant_b_id} · {cpieStatusLabel(item.status)} ·
                оценка {item.score}
                {isCpieReviewable(item.status) ? (
                  <>
                    {' '}
                    <button
                      type="button"
                      className="vw-btn sm"
                      aria-label={`Подтвердить объединение ${item.participant_a_id} и ${item.participant_b_id}`}
                      disabled={mergeResolveMutation.isPending}
                      onClick={() =>
                        mergeResolveMutation.mutate({
                          corpusId,
                          snapshotId,
                          id: item.id,
                          action: 'confirm',
                        })
                      }
                    >
                      Подтвердить
                    </button>
                    <button
                      type="button"
                      className="vw-btn sm"
                      aria-label={`Отклонить объединение ${item.participant_a_id} и ${item.participant_b_id}`}
                      disabled={mergeResolveMutation.isPending}
                      onClick={() =>
                        mergeResolveMutation.mutate({
                          corpusId,
                          snapshotId,
                          id: item.id,
                          action: 'reject',
                        })
                      }
                    >
                      Отклонить
                    </button>
                  </>
                ) : null}
              </li>
            ))}
          </ul>

          <h5>Кластеры внешних лиц</h5>
          <ul>
            {(nilQuery.data?.items ?? []).map((item) => (
              <li key={item.id}>
                {item.label_nfc} · {item.nil_kind}
                {item.speaker_id ? ` · говорящий ${item.speaker_id}` : ''}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {tab === 'multiplex' ? (
        <section aria-label="Многослойный граф">
          <h4>Пять слоёв связей</h4>
          <p>
            <button
              type="button"
              className="vw-btn sm"
              disabled={!snapshotReady || multiplexRunMutation.isPending}
              onClick={() => multiplexRunMutation.mutate()}
            >
              Рассчитать мультиплекс
            </button>
          </p>
          {multiplexRunMutation.isError ? (
            <p className="search-banner error" role="alert">
              {queryErrorText(multiplexRunMutation.error)}
            </p>
          ) : null}
          <p className="ov-note">Слои не сводятся в один балл отношений.</p>
          {LAYER_ORDER.map((layer) => {
            const rows = edgesByLayer[layer.id] ?? []
            const unavailable =
              (layer.id === 'reaction' || layer.id === 'stance') && rows.length === 0
            return (
              <section key={layer.id} aria-label={layer.label}>
                <h5>
                  {layer.label}{' '}
                  {unavailable ? <span className="ov-note">недоступно</span> : null}
                </h5>
                {unavailable ? (
                  <p className="ov-note">
                    Для этого слоя нет данных. Пустой слой показан как отсутствие, не как ноль.
                    Слабые намёки граф не подписывают.
                  </p>
                ) : null}
                <ul>
                  {rows.map((edge) => {
                    const sign = hardSignLabel(edge)
                    return (
                      <li key={edge.id}>
                        {edge.src_id} → {edge.dst_id} · событий {edge.n_events} · дней {edge.n_days}
                        {sign ? ` · ${sign}` : ''}
                        {edge.layer === 'stance' && edge.sign_basis && edge.sign_basis !== 'hard'
                          ? ' · слабый намёк не подписывает слой'
                          : ''}
                      </li>
                    )
                  })}
                </ul>
              </section>
            )
          })}
          <h5>Датированные сигнатуры положения</h5>
          <ul>
            {(signaturesQuery.data?.items ?? []).map((row) => (
              <li key={row.id}>
                {row.participant_id} · {SIGNATURE_LABELS[row.signature_key] ?? row.signature_key}:{' '}
                {row.value ?? '—'} · {row.state}
                {row.days != null ? ` · снимок, ${row.days} дн.` : ''}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {tab === 'culture' ? (
        <section aria-label="Культура и нормы">
          <h4>Родословные фраз</h4>
          <p>
            <button
              type="button"
              className="vw-btn sm"
              disabled={!snapshotReady || cultureRunMutation.isPending}
              onClick={() => cultureRunMutation.mutate()}
            >
              Рассчитать культуру и нормы
            </button>
          </p>
          {cultureRunMutation.isError ? (
            <p className="search-banner error" role="alert">
              {queryErrorText(cultureRunMutation.error)}
            </p>
          ) : null}
          <ul>
            {(lineagesQuery.data?.items ?? []).map((item) => (
              <li key={item.id}>
                {item.phrase_key} · {LIFECYCLE_LABELS[item.state_lifecycle] ?? item.state_lifecycle}
                {item.origin_participant_id
                  ? ` · происхождение ${item.origin_participant_id}`
                  : ' · происхождение скрыто или неизвестно'}
                {item.origin_message_id ? (
                  <CultureCitationButton
                    label={`${item.origin_message_id}${
                      item.origin_revision_id ? ` / ${item.origin_revision_id}` : ''
                    }`}
                    link={{
                      corpusId,
                      snapshotId,
                      messageId: item.origin_message_id,
                      revisionId: item.origin_revision_id ?? undefined,
                      startCodepoint: item.origin_span_start ?? undefined,
                      endCodepoint: item.origin_span_end ?? undefined,
                    }}
                    onOpenSourceAnchor={onOpenSourceAnchor}
                  />
                ) : null}
              </li>
            ))}
          </ul>
          <h5>Моменты лора</h5>
          <ul>
            {(loreQuery.data?.items ?? []).map((item) => (
              <li key={item.id}>
                оценка {item.lore_score} · возвратов {item.backref_count} · {item.state}
                <CultureCitationButton
                  label={`${item.message_id} / ${item.revision_id}`}
                  link={{
                    corpusId,
                    snapshotId,
                    messageId: item.message_id,
                    revisionId: item.revision_id,
                  }}
                  onOpenSourceAnchor={onOpenSourceAnchor}
                />
              </li>
            ))}
          </ul>
          <h5>События норм и описательный ITS</h5>
          <ul>
            {(itsQuery.data?.items ?? []).map((item) => (
              <li key={item.id}>
                <p>{item.wording}</p>
                <p className="ov-note">описательная динамика, без причинных выводов</p>
                {item.its ? (
                  <>
                    <p>
                      β1 {formatMaybe(item.its.beta_pre_slope)} · β2 {formatMaybe(item.its.beta_level)}{' '}
                      (90% ДИ {formatMaybe(item.its.low)}–{formatMaybe(item.its.high)}) · β3{' '}
                      {formatMaybe(item.its.beta_slope)} (90% ДИ {formatMaybe(item.its.low_slope)}–
                      {formatMaybe(item.its.high_slope)}) · плацебо p={formatMaybe(item.its.placebo_p)}
                    </p>
                    <p>
                      Kitagawa внутри страт {formatMaybe(item.its.kitagawa_within)} · смесь{' '}
                      {formatMaybe(item.its.kitagawa_mix)} · Manski {formatMaybe(item.its.manski_low)}–
                      {formatMaybe(item.its.manski_high)} · пропуски {formatMaybe(item.its.missingness)}
                    </p>
                  </>
                ) : (
                  <p className="ov-note">ITS для этого события ещё не посчитан.</p>
                )}
                <p className="ov-note">
                  Конкурирующие объяснения: {(item.competing_explanations ?? []).join(', ')}
                </p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </section>
  )
}
