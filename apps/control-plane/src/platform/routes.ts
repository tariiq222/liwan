import type { Pool } from 'pg'
import { platformActorLabel, type PlatformAuthority } from './actors.js'
import { z, type ZodType } from 'zod'
import { platformDeletionWithdrawInputSchema, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { withdrawDeletion } from '../commercial/tenant-deletion.js'
import { latestTenantDeletionRequest } from '../commercial/tenant-deletion-read.js'
import { ADMIN_CONTACT_ROUTES } from './admin-contact.js'
import { AI_PROVIDER_ROUTES } from './ai-provider.js'
import { DEMO_ACTION_ROUTES } from './demo-actions.js'
import { DELETION_STATE_ROUTES } from './deletion-state.js'
import { OPERATION_ACTION_ROUTES } from './operation-actions.js'
import { OPERATIONS_SWITCH_ROUTES } from './operations-switch.js'
import { READ_ROUTES } from './read/index.js'
import { SUPPORT_ENTRY_ROUTES } from './support-entry.js'
import type { PlatformConfig } from './config.js'
import { WORKSPACE_BACKUP_ROUTES } from './workspace-backup.js'
import { WORKSPACE_SUSPENSION_ROUTES } from './workspace-suspension.js'

export type PlatformRouteContext<I> = { pool: Pool; actor: PlatformAuthority; match: RegExpExecArray; input: I; platform?: PlatformConfig }

/**
 * One route of the platform API. Every route is POST: the acting user travels in the signed body, so a read is a POST too.
 * `name` is what the audit row records; `target` names the record the call acts on, or null.
 */
export type PlatformRoute<I = unknown> = {
  name: string
  method: 'POST'
  pattern: RegExp
  capability: PlatformCapability
  input: ZodType<I>
  target(match: RegExpExecArray): string | null
  handler(context: PlatformRouteContext<I>): Promise<{ status: number; data: unknown }>
}

/** A customer's own deletion request is only withdrawn here: asking for a deletion or confirming one stays the customer's, and no route restores a workspace. */
const withdrawDeletionRoute: PlatformRoute<z.infer<typeof platformDeletionWithdrawInputSchema>> = {
  name: 'workspaces.deletion.withdraw',
  method: 'POST',
  pattern: /^\/v1\/platform\/workspaces\/([^/]{1,64})\/deletion\/withdraw$/,
  capability: 'workspaces.deletion.withdraw',
  input: platformDeletionWithdrawInputSchema,
  target: match => match[1]!,
  async handler({ pool, actor, match, input }) {
    const customerId = match[1]!
    if (!z.uuid().safeParse(customerId).success || !(await pool.query('SELECT 1 FROM customers WHERE id=$1', [customerId])).rowCount) throw new CommercialHttpError('not_found', 404)
    await withdrawDeletion(pool, { customer_id: customerId, by: 'vendor', actor: platformActorLabel(actor), client_address: null, reason: input.reason })
    return { status: 200, data: { deletion: await latestTenantDeletionRequest(pool, customerId) } }
  },
}

/** The one place platform routes are mounted. */
export const PLATFORM_ROUTES: readonly PlatformRoute[] = [
  withdrawDeletionRoute, ...SUPPORT_ENTRY_ROUTES, ...DEMO_ACTION_ROUTES, ...DELETION_STATE_ROUTES, ...OPERATION_ACTION_ROUTES, ...OPERATIONS_SWITCH_ROUTES, ...WORKSPACE_SUSPENSION_ROUTES, ...WORKSPACE_BACKUP_ROUTES, ...ADMIN_CONTACT_ROUTES, ...AI_PROVIDER_ROUTES, ...READ_ROUTES,
]
