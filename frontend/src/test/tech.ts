import { screen } from '@testing-library/react'

/** The value next to a name in the fold «Технические сведения». */
export function techValue(name: string): string {
  return screen.getByText(name, { selector: 'dt' }).nextElementSibling?.textContent ?? ''
}
