import type { ConversationGraphRun } from '../../api/types'
import { pctRu } from './formatRu'

const STATUS: Record<string, string> = {
  pending: 'Ждёт запуска',
  running: 'Считаем',
  completed: 'Готово',
  failed: 'Завершился ошибкой',
  cancelled: 'Остановлен',
}
const isOver = (run: Pick<ConversationGraphRun, 'status'>) =>
  ['completed', 'cancelled', 'failed'].includes(run.status)

/** A long run in words, with the two things a person can do about it. */
export function RunProgress({
  label,
  run,
  busy,
  onResume,
  onStop,
}: {
  label: string
  run: Pick<ConversationGraphRun, 'id' | 'status' | 'progress' | 'error'>
  busy: boolean
  onResume: (runId: string) => void
  onStop: (runId: string) => void
}) {
  return (
    <section className="lab-card" aria-label={label}>
      <p role="status">
        <b>{STATUS[run.status] ?? run.status}</b> {pctRu(run.progress * 100)}
      </p>
      <progress value={run.progress} max={1} aria-hidden="true" />
      {run.error ? (
        <p className="mt-error" role="alert">
          {run.error}
        </p>
      ) : null}
      <div className="vw-acts">
        <button
          type="button"
          className="vw-btn sm"
          disabled={run.status === 'completed' || busy}
          onClick={() => onResume(run.id)}
        >
          Продолжить
        </button>
        <button
          type="button"
          className="vw-btn sm"
          disabled={isOver(run)}
          onClick={() => onStop(run.id)}
        >
          Остановить
        </button>
      </div>
    </section>
  )
}
