import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { EmbeddingIndexJob, EmbeddingStatusResponse } from '../../api/types'
import { ModelIndexStatus } from './ModelIndexStatus'

afterEach(cleanup)

function show(over: Partial<EmbeddingStatusResponse>, onStart = vi.fn()) {
  const status = {
    configured: true,
    model: 'bge-m3',
    indexed_turns: 0,
    total_turns: 200,
    complete: false,
    reranker_model: null,
    latest_job: null,
    ...over,
  } as EmbeddingStatusResponse
  render(<ModelIndexStatus status={status} starting={false} startError={null} onStart={onStart} />)
  return onStart
}
const job = (over: Partial<EmbeddingIndexJob>) => ({ processed_turns: 0, error: null, ...over }) as EmbeddingIndexJob

describe('local model status', () => {
  it('stays silent when no local model is configured', () => {
    show({ configured: false })
    expect(screen.queryByRole('region')).toBeNull()
  })

  it('shows progress and blocks a second start while the model reads', () => {
    show({ indexed_turns: 40, latest_job: job({ status: 'running', processed_turns: 60 }) })
    expect(screen.getByRole('progressbar', { name: 'Чтение архива моделью' })).toHaveValue(60)
    expect(screen.getByRole('button', { name: 'Модель читает архив…' })).toBeDisabled()
    expect(screen.getByRole('region')).toHaveTextContent('Пока ищем по начальным формам слов.')
  })

  it('names the cause of an interrupted run and offers to continue', () => {
    const onStart = show({
      indexed_turns: 40,
      latest_job: job({ status: 'failed', error: 'приложение было остановлено' }),
    })
    expect(screen.getByRole('status')).toHaveTextContent(
      'Чтение прервалось: приложение было остановлено. Прочитанное сохранено.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Дочитать архив' }))
    expect(onStart).toHaveBeenCalledOnce()
  })
})
