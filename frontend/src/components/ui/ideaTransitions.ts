export const TRANSITION_META: Record<string, { label: string; color: string }> = {
  first_observed: { label: 'Первое появление', color: 'var(--ink)' },
  formulation: { label: 'Формулировка', color: 'var(--ink)' },
  objection: { label: 'Возражение', color: 'var(--con)' },
  distinction: { label: 'Новое различение', color: 'var(--accent)' },
  endorsement: { label: 'Одобрение', color: 'var(--pro)' },
  revision: { label: 'Пересмотр позиции', color: 'var(--accent)' },
  qualification: { label: 'Уточнение', color: 'var(--ink-3)' },
  unresolved_branch: { label: 'Открытая ветка', color: 'var(--warn)' },
  repetition: { label: 'Повтор', color: 'var(--ink-3)' },
  reuse_without_endorsement: { label: 'Повтор без одобрения', color: 'var(--ink-3)' },
  context: { label: 'Контекст', color: 'var(--ink-3)' },
}

const BRANCH_LABELS_RU: Record<string, string> = {
  main: 'основная',
  mocks: 'моки',
  norms: 'нормы',
  metrics: 'метрики',
  infra: 'инфраструкт.',
  infrastructure: 'инфраструкт.',
  quorum: 'кворум',
}

export function branchLabel(raw: string): string {
  const key = raw.trim().toLowerCase()
  return BRANCH_LABELS_RU[key] ?? (raw.length > 14 ? `${raw.slice(0, 13)}…` : raw)
}
