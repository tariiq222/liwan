import { platformHealthDetailSchema, platformHealthInputSchema, platformHealthSchema, type PlatformHealthInput } from '@liwan/commercial-contracts/platform/read'
import { allOperationCounts } from '../../operation-feed.js'
import { readHealth } from '../../service-health.js'
import type { PlatformRoute } from '../routes.js'
import { instantOrNull, recordAnswer } from './common.js'

/** Only the fixed keys of the contract, and only the values of the right type: a heartbeat row is written by processes and holds whatever they wrote. */
function detailOf(detail: Record<string, unknown> | null) {
  if (!detail) return null
  const kept: Record<string, unknown> = {}
  for (const [key, schema] of Object.entries(platformHealthDetailSchema.shape)) {
    const value = schema.safeParse(detail[key])
    if (value.success && value.data !== undefined) kept[key] = value.data
  }
  return kept
}

const healthComponents: PlatformRoute<PlatformHealthInput> = {
  name: 'health.components',
  method: 'POST',
  pattern: /^\/v1\/platform\/health$/,
  capability: 'health.read',
  input: platformHealthInputSchema,
  target: () => null,
  // A table that cannot be read fails the call (503 with its audit row); the counters never stand in for the components.
  async handler({ pool }) {
    const [components, counts] = await Promise.all([readHealth(pool, { includeDetail: true }), allOperationCounts(pool)])
    return recordAnswer(platformHealthSchema, {
      components: components.map(item => ({ component: item.component, state: item.state, since: item.since, last_beat_at: item.last_beat_at, detail: detailOf(item.detail) })),
      counters: {
        workspaces: counts.tenants, active_workspaces: counts.active, pending_operations: counts.pending_operations,
        failed_operations: counts.failed_operations, last_health_at: instantOrNull(counts.last_health_at),
      },
    })
  },
}

export const HEALTH_ROUTES: readonly PlatformRoute[] = [healthComponents]
