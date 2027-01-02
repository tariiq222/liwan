import type { HrShiftColor } from '@liwan/contracts'

// A schedule colour is drawn with a categorical chart token; `--chart-4` is not used.
const SHIFT_COLOR_VARS: Record<HrShiftColor, string | null> = {
  none: null,
  ink: 'var(--chart-1)',
  teal: 'var(--chart-2)',
  amber: 'var(--chart-3)',
  olive: 'var(--chart-5)',
  blue: 'var(--chart-6)',
}

export function shiftColorVar(color: HrShiftColor): string | null {
  return SHIFT_COLOR_VARS[color]
}
