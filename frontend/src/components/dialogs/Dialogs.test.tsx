import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Corpus, EvidenceBasketItem, MessageItem } from '../../api/types'
import { ImportDialog } from '../ImportDialog'
import { ThreadComposerModal } from '../ThreadComposerModal'
import { CorpusManagePopover } from './CorpusManagePopover'

afterEach(cleanup)

const corpus = { id: 'c1', name: 'Клуб', message_count: 89 } as Corpus

function basketItem(id: string, sentAt: string): EvidenceBasketItem {
  return {
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    message_id: id,
    revision_id: `r-${id}`,
    sender_name: 'Анна',
    sent_at: sentAt,
    excerpt: `Текст ${id}`,
    role: 'support',
    rationale: '',
  }
}

function renderThread(items: EvidenceBasketItem[], props: Record<string, unknown> = {}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ThreadComposerModal
        open
        corpusId="c1"
        activeSnapshotId="snap-1"
        items={items}
        existingThreads={[]}
        onRemoveItem={vi.fn()}
        onClearBasket={vi.fn()}
        onClose={vi.fn()}
        onCreatedThread={vi.fn()}
        {...props}
      />
    </QueryClientProvider>,
  )
}

describe('ImportDialog', () => {
  it('moves focus into the window and back to the button that opened it', () => {
    function Page() {
      const [open, setOpen] = useState(false)
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Импорт
          </button>
          <ImportDialog open={open} onClose={() => setOpen(false)} onSubmit={vi.fn()} />
        </>
      )
    }
    render(<Page />)
    const opener = screen.getByRole('button', { name: 'Импорт' })
    opener.focus()
    fireEvent.click(opener)
    expect(screen.getByRole('dialog', { name: 'Импорт корпуса' })).toHaveFocus()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  })

  it('takes a dropped file, refuses a wrong format and says so', () => {
    render(<ImportDialog open onClose={vi.fn()} onSubmit={vi.fn()} />)
    const submit = screen.getByRole('button', { name: 'Импортировать' })
    expect(screen.getByText('Выберите файл, чтобы продолжить.')).toBeInTheDocument()
    expect(screen.getByText('Перетащите result.json')).toHaveClass('hx-hint-mouse')
    expect(screen.getByText('Выберите result.json')).toHaveClass('hx-hint-touch')
    expect(
      screen.getByText(/Файл попадёт только на компьютер, где запущена Hetaira\./),
    ).toBeInTheDocument()
    const drop = (name: string) =>
      fireEvent.drop(screen.getByText('Перетащите result.json'), {
        dataTransfer: { files: [new File(['{}'], name)] },
      })

    drop('messages.html')
    expect(screen.getByRole('alert')).toHaveTextContent('messages.html')
    expect(submit).toBeDisabled()

    drop('result.json')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('result.json')).toBeInTheDocument()
    expect(submit).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: 'Убрать result.json' }))
    expect(submit).toBeDisabled()
  })
})

describe('ImportDialog failure', () => {
  it('says what to check when the server refuses the file, and stays open', async () => {
    const onClose = vi.fn()
    render(
      <ImportDialog
        open
        onClose={onClose}
        onSubmit={vi.fn().mockRejectedValue(new Error('Internal Server Error'))}
      />,
    )
    fireEvent.change(screen.getByLabelText('Выбрать файл'), {
      target: { files: [new File(['?'], 'result.json')] },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Импортировать' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /Проверьте, что экспорт целый.*Internal Server Error/,
    )
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Импортировать' })).toBeEnabled()
  })
})

describe('CorpusManagePopover', () => {
  it('deletes a main archive only after the confirmation', async () => {
    const onDelete = vi.fn().mockResolvedValue(undefined)
    const onClose = vi.fn()
    render(
      <CorpusManagePopover corpus={corpus} isOnly={false} onDelete={onDelete} onClose={onClose} />,
    )
    const button = screen.getByRole('button', { name: 'Удалить корпус' })
    expect(button).toBeDisabled()
    expect(screen.getByText('Сначала отметьте подтверждение.')).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Подтвердить удаление основного корпуса'))
    fireEvent.click(button)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onDelete).toHaveBeenCalledWith('c1', true)
  })

  it('explains why the only archive cannot be deleted', () => {
    render(<CorpusManagePopover corpus={corpus} isOnly onDelete={vi.fn()} onClose={vi.fn()} />)
    expect(screen.getByText(/единственный корпус/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Удалить корпус' })).not.toBeInTheDocument()
  })

  it('keeps the window open and shows the reason when renaming fails', async () => {
    const onClose = vi.fn()
    render(
      <CorpusManagePopover
        corpus={corpus}
        isOnly
        onRename={vi.fn().mockRejectedValue(new Error('Имя занято'))}
        onClose={onClose}
      />,
    )
    fireEvent.change(screen.getByLabelText('Название'), { target: { value: 'Клуб 2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Имя занято')
    expect(onClose).not.toHaveBeenCalled()
  })
})

describe('ThreadComposerModal', () => {
  it('shows message numbers, the archive line and the distance between messages', () => {
    const items = [
      basketItem('a', '2025-01-18T15:09:00Z'),
      basketItem('b', '2025-03-22T15:09:00Z'),
    ]
    const messages = items.map((item, index) => ({
      id: item.message_id,
      external_id: String(30 + index),
      sender_name: item.sender_name,
      sent_at: item.sent_at,
      text: item.excerpt,
    })) as MessageItem[]
    renderThread(items, { messages })
    expect(screen.getByText('№ 30')).toBeInTheDocument()
    expect(
      screen.getByRole('img', { name: 'Реплики ветки на ленте архива: 2 из 2' }),
    ).toBeInTheDocument()
    expect(screen.getByText(/между ними 63 дня.*все стоят в эпизоде 1/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Эпизод: реплика № 31'), { target: { value: '2' } })
    expect(screen.queryByText(/все стоят в эпизоде/)).not.toBeInTheDocument()
  })

  it('leads from the empty form to the search', () => {
    const onFindEvidence = vi.fn()
    renderThread([], { onFindEvidence })
    expect(screen.getByRole('button', { name: 'Создать ветку' })).toBeDisabled()
    expect(screen.getByText('Нужна хотя бы одна реплика.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Найти реплики' }))
    expect(onFindEvidence).toHaveBeenCalled()
  })
})
