import { platformAttentionDetailSchema, platformAttentionInputSchema, platformAttentionSchema, type PlatformAttentionInput } from '@liwan/commercial-contracts/platform/read'
import { attention } from '../../commercial/attention.js'
import type { PlatformRoute } from '../routes.js'
import { recordAnswer } from './common.js'

/** The events of a failed owner alert that say nothing about money; the event of any other alert is a billing fact and is dropped. */
const TECHNICAL_ALERT_EVENTS: readonly string[] = [
  'workspace_late', 'deletion_requested', 'deletion_confirmed', 'deletion_withdrawn', 'deletion_due', 'deletion_stuck', 'webhook_verification', 'liwan_event_rejected', 'attention',
]

/** Only a closed code passes: some writers put a provider's or an error's text in `detail`, and that is dropped. */
function detailOf(kind: string, detail: string | null) {
  if (detail === null) return null
  // A failed alert reads `event: channel error`; a stuck deletion's code can be followed by card ids and a note to the operator.
  const code = kind === 'alert_failed' ? detail.split(':', 1)[0]! : kind === 'tenant_deletion_stuck' ? detail.split(' ', 1)[0]! : detail
  if (kind === 'alert_failed' && !TECHNICAL_ALERT_EVENTS.includes(code)) return null
  return platformAttentionDetailSchema.safeParse(code).success ? code : null
}

const attentionList: PlatformRoute<PlatformAttentionInput> = {
  name: 'attention.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/attention$/,
  capability: 'workspaces.read',
  input: platformAttentionInputSchema,
  target: () => null,
  async handler({ pool }) {
    // Never the billing detail, whoever asks: the platform API grants no billing capability.
    const { items, total } = await attention(pool, false)
    return recordAnswer(platformAttentionSchema, {
      items: items.map(item => ({
        kind: item.kind, name: item.name, customer_id: item.customer_id, workspace_id: item.tenant_id, operation_id: item.operation_id,
        since: item.since, detail: detailOf(item.kind, item.detail),
      })),
      total,
    })
  },
}

export const ATTENTION_ROUTES: readonly PlatformRoute[] = [attentionList]
