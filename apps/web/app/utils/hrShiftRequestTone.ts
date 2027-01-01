import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import type { HrShiftRequest } from '@liwan/contracts'

const TONES: Record<HrShiftRequest['state'], StatusTone> = { pending: 'warning', applied: 'success', rejected: 'destructive', withdrawn: 'neutral' }

export function hrShiftRequestTone(state: HrShiftRequest['state']): StatusTone {
  return TONES[state]
}
