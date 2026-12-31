import { ArrowRight } from 'lucide-react'
import type { ReactNode } from 'react'

import type { EvidenceStage, Microscope } from '../api/types'
import { MethodTip } from './MethodTip'
import { countRu, shareRu } from './ui/formatRu'
import { Fold } from './ui/MethodFrame'
import { observationOrder, observationRu } from './ui/observationLabels'

type EvidenceChainProps = {
  microscope: Microscope
  onOpenGuide?: () => void
}

type Item = Record<string, unknown>

const MISSING: Record<string, [title: string, note: string]> = {
  L0: ['Источник', 'Реплика не найдена'],
  L1: ['Наблюдения: 0', 'Появятся после базового разбора'],
  L2: ['Измерения: 0', 'Нужны наблюдения'],
  L3: ['Интерпретации: 0', 'Нужны измерения'],
}

const SHARE = 'participation-share'

/** Shares by participant, when that is what the measurement holds. */
function sharesOf(item: Item): Record<string, number> | null {
  return String(item.definition_id).startsWith(SHARE) &&
    item.estimate !== null &&
    typeof item.estimate === 'object'
    ? (item.estimate as Record<string, number>)
    : null
}

function Observed({ items }: { items: Item[] }) {
  const counts = new Map<string, number>()
  for (const item of items) {
    const kind = String(item.kind ?? 'Наблюдение')
    counts.set(kind, (counts.get(kind) ?? 0) + 1)
  }
  const place = ([kind]: [string, number]) => Math.min(observationOrder(kind), counts.size + 99)
  const groups = [...counts].sort((a, b) => place(a) - place(b))
  const line = ([kind, count]: [string, number]) => (
    <p key={kind}>{`${observationRu(kind)}: ${count}`}</p>
  )
  return (
    <>
      {groups.slice(0, 3).map(line)}
      {groups.length > 3 ? (
        <Fold title={`Показать ещё ${countRu(groups.length - 3, 'вид', 'вида', 'видов')}`}>
          {groups.slice(3).map(line)}
        </Fold>
      ) : null}
    </>
  )
}

function Measured({ item, microscope }: { item: Item; microscope: Microscope }) {
  const total = Number(item.sample_size)
  const share = sharesOf(item)?.[microscope.message.sender_id ?? '']
  return (
    <>
      {share !== undefined && total ? (
        <p>
          {microscope.message.sender_name}: {Math.round(share * total)} из{' '}
          {countRu(total, 'реплики', 'реплик', 'реплик')} с установленным автором, {shareRu(share)}
        </p>
      ) : total ? (
        <p>По {countRu(total, 'реплике', 'репликам', 'репликам')}</p>
      ) : null}
      <code>{String(item.definition_id)}</code>
    </>
  )
}

function stageContent(stage: EvidenceStage, microscope: Microscope): [title: string, body: ReactNode] {
  const { items } = stage
  if (stage.level === 'L0') {
    return [
      'Источник',
      items.map((item, index) => (
        <div key={index}>
          <p>Реплика № {String(item.external_id)}</p>
          <code>{String(item.text_hash).slice(0, 12)}…</code>
        </div>
      )),
    ]
  }
  if (stage.level === 'L1') return [`Наблюдения: ${items.length}`, <Observed key="l1" items={items} />]
  if (stage.level === 'L2') {
    return [
      items.length === 1 && String(items[0].definition_id).startsWith(SHARE)
        ? 'Измерение: доля участия'
        : `Измерения: ${items.length}`,
      items.map((item, index) => <Measured key={index} item={item} microscope={microscope} />),
    ]
  }
  // The finding names one leader even when several people wrote equally much.
  const shares = microscope.evidence_chain
    .flatMap((other) => (other.level === 'L2' ? other.items : []))
    .map(sharesOf)
    .find(Boolean)
  const values = Object.values(shares ?? {})
  const leaders = values.filter((value) => value === Math.max(...values)).length
  return [
    items.length === 1 ? 'Интерпретация' : `Интерпретации: ${items.length}`,
    <>
      {items.map((item, index) => (
        <div key={index}>
          <p>{String(item.claim ?? 'Интерпретация не сформирована')}</p>
          {item.warning ? <p>{String(item.warning)}</p> : null}
        </div>
      ))}
      {leaders > 1 ? (
        <p>
          Это ничья: наибольшая доля одинакова у{' '}
          {countRu(leaders, 'участника', 'участников', 'участников')}.
        </p>
      ) : null}
      <p>Предварительно.</p>
    </>,
  ]
}

export function EvidenceChain({ microscope, onOpenGuide }: EvidenceChainProps) {
  return (
    <section className="cs-col" aria-label="Цепочка доказательств">
      <header className="cs-head">
        <h2>
          От реплики к выводу <MethodTip tip="evidenceChain" />
        </h2>
      </header>
      <ol className="cs-chain">
        {['L0', 'L1', 'L2', 'L3'].map((level) => {
          const stage = microscope.evidence_chain.find((item) => item.level === level)
          const known = stage && stage.items.length > 0
          const [title, body] = known
            ? stageContent(stage, microscope)
            : [MISSING[level][0], <p key="missing">{MISSING[level][1]}</p>]
          return (
            <li key={level} className={known ? level.toLowerCase() : 'missing'}>
              <span className="cs-level">{level}</span>
              <div>
                <b>{title}</b>
                {body}
              </div>
            </li>
          )
        })}
      </ol>
      {onOpenGuide ? (
        <button type="button" className="ov-link" onClick={onOpenGuide}>
          <ArrowRight aria-hidden="true" size={15} />
          Как читать цепочку
        </button>
      ) : null}
      <div className="cs-cases">
        <Cases
          title="Похожие случаи"
          items={microscope.supporting_cases}
          empty="Других реплик с такими же метками нет."
        />
        <Cases
          title="Трудные контрпримеры"
          items={microscope.counterexamples}
          empty="Для этой задачи их ещё не размечали. Без них нельзя судить, где правило ошибается."
        />
      </div>
    </section>
  )
}

function Cases({ title, items, empty }: { title: string; items: Item[]; empty: string }) {
  return (
    <section>
      <h3>
        {title}: {items.length}
      </h3>
      {items.length ? (
        <ul>
          {items.slice(0, 5).map((item, index) => (
            <li key={String(item.annotation_id ?? index)}>
              <span title={String(item.text ?? '')}>{String(item.text ?? '')}</span>
              <small>{Number(item.confidence ?? 0).toFixed(2).replace('.', ',')}</small>
            </li>
          ))}
        </ul>
      ) : (
        <p className="ov-note">{empty}</p>
      )}
    </section>
  )
}
