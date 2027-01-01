import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { fetchCorpusParticipants, fetchCorpusSnapshots } from '../api/client'
import {
  deleteLabDerived,
  fetchLabCardEvidence,
  getLabE1Clinical,
  getLabE2Cognitive,
  getLabE3Sensitivity,
  getLabE4Rankings,
  getLabFrontierArchetypes,
  getLabFrontierBt,
  getLabFrontierCsd,
  getLabFrontierSignedBalance,
  getLabSettings,
  LAB_ARCHETYPE_KEYS,
  LAB_CONSENT_TEXT_VERSION,
  LAB_SUBMODULE_FLAGS,
  runLabFrontier,
  runLabWave4,
  updateLabSettings,
  mapLabErrorRu,
  type LabEvidenceAnchor,
  type LabRankingItem,
  type LabSettingsRead,
  type LabSubmoduleFlag,
} from '../api/labClient'
import type { SourceDeepLink } from '../sourceLinkState'
import {
  MethodEmpty,
  MethodError,
  MethodLoading,
  MethodPage,
  MethodSection,
  MethodTable,
  NotAvailable,
  RunButton,
} from './ui/MethodFrame'
import { numRu } from './ui/methodLabels'

const LABEL = 'Экспериментальная лаборатория'

const CONSENT_BOXES = [
  {
    key: 'signals',
    field: 'consent_box_signals_not_diagnoses' as const,
    text: 'Это экспериментальные языковые и поведенческие сигналы, не диагнозы, не IQ, не оценка характера и не рейтинг человеческой ценности.',
  },
  {
    key: 'competing',
    field: 'consent_box_competing_explanations' as const,
    text: 'На каждой карточке всегда будут конкурирующие неклинические объяснения.',
  },
  {
    key: 'erasable',
    field: 'consent_box_default_off_and_erasable' as const,
    text: 'Лаборатория выключена по умолчанию. Я могу выключить её и удалить производные строки.',
  },
  {
    key: 'isolated',
    field: 'consent_box_isolated_from_portraits' as const,
    text: 'Результаты не попадают в обычные портреты, перепись тона и MCP.',
  },
] as const

const SUBMODULE_LABELS: Record<LabSubmoduleFlag, string> = {
  clinical_signals: 'E1 Языковые сигналы',
  cognitive_complexity: 'E2 Аргументативная сложность',
  sensitivity_triggers: 'E3 Чувствительность и триггеры',
  comparative_rankings: 'E4 Сравнительные таблицы',
  csd_patterns: 'Ранние сдвиги (CSD)',
  bradley_terry: 'Отклик в диалоге (Брэдли–Терри)',
  cutler_breiman: 'Мягкие смеси углов архива',
  signed_balance: 'Знаковый баланс треугольников',
}

const ARCHETYPE_LABELS: Record<(typeof LAB_ARCHETYPE_KEYS)[number], string> = {
  bridge_broker: 'Связующий посредник',
  catalyst_seeder: 'Запускающий тему',
  peacemaker_repairer: 'Восстанавливающий разговор',
  deep_explainer: 'Развёрнутое объяснение',
  lexical_innovator: 'Новые формулировки',
  consistency_anchor: 'Устойчивый якорь',
  humor_spark: 'Искра юмора',
  constructive_challenger: 'Конструктивный спор',
}

const E1_PPV =
  'положительная прогностическая ценность неизвестна; базовую частоту в этом чате мы не знаем'
const E1_COMPETING = [
  'рабочая нагрузка или экзамен / дедлайн',
  'смена часового пояса или поездка',
  'ссора или конфликтная нить',
  'болезнь',
  'шутка / ролевая игра / цитата',
  'новый телефон или привычка набора',
  'событие всего чата',
]
const E2_CONSTRUCT =
  'Измеряется наблюдаемая текстовая и аргументативная сложность в этом чате, не клинический IQ и не g-фактор.'
const E2_COMPETING = [
  'объём текста и длина реплик',
  'образование и привычный регистр',
  'тема разговора',
  'усталость или спешка',
  'шутка / короткий бантер',
]
const CSD_HELMICH =
  'ранние предупреждающие сигналы в психопатологии не готовы к клиническому использованию (Helmich 2024); это экспериментальный паттерн ряда, не оценка состояния'
const BT_CAVEAT =
  'Это доска ответного подхвата реплик в этом архиве, не власть, не влияние и не оценка человека.'
const AA_CAVEAT = 'Это мягкая смесь углов этого архива, не тип личности и не ярлык характера.'
const BALANCE_CAVEAT =
  'Баланс считается только по проверенным жёстким знакам переписи. Слабые речевые намёки в треугольники не входят.'
const BALANCE_L5_NOTE =
  'В слой L5 входят только проверенные знаки переписи Q3. Непроверенные речевые намёки туда не попадают.'
const E4_ROLE = 'Это роль в этом архиве, не оценка человека.'

type TabId = LabSubmoduleFlag

function mappedLabError(error: Error | null): Error | null {
  if (!error) return null
  return new Error(mapLabErrorRu(error))
}

