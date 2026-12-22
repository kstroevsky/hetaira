import { useState } from 'react'
import { AlertTriangle, ArrowDownRight, ArrowUpRight, ExternalLink, ScanSearch } from 'lucide-react'

import type { ObservatoryOverview } from '../api/types'
import { EpisodeMicroscope } from './EpisodeMicroscope'
import { MetricTip } from './MetricTip'
import { ParticipantIdentityPopover } from './ParticipantIdentityPopover'
import { MonthBars } from './ui/MonthBars'
import { monthName } from './ui/monthName'

type SemanticAnalysis = ObservatoryOverview['dimensions']['semantic_themes']

type SemanticThemeExplorerProps = {
  corpusId: string
  analysis: SemanticAnalysis
  onOpenEvidence: (messageId: string) => void
}

const number = new Intl.NumberFormat('ru-RU')
const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })
const qualityLabels = {
  high: 'хорошая разделимость',
  moderate: 'умеренная разделимость',
  low: 'низкая разделимость',
  unavailable: 'разделимость не оценена',
}

export function SemanticThemeExplorer({
  corpusId,
  analysis,
  onOpenEvidence,
}: SemanticThemeExplorerProps) {
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [microscopeMessageId, setMicroscopeMessageId] = useState<string | null>(null)
  const themes = analysis?.themes ?? []
  const selected = themes.find((theme) => theme.theme_id === selectedId) ?? themes[0]

  return (
    <section className="observatory-panel semantic-explorer" aria-label="Динамика семантических тем">
      <header>
        <div className="panel-title-row">
          <h3>О чём говорили и когда это менялось</h3>
          <MetricTip title="Темы">
            Сообщения делятся на окна по паузам, русские слова приводятся к начальной форме, и похожие окна объединяются. Линия показывает, какая доля сообщений месяца попала в тему. Названия составлены из отличительных слов и требуют проверки человеком.
          </MetricTip>
        </div>
        {analysis ? (
          <div className="semantic-quality">
            <span>
              {number.format(analysis.episode_count)} окон, {number.format(analysis.structural_episode_count)} сессий
              <MetricTip title="Тематические окна">
                Сессии разделены паузой более восьми часов, а длинные сессии — на локальные окна до 40 последовательных сообщений. Это не позволяет одному длинному дню разговора скрыть смену тем внутри него.
              </MetricTip>
            </span>
            <span>
              <i className={`semantic-separation ${analysis.separation_quality}`}>
                {qualityLabels[analysis.separation_quality]}
              </i>
              силуэт {analysis.silhouette === null ? '—' : analysis.silhouette.toFixed(2).replace('.', ',')}
              <MetricTip title="Силуэт">
                {`${analysis.quality_note} Силуэт — внутренняя мера от −1 до 1; она не подтверждает смысл названий тем.`}
              </MetricTip>
            </span>
          </div>
        ) : null}
      </header>

      {!analysis || !selected ? (
        <div className="semantic-empty">
          Семантический слой отсутствует в этом аналитическом снимке. Пересчитайте обзор новой версией.
        </div>
      ) : (
        <>
          <div className="semantic-layout">
          <nav className="semantic-theme-list" aria-label="Автоматические темы">
            {themes.map((theme, index) => (
              <button
                type="button"
                key={theme.theme_id}
                className={theme.theme_id === selected.theme_id ? 'active' : ''}
                aria-pressed={theme.theme_id === selected.theme_id}
                onClick={() => {
                  setSelectedId(theme.theme_id)
                  setMicroscopeMessageId(null)
                }}
              >
                <span>Тема {index + 1}</span>
                <strong>{theme.label}</strong>
                <small>
                  {number.format(theme.messages)} сообщ., окон: {number.format(theme.episodes)}
                </small>
              </button>
            ))}
          </nav>

          <div className="semantic-detail">
            <div className="semantic-heading">
              <div>
                <span>Выбранная тема</span>
                <h4>{selected.label}</h4>
              </div>
              <div className="semantic-terms">
                {selected.terms.slice(0, 8).map((term) => <span key={term}>{term}</span>)}
              </div>
            </div>

            <MonthBars
              data={selected.trajectory.map(({ month, share }) => ({ month, value: share }))}
              label={`Доля сообщений темы «${selected.label}»`}
              format={(value) => percent.format(value)}
              silentNote="Высота — какая доля сообщений месяца попала в тему. Штриховка — месяцы без сообщений."
            />

            <div className="semantic-explanation-grid">
              <section>
                <h4>
                  Обнаруженные изменения
                  <MetricTip title="Изменение темы">
                    Необычный месячный скачок доли темы относительно её обычных колебаний. Устойчивость показывает, сколько следующих месяцев доля оставалась по новую сторону порога; причина не устанавливается.
                  </MetricTip>
                </h4>
                {selected.change_points.length ? (
                  selected.change_points.slice(0, 4).map((change) => (
                    <div className="semantic-change" key={`${change.month}-${change.direction}`}>
                      {change.direction === 'increase' ? <ArrowUpRight /> : <ArrowDownRight />}
                      <strong>{monthName(change.month)}</strong>
                      <span>{percent.format(change.previous_share)} → {percent.format(change.share)}</span>
                      <small>устойчивость: {change.persistence_months} мес.</small>
                    </div>
                  ))
                ) : <p>На доступной временной шкале резких устойчивых сдвигов не найдено.</p>}
              </section>

              <section>
                <h4>
                  Кто участвовал в теме
                  <MetricTip title="Участники темы">
                    Доля сообщений участника внутри эпизодов этой темы. Это участие в тематических эпизодах, а не авторство темы, экспертность или влияние.
                  </MetricTip>
                </h4>
                {selected.top_participants.slice(0, 6).map((participant) => (
                  <div className="semantic-participant" key={participant.participant_id}>
                    <ParticipantIdentityPopover
                      participantId={participant.participant_id}
                      name={participant.participant}
                      onOpenEvidence={onOpenEvidence}
                    />
                    <i><b style={{ width: `${Math.max(participant.share * 100, 1)}%` }} /></i>
                    <strong>{percent.format(participant.share)}</strong>
                  </div>
                ))}
              </section>

              <section>
                <h4>
                  Репрезентативные сообщения
                  <MetricTip title="Репрезентативное сообщение">
                    Сообщение, наиболее близкое к центру темы внутри одного из типичных эпизодов. Оно служит проверяемым примером, но не исчерпывает тему.
                  </MetricTip>
                </h4>
                <div className="semantic-evidence-buttons">
                  {selected.representative_message_ids.map((messageId, index) => (
                    <div key={messageId}>
                      <button type="button" onClick={() => setMicroscopeMessageId(messageId)}>
                        Разобрать {index + 1}<ScanSearch />
                      </button>
                      <button type="button" onClick={() => onOpenEvidence(messageId)}>
                        Источник<ExternalLink />
                      </button>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          </div>
          </div>
          {microscopeMessageId ? (
            <EpisodeMicroscope
              corpusId={corpusId}
              messageId={microscopeMessageId}
              onClose={() => setMicroscopeMessageId(null)}
              onOpenEvidence={onOpenEvidence}
            />
          ) : null}
        </>
      )}
      <p className="guardrail"><AlertTriangle /> {analysis?.guardrail ?? 'Слой ещё не рассчитан.'}</p>
    </section>
  )
}
