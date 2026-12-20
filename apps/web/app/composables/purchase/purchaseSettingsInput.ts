/** The typed approval limit as a number, or `null` when it is not a plain amount of zero or more. */
export function parseThresholdInput(text: string): number | null {
  const trimmed = text.trim()
  if (!/^\d+(?:\.\d+)?$/.test(trimmed)) return null
  const amount = Number(trimmed)
  return Number.isFinite(amount) ? amount : null
}

/** The plain decimal text of a saved limit (no grouping, no trailing zeros). */
export function formatThresholdInput(value: number): string {
  return String(value)
}
