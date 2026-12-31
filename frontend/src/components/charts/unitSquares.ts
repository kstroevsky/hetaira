/**
 * Unit chart sizing: how many items one square stands for, and how many squares each group gets.
 * A group that has items always keeps at least one square, so scaling never hides it.
 */
export function unitSquares(
  counts: number[],
  maxSquares = 200,
): { perSquare: number; squares: number[] } {
  const total = counts.reduce((sum, n) => sum + n, 0)
  const perSquare = Math.max(1, Math.ceil(total / maxSquares))
  return {
    perSquare,
    squares: counts.map((n) => (n > 0 ? Math.max(1, Math.round(n / perSquare)) : 0)),
  }
}
