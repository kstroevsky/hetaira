import { ArrowRight } from 'lucide-react'
import { useState } from 'react'

import type { EvidenceStage, Microscope } from '../api/types'
import { MethodTip } from './MethodTip'

type EvidenceChainProps = {
  microscope: Microscope
  onOpenGuide?: () => void
}

function itemText(stage: EvidenceStage, item: Record<string, unknown>): string {
  if (stage.level === 'L0') {
    return `Реплика № ${String(item.external_id)} · ${String(item.text_hash).slice(0, 10)}…`
  }
  if (stage.level === 'L1') {
    const value = item.value as Record<string, unknown> | undefined
    return String(value?.label ?? value?.text ?? item.kind ?? 'Наблюдение')
  }
  if (stage.level === 'L2') {
    return `${String(item.definition_id)} · n=${String(item.sample_size ?? '—')}`
  }
  return String(item.claim ?? 'Интерпретация не сформирована')
}

function itemKey(stage: EvidenceStage, item: Record<string, unknown>): string {
  const value = item.value as Record<string, unknown> | undefined
  return [
    stage.level,
    item.message_id,
    item.external_id,
    item.definition_id,
    item.claim,
    item.kind,
    value?.label,
    value?.text,
  ]
    .filter(Boolean)
    .join(':')
}

export function EvidenceChain({ microscope, onOpenGuide }: EvidenceChainProps) {
  const [expandedLevels, setExpandedLevels] = useState<Set<string>>(() => new Set())
  const toggleLevel = (lvl: string) => {
    setExpandedLevels((prev) => {
      const next = new Set(prev)
      if (next.has(lvl)) next.delete(lvl)
      else next.add(lvl)
      return next
    })
  }

  return (
    <aside className="evidence-pane hx-evidence-editorial" aria-label="Цепочка доказательств">
      <div className="pane-heading hx-evidence-head">
        <h2 className="method-heading">
          Цепочка доказательств <MethodTip tip="evidenceChain" />
        </h2>
      </div>
      <ol className="hx-chain-rail">
        {microscope.evidence_chain.map((stage, index) => {
          const isOpen = expandedLevels.has(stage.level)
          const visibleItems = isOpen ? stage.items : stage.items.slice(0, 3)
          return (
            <li className={`hx-chain-step lv-${index}`} key={stage.level}>
              <span className={`hx-lv-badge lv-${index}`}>{stage.level}</span>
              <div className="hx-chain-body">
                <div className="hx-chain-title">
                  <strong>{stage.title}</strong>
                  {stage.items.length > 1 ? <span>{stage.items.length}</span> : null}
                </div>
                {/* Two observations may share a kind and a label, so the place in the list tells them apart */}
                {visibleItems.map((item, place) => (
                  <p className="hx-chain-item" key={`${itemKey(stage, item)}:${place}`}>
                    {itemText(stage, item)}
                  </p>
                ))}
                {stage.items.length > 3 ? (
                  <button
                    type="button"
                    className="hx-chain-more"
                    onClick={() => toggleLevel(stage.level)}
                  >
                    {isOpen ? 'Свернуть' : `Показать ещё ${stage.items.length - 3}`}
                  </button>
                ) : null}
              </div>
            </li>
          )
        })}
      </ol>

      {onOpenGuide ? (
        <button type="button" className="hx-kit-link" onClick={onOpenGuide}>
          <ArrowRight aria-hidden="true" size={14} /> Как читать цепочку
        </button>
      ) : null}

      <CaseList
        title={`Похожие случаи: ${microscope.supporting_cases.length}`}
        items={microscope.supporting_cases}
        tone="support"
      />
      <CaseList
        title={`Трудные контрпримеры: ${microscope.counterexamples.length}`}
        items={microscope.counterexamples}
        tone="counter"
      />
      <p className="hx-cap" style={{ marginTop: '8px' }}>
        Цепочка L0 → L3 неизменяема (append-only). Вывод нельзя оторвать от исходной ревизии.
      </p>
    </aside>
  )
}

function CaseList({
  title,
  items,
  tone,
}: {
  title: string
  items: Array<Record<string, unknown>>
  tone: 'support' | 'counter'
}) {
  return (
    <section className={`hx-case-section ${tone}`}>
      <div className="hx-case-head">
        <strong>{title}</strong>
      </div>
      {items.length ? (
        <div className="hx-case-items">
          {items.slice(0, 5).map((item) => (
            <div className="hx-case-row" key={String(item.annotation_id ?? item.text)}>
              <span className="hx-case-text">{String(item.text ?? '').slice(0, 74)}</span>
              <span className="hx-case-score">{Number(item.confidence ?? 0).toFixed(2)}</span>
            </div>
          ))}
        </div>
      ) : (
        <p className="hx-case-empty">
          {tone === 'counter'
            ? 'Для этой задачи нет размеченных сложных отрицательных примеров.'
            : 'Нет доступных подтверждающих случаев.'}
        </p>
      )}
    </section>
  )
}
