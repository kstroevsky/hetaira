import type { RecalculationStatus } from '../../api/types'

export type MethodStatus = 'ok' | 'old' | 'no' | 'run'

/** Hand-made sets, checks and the registry: no run builds them, so they never go stale. */
export const PROTOCOLS: ReadonlySet<string> = new Set([
  'reference-annotations',
  'capabilities',
  'recovery-laboratory',
])

/** Undefined until the server has answered: an unknown state is not «рассчитано». */
export function methodStatus(
  runType: string,
  status: RecalculationStatus | null | undefined,
): MethodStatus | undefined {
  if (PROTOCOLS.has(runType)) return 'ok'
  if (!status) return undefined
  if (status.status === 'running' && status.current_run_type === runType) return 'run'
  if (status.stale_run_types?.includes(runType)) return 'old'
  return status.calculated_run_types?.includes(runType) ? 'ok' : 'no'
}

export function methodStatusTitle(runType: string, status: MethodStatus): string {
  if (PROTOCOLS.has(runType)) return 'Расчёт не нужен'
  return { ok: 'Рассчитано', old: 'Устарело', no: 'Нет расчёта', run: 'Считается' }[status]
}