function stateRu(state: string): string {
  if (state === 'unavailable') return 'недоступно'
  if (state === 'shown') return 'показано'
  if (state === 'unstable') return 'неустойчиво'
  if (state === 'insufficient') return 'мало данных'
  if (state === 'chat_event') return 'событие чата'
  return state
}

function UnavailableBadge({ state }: { state: string }) {
  if (state !== 'unavailable') return <span className="vw-chip">{stateRu(state)}</span>
  return (
    <span className="vw-chip warn" role="status">
      недоступно
    </span>
  )
}

function competingLines(value: Record<string, unknown> | unknown[] | null | undefined): string[] {
  if (!value) return []
  if (Array.isArray(value)) return value.map((item) => String(item))
  const explanations = value.explanations
  if (Array.isArray(explanations)) return explanations.map((item) => String(item))
  return []
}

function ranksOverlap(left: LabRankingItem, right: LabRankingItem): boolean {
  if (
    left.rank_ci_low == null ||
    left.rank_ci_high == null ||
    right.rank_ci_low == null ||
    right.rank_ci_high == null
  ) {
    return false
  }
  return left.rank_ci_low <= right.rank_ci_high && right.rank_ci_low <= left.rank_ci_high
}

function weightText(
  weight: Record<string, unknown>,
  corners: Array<{ archetype_index: number; label_ru: string }>,
): string {
  const index = typeof weight.archetype_index === 'number' ? weight.archetype_index : null
  const joined = index == null ? undefined : corners.find((corner) => corner.archetype_index === index)
  const label =
    typeof weight.label_ru === 'string' && weight.label_ru
      ? weight.label_ru
      : joined?.label_ru
        ? joined.label_ru
        : index != null
          ? `угол ${index}`
          : 'угол'
  const value = typeof weight.weight === 'number' ? numRu(weight.weight) : '—'
  return `${label}: ${value}`
}

function chatWideJointRise(evidence: Record<string, unknown> | unknown[] | null | undefined): boolean | null {
  if (!evidence || Array.isArray(evidence)) return null
  if (typeof evidence.chat_wide_joint_rise === 'boolean') return evidence.chat_wide_joint_rise
  return null
}

function RevealNumbers({ revealed, onReveal }: { revealed: boolean; onReveal: () => void }) {
  if (revealed) return null
  return (
    <p>
      Числовые оценки скрыты, пока не будет явного клика. Сначала видны оговорки и конкурирующие
      объяснения.
      <button type="button" className="vw-btn" onClick={onReveal}>
        Показать число
      </button>
    </p>
  )
}

function sliceByCodepointsAsUtf16(text: string, start: number, end: number): string {
  const points = Array.from(text)
  const from = Math.max(0, start)
  const to = Math.max(from, end)
  return points.slice(from, to).join('')
}

function forcingMetricRu(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'нет данных'
  return numRu(value)
}

function HighlightedLabExcerpt({ anchor }: { anchor: LabEvidenceAnchor }) {
  const text = anchor.text ?? ''
  if (!text) {
    return <p className="ov-note">Текст закреплённого фрагмента недоступен.</p>
  }
  const cpLen = Array.from(text).length
  const start = anchor.span_start
  const end = anchor.span_end
  const boundsOk =
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    start < end &&
    end <= cpLen
  if (!boundsOk) {
    return (
      <p>
        {text}{' '}
        <span className="ov-note">границы фрагмента вне текста</span>
      </p>
    )
  }
  const before = sliceByCodepointsAsUtf16(text, 0, start)
  const span = sliceByCodepointsAsUtf16(text, start, end)
  const after = sliceByCodepointsAsUtf16(text, end, cpLen)
  return (
    <p>
      {before}
      <mark>{span}</mark>
      {after}
    </p>
  )
}

