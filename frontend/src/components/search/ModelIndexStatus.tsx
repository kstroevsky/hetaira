import type { EmbeddingStatusResponse } from '../../api/types'
import { countRu, intRu } from '../ui/formatRu'

/** How much of the archive the optional local model has read. Nothing without a model. */
export function ModelIndexStatus({
  status,
  starting,
  startError,
  onStart,
}: {
  status: EmbeddingStatusResponse | null
  starting: boolean
  startError: Error | null
  onStart: () => void
}) {
  if (!status?.configured) return null
  const { indexed_turns: ready, total_turns: total, latest_job: job } = status
  const running = job?.status === 'queued' || job?.status === 'running'
  const failed = job?.status === 'failed' && !status.complete
  const done = running && job ? Math.max(job.processed_turns, ready) : ready

  return (
    <section className="sr-model" aria-label="Локальная модель">
      <p>
        {status.complete ? (
          <>
            Модель <b>{status.model}</b> прочитала весь архив:{' '}
            {countRu(total, 'реплику', 'реплики', 'реплик')}.
          </>
        ) : (
          <>
            Модель <b>{status.model}</b> прочитала {intRu(done)} из{' '}
            {countRu(total, 'реплики', 'реплик', 'реплик')}.{' '}
            {ready > 0
              ? 'Среди остальных ищем только по словам.'
              : 'Пока ищем по начальным формам слов.'}
          </>
        )}
        {status.reranker_model ? (
          <>
            {' '}
            Порядок уточняет <b>{status.reranker_model}</b>.
          </>
        ) : null}
      </p>
      {running ? (
        <progress aria-label="Чтение архива моделью" max={Math.max(total, 1)} value={done} />
      ) : null}
      {failed ? (
        <p className="mt-error" role="status">
          Чтение прервалось{job.error ? `: ${job.error}` : ''}. Прочитанное сохранено.
        </p>
      ) : null}
      {startError ? (
        <p className="mt-error" role="alert">
          Не удалось начать: {startError.message}
        </p>
      ) : null}
      {status.complete ? null : (
        <button type="button" className="vw-btn sm" disabled={starting || running} onClick={onStart}>
          {running ? 'Модель читает архив…' : ready > 0 ? 'Дочитать архив' : 'Прочитать архив моделью'}
        </button>
      )}
    </section>
  )
}
