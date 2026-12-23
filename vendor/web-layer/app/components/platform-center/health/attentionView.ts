import type { PlatformAttentionItem } from '@liwan/commercial-contracts/platform/read'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { OPERATIONS_PATH, workspaceTo } from '../operations/operationView'

type Kind = PlatformAttentionItem['kind']
export type AttentionStyle = { tone: Extract<StatusTone, 'destructive' | 'warning' | 'info'>; icon: `i-lucide-${string}` }

export const ATTENTION_STYLE: Record<Kind, AttentionStyle> = {
  billing_blocked: { tone: 'destructive', icon: 'i-lucide-credit-card' },
  free_base_blocked: { tone: 'warning', icon: 'i-lucide-arrow-down-to-line' },
  renewal_failed: { tone: 'destructive', icon: 'i-lucide-refresh-cw-off' },
  trial_end_overdue: { tone: 'destructive', icon: 'i-lucide-timer-off' },
  suspension_undelivered: { tone: 'info', icon: 'i-lucide-gauge' },
  resume_undelivered: { tone: 'warning', icon: 'i-lucide-gauge' },
  stalled_activation: { tone: 'destructive', icon: 'i-lucide-hourglass' },
  onboarding_needs_intervention: { tone: 'destructive', icon: 'i-lucide-shield-alert' },
  invitation_failed: { tone: 'destructive', icon: 'i-lucide-mail-x' },
  notice_failed: { tone: 'warning', icon: 'i-lucide-mail-warning' },
  alert_failed: { tone: 'destructive', icon: 'i-lucide-mail-x' },
  operation_failed: { tone: 'destructive', icon: 'i-lucide-circle-alert' },
  shared_operation_failed: { tone: 'destructive', icon: 'i-lucide-circle-alert' },
  setup_required: { tone: 'warning', icon: 'i-lucide-wrench' },
  renewal_missed: { tone: 'warning', icon: 'i-lucide-calendar-x' },
  renewal_soon: { tone: 'info', icon: 'i-lucide-calendar-clock' },
  tenant_deletion_due: { tone: 'destructive', icon: 'i-lucide-trash-2' },
  tenant_deletion_stuck: { tone: 'destructive', icon: 'i-lucide-octagon-alert' },
  service_down: { tone: 'destructive', icon: 'i-lucide-server-off' },
}

const DAY_MS = 86_400_000
// The server dates renewals in the business zone (Asia/Riyadh, UTC+3 all year), so their days are counted on that calendar.
const BUSINESS_UTC_OFFSET_MS = 3 * 3_600_000
const businessDay = (instant: number) => Math.floor((instant + BUSINESS_UTC_OFFSET_MS) / DAY_MS)
const FAILED_FULFILLMENT = ['failed', 'needs_intervention']

/** The sentence of an item (its key under `platformCenterHealth.attention.kinds`) and the day count it states, if it states one. */
export function attentionMessage(item: PlatformAttentionItem, now: Date): { key: string; days: number | null } {
  const since = Date.parse(item.since)
  const days = Math.max(0, Math.floor((now.getTime() - since) / DAY_MS))
  switch (item.kind) {
    case 'billing_blocked':
    case 'free_base_blocked':
    case 'trial_end_overdue':
      return { key: item.kind, days }
    case 'stalled_activation':
      return FAILED_FULFILLMENT.includes(item.detail ?? '') ? { key: 'stalled_failed', days: null } : { key: 'stalled_waiting', days }
    case 'renewal_missed':
      return { key: item.kind, days: Math.max(0, businessDay(now.getTime()) - businessDay(since)) }
    case 'renewal_soon':
      return { key: item.kind, days: Math.max(0, businessDay(since) - businessDay(now.getTime())) }
    case 'service_down':
      return { key: item.detail === 'unavailable' ? 'service_unavailable' : 'service_stale', days: null }
    default:
      return { key: item.kind, days: null }
  }
}

/** The code shown beside the sentence; a stalled activation's and a stopped service's are already said by the sentence. */
export const attentionCode = (item: Pick<PlatformAttentionItem, 'kind' | 'detail'>): string | null =>
  item.kind === 'stalled_activation' || item.kind === 'service_down' ? null : item.detail

/** The pages an item opens: the operation that failed and the workspace, when the item carries their ids. */
export function attentionLinks(item: Pick<PlatformAttentionItem, 'kind' | 'operation_id' | 'workspace_id'>) {
  const source = item.kind === 'shared_operation_failed' ? 'shared' : 'legacy'
  return {
    operation: item.operation_id ? { path: `${OPERATIONS_PATH}/${item.operation_id}`, query: { source } } : null,
    workspace: item.workspace_id ? workspaceTo(item.workspace_id) : null,
  }
}
