import type { InterpretationLens } from '../../api/types'

export const LENS_LABELS: Record<InterpretationLens, string> = {
  intellectual: 'Интеллектуальная',
  social: 'Социальная',
  relational: 'Отношенческая',
  cultural: 'Культурная',
  personal: 'Личная',
  historical: 'Историческая',
}

export const ALL_LENSES: InterpretationLens[] = [
  'intellectual',
  'social',
  'relational',
  'cultural',
  'personal',
  'historical',
]
