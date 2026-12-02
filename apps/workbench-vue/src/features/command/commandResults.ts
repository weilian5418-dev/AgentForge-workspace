/** Keep the active command-palette index inside the current result window. */
export function clampActiveResult(index: number, resultCount: number): number {
  if (resultCount <= 0) return 0
  if (index < 0) return 0
  if (index >= resultCount) return resultCount - 1
  return index
}
