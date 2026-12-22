import { CheckCircle2, Clock, ShieldCheck } from 'lucide-react'

import type { Run } from '../api/types'

type RunStripProps = {
  run: Run | null
  messageCount: number
  manifestHash?: string
}

export function RunStrip({ run, messageCount, manifestHash }: RunStripProps) {
  const formattedMessages = messageCount.toLocaleString('ru-RU')
  const progressPct = Math.max(0, Math.min(100, Math.round((run?.progress ?? 0) * 100)))
  const isCompleted = run?.status === 'completed'
  const isRunning = Boolean(run && !isCompleted)

  return (
    <footer className="run-strip" aria-label="Состояние архива и фоновых задач">
      <div className="run-status-left">
        {isCompleted ? (
          <>
            <CheckCircle2 aria-hidden="true" size={14} className="run-icon done" />
            <span>
              Последний анализ завершён{' '}
              <code className="run-id-chip">{run.id.slice(0, 8)}</code>
            </span>
          </>
        ) : isRunning && run ? (
          <>
            <Clock aria-hidden="true" size={14} className="run-icon running" />
            <span>
              Выполняется запуск <code className="run-id-chip">{run.id.slice(0, 8)}</code>
              <span
                className="run-progress-track"
                role="progressbar"
                aria-valuenow={progressPct}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Прогресс расчёта"
              >
                <span className="run-progress-fill" style={{ width: `${progressPct}%` }} />
              </span>
              <strong>{progressPct}%</strong>
            </span>
          </>
        ) : (
          <>
            <CheckCircle2 aria-hidden="true" size={14} className="run-icon ready" />
            <span>Архив готов · фоновых запусков нет</span>
          </>
        )}
      </div>
      <div className="run-status-right">
        <span className="run-metric-pill">
          <strong>{formattedMessages}</strong> сообщ. в снимке
        </span>
        {manifestHash ? (
          <span className="run-local-note" title={`manifest ${manifestHash}`}>
            manifest <code className="run-id-chip">{manifestHash.slice(0, 10)}…</code>
          </span>
        ) : null}
        <span className="run-local-note">
          <ShieldCheck aria-hidden="true" size={13} /> Локальная обработка
        </span>
      </div>
    </footer>
  )
}