function LabCardForcing({
  corpusId,
  snapshotId,
  cardId,
  splitHalfStability,
  entropyNorm,
  onOpenSourceAnchor,
}: {
  corpusId: string
  snapshotId: string
  cardId: string | null
  splitHalfStability?: number | null
  entropyNorm?: number | null
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  const [open, setOpen] = useState(false)
  const evidenceQuery = useQuery({
    queryKey: ['experimental-lab', corpusId, 'evidence', snapshotId, cardId],
    queryFn: ({ signal }) => fetchLabCardEvidence(corpusId, cardId as string, snapshotId, signal),
    enabled: open && Boolean(cardId && snapshotId),
    retry: false,
  })
  const canOpenSource = Boolean(onOpenSourceAnchor)

  return (
    <div className="lab-forcing">
      <p>Устойчивость по половинам: {forcingMetricRu(splitHalfStability)}</p>
      <p>Нормированная энтропия: {forcingMetricRu(entropyNorm)}</p>
      {cardId ? (
        <p>
          <button
            type="button"
            className="vw-btn sm"
            onClick={() => setOpen(true)}
            disabled={evidenceQuery.isFetching}
          >
            Показать первоисточник
          </button>
        </p>
      ) : (
        <p className="ov-note">У этой карточки нет идентификатора для загрузки первоисточника.</p>
      )}
      {evidenceQuery.isError ? (
        <p className="search-banner error" role="alert">
          {mapLabErrorRu(evidenceQuery.error)}
        </p>
      ) : null}
      {evidenceQuery.data ? (
        evidenceQuery.data.items.length === 0 ? (
          <p className="ov-note">Закреплённых фрагментов для этой карточки нет.</p>
        ) : (
          <ul>
            {evidenceQuery.data.items.map((anchor, index) => (
              <li key={`${anchor.message_id}:${anchor.revision_id}:${index}`}>
                <HighlightedLabExcerpt anchor={anchor} />
                <button
                  type="button"
                  className="ov-link"
                  disabled={!canOpenSource}
                  title={
                    canOpenSource
                      ? undefined
                      : 'Открыть первоисточник сейчас нельзя: переход к источнику в этом окне не подключён.'
                  }
                  onClick={() =>
                    onOpenSourceAnchor?.({
                      corpusId,
                      snapshotId,
                      messageId: anchor.message_id,
                      revisionId: anchor.revision_id,
                      startCodepoint: anchor.span_start,
                      endCodepoint: anchor.span_end,
                    })
                  }
                >
                  Открыть в контексте
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  )
}

function LabForcingList({
  corpusId,
  snapshotId,
  items,
  onOpenSourceAnchor,
}: {
  corpusId: string
  snapshotId: string
  items: Array<{
    id: string | null
    split_half_stability?: number | null
    entropy_norm?: number | null
  }>
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  if (items.length === 0) return null
  return (
    <>
      {items.map((item, index) => (
        <LabCardForcing
          key={item.id ?? `forcing-${index}`}
          corpusId={corpusId}
          snapshotId={snapshotId}
          cardId={item.id}
          splitHalfStability={item.split_half_stability}
          entropyNorm={item.entropy_norm}
          onOpenSourceAnchor={onOpenSourceAnchor}
        />
      ))}
    </>
  )
}

export function ExperimentalLabWorkbench({
  corpusId,
  snapshotId,
  onOpenSourceAnchor,
}: {
  corpusId: string
  snapshotId?: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  const settingsQuery = useQuery({
    queryKey: ['experimental-lab-settings', corpusId],
    queryFn: ({ signal }) => getLabSettings(corpusId, signal),
    retry: false,
  })

  if (settingsQuery.error && !settingsQuery.data) {
    return (
      <MethodEmpty
        label={LABEL}
        title="Лаборатория недоступна"
        text="Статус экспериментальной лаборатории не прочитан. Аналитические панели не открываются."
        kind="experiments"
        caption="Сначала нужен ответ GET /settings."
        action={null}
      >
        <MethodError error={mappedLabError(settingsQuery.error)} />
      </MethodEmpty>
    )
  }
  if (!settingsQuery.data) {
    return <MethodLoading label={LABEL}>Читаем статус лаборатории…</MethodLoading>
  }
  if (!settingsQuery.data.lab_enabled) {
    return <LabConsentScreen corpusId={corpusId} />
  }
  return (
    <LabEnabledWorkbench
      key={corpusId}
      corpusId={corpusId}
      snapshotId={snapshotId}
      settings={settingsQuery.data}
      onOpenSourceAnchor={onOpenSourceAnchor}
    />
  )
}

function LabConsentScreen({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const [boxes, setBoxes] = useState([false, false, false, false])
  const allTicked = boxes.every(Boolean)
  const enable = useMutation({
    mutationFn: () =>
      updateLabSettings(corpusId, {
        lab_enabled: true,
        consent_box_signals_not_diagnoses: true,
        consent_box_competing_explanations: true,
        consent_box_default_off_and_erasable: true,
        consent_box_isolated_from_portraits: true,
        consent_boxes: [true, true, true, true],
        consent_text_version: LAB_CONSENT_TEXT_VERSION,
        consented_at: new Date().toISOString(),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['experimental-lab-settings', corpusId] }),
  })

  return (
    <MethodPage
      label={LABEL}
      title="Экспериментальная лаборатория"
      lead="Лаборатория выключена по умолчанию. Пока нет явного согласия, аналитические панели не показываются и запросы к E1–E4 и Wave 6 не отправляются."
    >
      <MethodSection title="Согласие перед включением">
        <p>
          Это локальный экспериментальный стол. Он не ставит диагнозы, не считает IQ и не выдаёт
          оценку риска. Каждое наблюдение сопровождается конкурирующими объяснениями.
        </p>
        <ul className="mt-consent">
          {CONSENT_BOXES.map((box, index) => (
            <li key={box.key}>
              <label>
                <input
                  type="checkbox"
                  checked={boxes[index]}
                  onChange={(event) => {
                    const next = [...boxes]
                    next[index] = event.target.checked
                    setBoxes(next)
                  }}
                />{' '}
                {box.text}
              </label>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="vw-btn primary"
          disabled={!allTicked || enable.isPending}
          onClick={() => enable.mutate()}
        >
          {enable.isPending ? 'Включаем…' : 'Включить лабораторию'}
        </button>
        <MethodError error={mappedLabError(enable.error)} />
      </MethodSection>
    </MethodPage>
  )
}

function LabEnabledWorkbench({
  corpusId,
  snapshotId: snapshotIdProp,
  settings,
  onOpenSourceAnchor,
}: {
  corpusId: string
  snapshotId?: string
  settings: LabSettingsRead
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  const client = useQueryClient()
  const mountedRef = useRef(true)
  const activeCorpusRef = useRef(corpusId)
  const [tab, setTab] = useState<TabId>('clinical_signals')
  const [participantId, setParticipantId] = useState('')
  const [numbersRevealed, setNumbersRevealed] = useState(false)
  const [archetypeKey, setArchetypeKey] = useState<(typeof LAB_ARCHETYPE_KEYS)[number]>(
    LAB_ARCHETYPE_KEYS[0],
  )

  useEffect(() => {
    mountedRef.current = true
    activeCorpusRef.current = corpusId
    return () => {
      mountedRef.current = false
    }
  }, [corpusId])

  const snapshotsQuery = useQuery({
    queryKey: ['corpus-snapshots', corpusId],
    queryFn: ({ signal }) => fetchCorpusSnapshots(corpusId, signal),
    enabled: Boolean(corpusId),
    retry: false,
  })
  const resolvedSnapshotId =
    snapshotIdProp ||
    snapshotsQuery.data?.find((item) => item.is_latest)?.id ||
    snapshotsQuery.data?.[0]?.id ||
    ''

  useEffect(() => {
    setParticipantId('')
    setNumbersRevealed(false)
  }, [corpusId, resolvedSnapshotId])

  const rosterQuery = useQuery({
    queryKey: ['corpus-participants', corpusId, resolvedSnapshotId],
    queryFn: ({ signal }) => fetchCorpusParticipants(corpusId, resolvedSnapshotId, signal),
    enabled: Boolean(corpusId && resolvedSnapshotId),
    retry: false,
  })
  const people = rosterQuery.data?.participants ?? []
  const selectedParticipantId = participantId || people[0]?.id || ''
  const nameOf = (id: string) =>
    people.find((item) => item.id === id)?.display_name ?? `Участник без имени (${id.slice(0, 6)})`

  const enabledTabs = LAB_SUBMODULE_FLAGS.filter((flag) => settings[flag])
  const activeTab = enabledTabs.includes(tab) ? tab : (enabledTabs[0] ?? tab)

  useEffect(() => {
    setNumbersRevealed(false)
  }, [activeTab, selectedParticipantId, archetypeKey])

  const invalidateLab = () => {
    if (!mountedRef.current || activeCorpusRef.current !== corpusId) return
    void client.invalidateQueries({ queryKey: ['experimental-lab-settings', corpusId] })
    void client.invalidateQueries({ queryKey: ['experimental-lab', corpusId] })
  }

  const toggle = useMutation({
    mutationFn: (payload: { flag: LabSubmoduleFlag; value: boolean }) =>
      updateLabSettings(corpusId, { [payload.flag]: payload.value }),
    onSuccess: invalidateLab,
  })
  const disable = useMutation({
    mutationFn: () => updateLabSettings(corpusId, { lab_enabled: false }),
    onSuccess: async (nextSettings) => {
      if (!mountedRef.current || activeCorpusRef.current !== corpusId) return
      client.setQueryData(['experimental-lab-settings', corpusId], nextSettings)
      await client.cancelQueries({ queryKey: ['experimental-lab', corpusId] })
      client.removeQueries({ queryKey: ['experimental-lab', corpusId], type: 'inactive' })
    },
  })
  const wave4 = useMutation({
    mutationFn: () => runLabWave4(corpusId, { snapshot_id: resolvedSnapshotId }),
    onSuccess: invalidateLab,
  })
  const frontier = useMutation({
    mutationFn: () => runLabFrontier(corpusId, { snapshot_id: resolvedSnapshotId }),
    onSuccess: invalidateLab,
  })
  const wipe = useMutation({
    mutationFn: () => deleteLabDerived(corpusId, resolvedSnapshotId),
    onSuccess: invalidateLab,
  })

  const e1 = useQuery({
    queryKey: ['experimental-lab', corpusId, 'e1', resolvedSnapshotId, selectedParticipantId],
    queryFn: ({ signal }) =>
      getLabE1Clinical(corpusId, resolvedSnapshotId, selectedParticipantId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.clinical_signals &&
      activeTab === 'clinical_signals' &&
      Boolean(resolvedSnapshotId && selectedParticipantId),
    retry: false,
  })
  const e2 = useQuery({
    queryKey: ['experimental-lab', corpusId, 'e2', resolvedSnapshotId, selectedParticipantId],
    queryFn: ({ signal }) =>
      getLabE2Cognitive(corpusId, resolvedSnapshotId, selectedParticipantId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.cognitive_complexity &&
      activeTab === 'cognitive_complexity' &&
      Boolean(resolvedSnapshotId && selectedParticipantId),
    retry: false,
  })
  const e3 = useQuery({
    queryKey: ['experimental-lab', corpusId, 'e3', resolvedSnapshotId, selectedParticipantId],
    queryFn: ({ signal }) =>
      getLabE3Sensitivity(corpusId, resolvedSnapshotId, selectedParticipantId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.sensitivity_triggers &&
      activeTab === 'sensitivity_triggers' &&
      Boolean(resolvedSnapshotId && selectedParticipantId),
    retry: false,
  })
  const e4 = useQuery({
    queryKey: ['experimental-lab', corpusId, 'e4', resolvedSnapshotId, archetypeKey],
    queryFn: ({ signal }) => getLabE4Rankings(corpusId, resolvedSnapshotId, archetypeKey, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.comparative_rankings &&
      activeTab === 'comparative_rankings' &&
      Boolean(resolvedSnapshotId),
    retry: false,
  })
  const csd = useQuery({
    queryKey: ['experimental-lab', corpusId, 'csd', resolvedSnapshotId, selectedParticipantId],
    queryFn: ({ signal }) =>
      getLabFrontierCsd(corpusId, resolvedSnapshotId, selectedParticipantId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.csd_patterns &&
      activeTab === 'csd_patterns' &&
      Boolean(resolvedSnapshotId && selectedParticipantId),
    retry: false,
  })
  const bt = useQuery({
    queryKey: ['experimental-lab', corpusId, 'bt', resolvedSnapshotId],
    queryFn: ({ signal }) => getLabFrontierBt(corpusId, resolvedSnapshotId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.bradley_terry &&
      activeTab === 'bradley_terry' &&
      Boolean(resolvedSnapshotId),
    retry: false,
  })
  const archetypes = useQuery({
    queryKey: ['experimental-lab', corpusId, 'aa', resolvedSnapshotId],
    queryFn: ({ signal }) => getLabFrontierArchetypes(corpusId, resolvedSnapshotId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.cutler_breiman &&
      activeTab === 'cutler_breiman' &&
      Boolean(resolvedSnapshotId),
    retry: false,
  })
  const balance = useQuery({
    queryKey: ['experimental-lab', corpusId, 'balance', resolvedSnapshotId],
    queryFn: ({ signal }) => getLabFrontierSignedBalance(corpusId, resolvedSnapshotId, signal),
    enabled:
      Boolean(settings?.lab_enabled) &&
      settings.signed_balance &&
      activeTab === 'signed_balance' &&
      Boolean(resolvedSnapshotId),
    retry: false,
  })

  const overlapNotes: string[] = []
  const rankingItems = e4.data?.items ?? []
  for (let i = 0; i < rankingItems.length; i += 1) {
    for (let j = i + 1; j < rankingItems.length; j += 1) {
      if (ranksOverlap(rankingItems[i], rankingItems[j])) {
        overlapNotes.push(
          `${nameOf(rankingItems[i].participant_id)} и ${nameOf(rankingItems[j].participant_id)}: интервалы рангов пересекаются, точное место не называется.`,
        )
      }
    }
  }

  const busy =
    toggle.isPending || disable.isPending || wave4.isPending || frontier.isPending || wipe.isPending
  const missingSnapshot = !resolvedSnapshotId

  return (
    <MethodPage
      label={LABEL}
      title="Экспериментальная лаборатория"
      lead="Включённый экспериментальный стол. Результаты предварительные, не попадают в портреты и не являются диагнозом."
      action={
        <button
          type="button"
          className="vw-btn"
          disabled={busy}
          onClick={() => disable.mutate()}
        >
          Выключить лабораторию
        </button>
      }
    >
      <MethodError
        error={mappedLabError(
          toggle.error ?? disable.error ?? wave4.error ?? frontier.error ?? wipe.error,
        )}
      />
      <MethodSection title="Подмодули">
        <div className="mt-toggles">
          {LAB_SUBMODULE_FLAGS.map((flag) => (
            <label key={flag}>
              <input
                type="checkbox"
                role="switch"
                checked={settings[flag]}
                disabled={busy}
                onChange={(event) => toggle.mutate({ flag, value: event.target.checked })}
              />{' '}
              {SUBMODULE_LABELS[flag]}
            </label>
          ))}
        </div>
        <div className="mt-actions">
          <RunButton
            pending={wave4.isPending}
            blocked={busy || missingSnapshot}
            onRun={() => wave4.mutate()}
          >
            Запустить Wave 4 (E1–E4)
          </RunButton>
          <RunButton
            pending={frontier.isPending}
            blocked={busy || missingSnapshot}
            onRun={() => frontier.mutate()}
          >
            Запустить фронтир лаборатории
          </RunButton>
          <button
            type="button"
            className="vw-btn"
            disabled={busy || missingSnapshot}
            onClick={() => wipe.mutate()}
          >
            Удалить производные данные лаборатории
          </button>
        </div>
        {missingSnapshot ? (
          <p>Снимок корпуса ещё не выбран: расчёт и удаление производных строк ждут snapshot_id.</p>
        ) : null}
      </MethodSection>

      {people.length ? (
        <MethodSection title="Участник для личных рядов">
          <label>
            <span>Участник</span>{' '}
            <select
              id={`lab-participant-${corpusId}`}
              value={selectedParticipantId}
              onChange={(event) => setParticipantId(event.target.value)}
            >
              {people.map((person) => (
                <option key={person.id} value={person.id}>
                  {person.display_name}
                </option>
              ))}
            </select>
          </label>
        </MethodSection>
      ) : null}

      {enabledTabs.length ? (
        <div className="mt-tabs" role="tablist" aria-label="Подмодули лаборатории">
          {enabledTabs.map((flag) => (
            <button
              key={flag}
              type="button"
              role="tab"
              aria-selected={activeTab === flag}
              className={`vw-btn${activeTab === flag ? ' primary' : ''}`}
              onClick={() => setTab(flag)}
            >
              {SUBMODULE_LABELS[flag]}
            </button>
          ))}
        </div>
      ) : (
        <NotAvailable title="Все подмодули выключены">
          Включите нужный переключатель. Пока он выключен, соответствующий маршрут не вызывается.
        </NotAvailable>
      )}

      {activeTab === 'clinical_signals' && settings.clinical_signals ? (
        <MethodSection title="E1 Языковые сигналы">
          <p>{E1_PPV}.</p>
          <p>Сдвиг считается относительно собственной более ранней базы этого участника. Это не диагноз.</p>
          <p>Конкурирующие неклинические объяснения: {E1_COMPETING.join('; ')}.</p>
          {e1.isLoading ? <p>Читаем окна E1…</p> : null}
          {e1.error ? (
            <NotAvailable title="E1 ещё не посчитан">{mapLabErrorRu(e1.error)}</NotAvailable>
          ) : null}
          {(e1.data?.items ?? []).map((item) => {
            const lines = competingLines(item.competing)
            return lines.length ? (
              <p key={`c-${item.id ?? item.signal_key}`}>На карточке: {lines.join('; ')}.</p>
            ) : null
          })}
          {(e1.data?.items ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (e1.data?.items ?? []).length ? (
            <MethodTable
              head={['Сигнал', 'Окно', 'База', 'Окно, медиана', 'Интервал 90%', 'Состояние']}
              numeric={[2, 3, 4]}
              rows={(e1.data?.items ?? []).map((item) => ({
                key: item.id ?? `${item.signal_key}:${item.window_start_day}`,
                cells: [
                  item.signal_key,
                  `${item.window_start_day ?? '—'}–${item.window_end_day ?? '—'}`,
                  numRu(item.baseline_median),
                  numRu(item.window_median),
                  `${numRu(item.boot_low)}–${numRu(item.boot_high)}`,
                  <UnavailableBadge key="st" state={item.state} />,
                ],
              }))}
            />
          ) : null}
          {numbersRevealed && (e1.data?.items ?? []).length ? (
            <LabForcingList
              corpusId={corpusId}
              snapshotId={resolvedSnapshotId}
              items={e1.data?.items ?? []}
              onOpenSourceAnchor={onOpenSourceAnchor}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'cognitive_complexity' && settings.cognitive_complexity ? (
        <MethodSection title="E2 Аргументативная сложность">
          <p>{E2_CONSTRUCT}</p>
          <p>Оговорки по объёму и теме: {E2_COMPETING.join('; ')}.</p>
          {e2.isLoading ? <p>Читаем индикаторы E2…</p> : null}
          {e2.error ? (
            <NotAvailable title="E2 ещё не посчитан">{mapLabErrorRu(e2.error)}</NotAvailable>
          ) : null}
          {(e2.data?.items ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (e2.data?.items ?? []).length ? (
            <MethodTable
              head={['Индикатор', 'Регистр', 'Значение', 'Дни', 'Состояние']}
              numeric={[2, 3]}
              rows={(e2.data?.items ?? []).map((item) => ({
                key: item.id ?? `${item.register}:${item.indicator_key}`,
                cells: [
                  item.indicator_key,
                  item.register,
                  numRu(item.value),
                  item.days ?? '—',
                  <UnavailableBadge key="st" state={item.state} />,
                ],
              }))}
            />
          ) : null}
          {numbersRevealed && (e2.data?.items ?? []).length ? (
            <LabForcingList
              corpusId={corpusId}
              snapshotId={resolvedSnapshotId}
              items={e2.data?.items ?? []}
              onOpenSourceAnchor={onOpenSourceAnchor}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'sensitivity_triggers' && settings.sensitivity_triggers ? (
        <MethodSection title="E3 Чувствительность и триггеры">
          <p>
            Это внутриличные сдвиги относительно обычных дней участника, не ярлык. Без фактов тона
            тональные сдвиги остаются недоступными.
          </p>
          {e3.isLoading ? <p>Читаем сдвиги E3…</p> : null}
          {e3.error ? (
            <NotAvailable title="E3 ещё не посчитан">{mapLabErrorRu(e3.error)}</NotAvailable>
          ) : null}
          {(e3.data?.items ?? []).some((item) => item.state === 'unavailable') ? (
            <p>
              <UnavailableBadge state="unavailable" /> часть сдвигов недоступна: нет фактов тона или
              мало дней.
            </p>
          ) : null}
          {(e3.data?.items ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (e3.data?.items ?? []).length ? (
            <MethodTable
              head={['Условие', 'Сдвиг', 'Δ', 'Состояние']}
              numeric={[2]}
              rows={(e3.data?.items ?? []).map((item) => ({
                key: item.id ?? `${item.condition_key}:${item.shift_key}`,
                cells: [
                  `${item.condition_kind}: ${item.condition_key}`,
                  item.shift_key,
                  numRu(item.observed_delta),
                  <UnavailableBadge key="st" state={item.state} />,
                ],
              }))}
            />
          ) : null}
          {numbersRevealed && (e3.data?.items ?? []).length ? (
            <LabForcingList
              corpusId={corpusId}
              snapshotId={resolvedSnapshotId}
              items={e3.data?.items ?? []}
              onOpenSourceAnchor={onOpenSourceAnchor}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'comparative_rankings' && settings.comparative_rankings ? (
        <MethodSection title="E4 Сравнительные таблицы">
          <p>{E4_ROLE}</p>
          <label>
            Роль в архиве{' '}
            <select
              value={archetypeKey}
              onChange={(event) =>
                setArchetypeKey(event.target.value as (typeof LAB_ARCHETYPE_KEYS)[number])
              }
            >
              {LAB_ARCHETYPE_KEYS.map((key) => (
                <option key={key} value={key}>
                  {ARCHETYPE_LABELS[key]}
                </option>
              ))}
            </select>
          </label>
          {e4.isLoading ? <p>Читаем доску E4…</p> : null}
          {e4.error ? (
            <NotAvailable title="E4 ещё не посчитан">{mapLabErrorRu(e4.error)}</NotAvailable>
          ) : null}
          {overlapNotes.map((note) => (
            <p key={note}>{note}</p>
          ))}
          {(e4.data?.items ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (e4.data?.items ?? []).length ? (
            <MethodTable
              head={['Участник', 'Дни', 'SUCRA', 'Интервал ранга 90%', 'Ярус', 'Состояние']}
              numeric={[1, 2]}
              rows={(e4.data?.items ?? []).map((item) => ({
                key: item.id ?? item.participant_id,
                cells: [
                  nameOf(item.participant_id),
                  item.n_days ?? '—',
                  numRu(item.sucra),
                  `${numRu(item.rank_ci_low, 1)}–${numRu(item.rank_ci_high, 1)}`,
                  item.tier ?? '—',
                  <UnavailableBadge key="st" state={item.state} />,
                ],
              }))}
            />
          ) : null}
          {numbersRevealed && (e4.data?.items ?? []).length ? (
            <LabForcingList
              corpusId={corpusId}
              snapshotId={resolvedSnapshotId}
              items={e4.data?.items ?? []}
              onOpenSourceAnchor={onOpenSourceAnchor}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'csd_patterns' && settings.csd_patterns ? (
        <MethodSection title="Ранние сдвиги (CSD)">
          <p>{CSD_HELMICH}.</p>
          <p>{E1_PPV}.</p>
          {csd.isLoading ? <p>Читаем окна ранних сдвигов…</p> : null}
          {csd.error ? (
            <NotAvailable title="Ранние сдвиги ещё не посчитаны">{mapLabErrorRu(csd.error)}</NotAvailable>
          ) : null}
          {(csd.data?.items ?? []).map((item) => {
            const lines = competingLines(item.competing)
            const chatWide = chatWideJointRise(item.evidence)
            return (
              <div key={`csd-ctx-${item.id ?? item.signal_key}`}>
                {lines.length ? (
                  <p>Конкурирующие неклинические объяснения: {lines.join('; ')}.</p>
                ) : null}
                {chatWide === true ? (
                  <p>
                    Совместный рост по всему чату: да. Событие всего чата — это не личный паттерн
                    участника.
                  </p>
                ) : null}
                {chatWide === false ? (
                  <p>Совместный рост по всему чату не отмечен. Это всё равно не диагноз.</p>
                ) : null}
              </div>
            )
          })}
          {(csd.data?.items ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (csd.data?.items ?? []).length ? (
            <MethodTable
              head={['Сигнал', 'Окно', 'Дисперсия базы', 'Дисперсия окна', 'Автокорреляция окна', 'Состояние']}
              numeric={[2, 3, 4]}
              rows={(csd.data?.items ?? []).map((item) => ({
                key: item.id ?? `${item.signal_key}:${item.window_start_day}`,
                cells: [
                  item.signal_key,
                  `${item.window_start_day ?? '—'}–${item.window_end_day ?? '—'}`,
                  numRu(item.var_base),
                  numRu(item.var_window),
                  numRu(item.acf_window),
                  <UnavailableBadge key="st" state={item.state} />,
                ],
              }))}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'bradley_terry' && settings.bradley_terry ? (
        <MethodSection title="Отклик в диалоге (Брэдли–Терри)">
          <p>{BT_CAVEAT}</p>
          {bt.isLoading ? <p>Читаем доску подхвата…</p> : null}
          {bt.error ? (
            <NotAvailable title="Доска подхвата ещё не посчитана">{mapLabErrorRu(bt.error)}</NotAvailable>
          ) : null}
          {(bt.data?.items ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (bt.data?.items ?? []).length ? (
            <MethodTable
              head={['Участник', 'Подхват', 'Интервал ранга', 'Сравнения', 'Состояние']}
              numeric={[1, 3]}
              rows={(bt.data?.items ?? []).map((item) => ({
                key: item.id ?? item.participant_id,
                cells: [
                  nameOf(item.participant_id),
                  numRu(item.pi),
                  `${numRu(item.rank_low, 1)}–${numRu(item.rank_high, 1)}`,
                  item.n_comparisons ?? '—',
                  <UnavailableBadge key="st" state={item.state} />,
                ],
              }))}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'cutler_breiman' && settings.cutler_breiman ? (
        <MethodSection title="Мягкие смеси углов архива">
          <p>{archetypes.data?.caveat ?? AA_CAVEAT}</p>
          {archetypes.isLoading ? <p>Читаем углы архива…</p> : null}
          {archetypes.error ? (
            <NotAvailable title="Смеси углов ещё не посчитаны">{mapLabErrorRu(archetypes.error)}</NotAvailable>
          ) : null}
          {(archetypes.data?.corners ?? []).length ? (
            <ul>
              {(archetypes.data?.corners ?? []).map((corner) => (
                <li key={corner.archetype_index}>
                  {corner.label_ru} <UnavailableBadge state={corner.state} />
                </li>
              ))}
            </ul>
          ) : null}
          {(archetypes.data?.corners ?? []).length || (archetypes.data?.people ?? []).length ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && (archetypes.data?.corners ?? []).length ? (
            <MethodTable
              head={['Угол архива', 'Устойчивость', 'Состояние']}
              numeric={[1]}
              rows={(archetypes.data?.corners ?? []).map((corner) => ({
                key: String(corner.archetype_index),
                cells: [
                  corner.label_ru,
                  numRu(corner.stability),
                  <UnavailableBadge key="st" state={corner.state} />,
                ],
              }))}
            />
          ) : null}
          {numbersRevealed && (archetypes.data?.people ?? []).length ? (
            <MethodTable
              head={['Участник', 'Мягкие веса смеси']}
              rows={(archetypes.data?.people ?? []).map((person) => ({
                key: person.participant_id,
                cells: [
                  nameOf(person.participant_id),
                  person.weights
                    .map((weight) => weightText(weight, archetypes.data?.corners ?? []))
                    .join('; '),
                ],
              }))}
            />
          ) : null}
        </MethodSection>
      ) : null}

      {activeTab === 'signed_balance' && settings.signed_balance ? (
        <MethodSection title="Знаковый баланс треугольников">
          <p>{balance.data?.caveat ?? BALANCE_CAVEAT}</p>
          <p>{BALANCE_L5_NOTE}</p>
          {balance.isLoading ? <p>Читаем треугольники…</p> : null}
          {balance.error ? (
            <NotAvailable title="Знаковый баланс ещё не посчитан">{mapLabErrorRu(balance.error)}</NotAvailable>
          ) : null}
          {balance.data?.state === 'unavailable' ? (
            <p>
              <UnavailableBadge state="unavailable" /> жёстких знаков переписи недостаточно.
            </p>
          ) : null}
          {balance.data ? (
            <RevealNumbers revealed={numbersRevealed} onReveal={() => setNumbersRevealed(true)} />
          ) : null}
          {numbersRevealed && balance.data ? (
            <MethodTable
              head={[
                '+++',
                '++−',
                '+−−',
                '−−−',
                'Доля баланса',
                'Интервал бутстрэпа',
                'p перестановки',
                'Границы Мански',
                'Состояние',
              ]}
              numeric={[0, 1, 2, 3, 4, 6]}
              rows={[
                {
                  key: balance.data.id ?? 'balance',
                  cells: [
                    balance.data.t_ppp ?? '—',
                    balance.data.t_ppm ?? '—',
                    balance.data.t_pmm ?? '—',
                    balance.data.t_mmm ?? '—',
                    numRu(balance.data.balance_rate),
                    `${numRu(balance.data.low)}–${numRu(balance.data.high)}`,
                    numRu(balance.data.null_p),
                    `${numRu(balance.data.manski_low)}–${numRu(balance.data.manski_high)}`,
                    <UnavailableBadge key="st" state={balance.data.state} />,
                  ],
                },
              ]}
            />
          ) : null}
        </MethodSection>
      ) : null}
    </MethodPage>
  )
}
