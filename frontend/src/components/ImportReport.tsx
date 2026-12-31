import type { ReactionNames } from '../api/types'
import { Dialog } from './dialogs/Dialog'
import { intRu, pctRu } from './ui/formatRu'
import { pluralRu } from './ui/pluralRu'

export function ReactionReport({ reactions }: { reactions: ReactionNames }) {
  const { total, named, messages, messages_all_named: complete } = reactions
  if (!total) return null
  if (!named) {
    return (
      <p>
        Реакций: {intRu(total)}. В файле нет имён тех, кто их поставил. Имена записывает только
        Telegram Desktop, поэтому экспорт нужно сделать в нём.
      </p>
    )
  }
  return (
    <p>
      Реакций: {intRu(total)}. Имя известно у {intRu(named)} ({pctRu((100 * named) / total)}). Все
      имена известны у {intRu(complete)} {pluralRu(complete, 'сообщения', 'сообщений', 'сообщений')}{' '}
      из {intRu(messages)}. Telegram называет не больше трёх последних людей на каждый вид реакции.
    </p>
  )
}

/** Lives outside the import window: the first import replaces the screen that opened it. */
export function ImportReportDialog({
  reactions,
  onClose,
}: {
  reactions: ReactionNames
  onClose: () => void
}) {
  return (
    <Dialog
      title="Импорт завершён"
      size="sm"
      onClose={onClose}
      actions={
        <button type="button" className="vw-btn primary" onClick={onClose}>
          Понятно
        </button>
      }
    >
      <ReactionReport reactions={reactions} />
    </Dialog>
  )
}
