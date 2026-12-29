import type { EvidenceSetItem, SavedInvestigationPinnedRevision } from '../../api/types'
import { countRu, dateRu, excerptRu } from '../ui/formatRu'
import { evidenceColumns, evidenceMapTitle } from './evidenceColumns'
import { ScrollArea } from '../ui/ScrollArea'

const complicates = (item: EvidenceSetItem) => item.role === 'exception'

/** Rows are conclusions, columns are conversations: a column without marks shows at once. */
export function EvidenceMap({
  pinned,
  snapshotMessages,
  personNames,
  onOpen,
}: {
  pinned: SavedInvestigationPinnedRevision[]
  /** Every message of the pinned snapshot; left out when they are not known. */
  snapshotMessages?: Array<{ id: string; sent_at: string }>
  personNames: Map<string, string>
  onOpen: (item: EvidenceSetItem, revision: SavedInvestigationPinnedRevision['revision']) => void
}) {
  const rows = pinned.map((entry) => ({
    revision: entry.revision,
    items: (entry.evidence_set?.items ?? []).filter((item) => item.message_id && item.sent_at),
  }))
  const all = rows.flatMap((row) => row.items)
  if (all.length === 0) return null

  const table = evidenceColumns(all, snapshotMessages)
  const cited = new Set(all.map((item) => item.message_id))
  const used = (column: (typeof table.columns)[number]) =>
    [...column.messageIds].some((id) => cited.has(id))

  const about = (revision: SavedInvestigationPinnedRevision['revision']) => {
    const names = (revision.subject_id ?? '').split(':').map((id) => personNames.get(id))
    if (revision.subject_type === 'participant') return names[0] ?? 'портрет участника'
    if (revision.subject_type === 'pair') {
      return names.length === 2 && names.every(Boolean) ? names.join(' и ') : 'отношения пары'
    }
    return revision.subject_type === 'group' ? 'обзор группы' : 'ветка идеи'
  }

  return (
    <section className="ov-sec vw-rule" aria-label="Где взяты доказательства">
      <div className="st-title">
        <h2>{evidenceMapTitle(table, used)}</h2>
        <p>
          Строка — вывод, столбец — {table.unit === 'talk' ? 'разговор' : 'период'}, число — номер
          реплики. Нажмите номер, чтобы открыть реплику.
          {table.whole
            ? ''
            : ' Снимок прочитан не целиком, поэтому показаны только разговоры с доказательствами.'}
        </p>
      </div>
      <ScrollArea className="st-map-scroll" label="Карта доказательств">
        <table className="st-map">
          <thead>
            <tr>
              <th scope="col">
                <span className="sr-only">Вывод</span>
              </th>
              {table.columns.map((column) => (
                <th
                  key={column.key}
                  scope="col"
                  className={table.whole && !used(column) ? 'silent' : undefined}
                >
                  {column.label}
                  {table.whole ? (
                    <small>
                      {countRu(column.messageIds.size, 'реплика', 'реплики', 'реплик')}
                    </small>
                  ) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ revision, items }) => (
              <tr key={revision.id}>
                <th scope="row" title={revision.claim}>
                  {excerptRu(revision.claim, 64)}
                  <small>{about(revision)}</small>
                </th>
                {table.columns.map((column) => {
                  const here = items
                    .filter((item) => column.messageIds.has(item.message_id ?? ''))
                    .sort((a, b) => Number(complicates(a)) - Number(complicates(b)))
                  return (
                    <td
                      key={column.key}
                      data-label={column.label}
                      className={
                        table.whole && !used(column) ? 'silent' : here.length ? undefined : 'none'
                      }
                    >
                      {here.length === 0 ? (
                        <span className="sr-only">нет доказательств</span>
                      ) : (
                        <div>
                          {here.map((item, index) => (
                            <button
                              key={`${item.message_id}-${index}`}
                              type="button"
                              className={complicates(item) ? 'con' : undefined}
                              aria-label={`Реплика № ${item.external_id ?? '—'}, ${dateRu(item.sent_at)}, ${
                                complicates(item) ? 'осложняет вывод' : 'поддерживает вывод'
                              }`}
                              onClick={() => onOpen(item, revision)}
                            >
                              {item.external_id ?? '•'}
                            </button>
                          ))}
                        </div>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
      <div className="hx-key">
        <span className="hx-key-item">
          <i className="hx-mk" aria-hidden="true" /> Поддерживает вывод
        </span>
        {all.some(complicates) ? (
          <span className="hx-key-item">
            <i className="hx-mk st-con" aria-hidden="true" /> Осложняет вывод
          </span>
        ) : null}
      </div>
    </section>
  )
}
