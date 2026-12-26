import type { Pool } from 'pg'
import {
  PLATFORM_READ_PAGE_SIZE, PLATFORM_WORKSPACE_RECENT_OPERATIONS, platformPolicyKeySchema, platformPolicyValueSchema, platformWorkspaceListInputSchema, platformWorkspaceListSchema, platformWorkspaceStateInputSchema, platformWorkspaceStateSchema,
  type PlatformWorkspaceListInput,
} from '@liwan/commercial-contracts/platform/read'
import { contains } from '../../audit-feed.js'
import { CommercialHttpError } from '../../commercial/lifecycle.js'
import { allOperations } from '../../operation-feed.js'
import { sharedProvisioningProgress } from '../../shared/onboarding.js'
import type { PlatformRoute } from '../routes.js'
import { instantOf, instantOrNull, listAnswer, pageOffset, recordAnswer, uuidPath } from './common.js'
import { operationItem } from './operations.js'

export const WORKSPACE_FIELDS = `t.id,t.name,t.commercial_mode,t.hosting_model,t.inventory_target,t.catalog_version,t.catalog_tier,t.status,t.desired_policy,t.observed_policy,
  t.policy_revision,t.health_checked_at,t.operations_enabled,t.created_at,c.id AS customer_id`
export const WORKSPACE_FROM = 'tenants t LEFT JOIN customers c ON c.tenant_id=t.id'

export type WorkspaceRow = {
  id: string; name: string; commercial_mode: 'saas' | 'non_saas'; hosting_model: string; inventory_target: string; catalog_version: string | null; catalog_tier: string | null; status: string
  desired_policy: Record<string, unknown> | null; observed_policy: Record<string, unknown> | null; policy_revision: number | null
  health_checked_at: Date | null; operations_enabled: boolean; created_at: Date; customer_id: string | null
}

/** The entries of a stored policy that are a feature key with a flag, a limit or null: the instance reports the observed one, so a stray entry is dropped, never returned. */
export function policyOf(policy: Record<string, unknown> | null) {
  if (!policy) return null
  return Object.fromEntries(Object.entries(policy).filter(([key, value]) => platformPolicyKeySchema.safeParse(key).success && platformPolicyValueSchema.safeParse(value).success))
}

export function workspaceItem(row: WorkspaceRow) {
  return {
    id: row.id, name: row.name, commercial_mode: row.commercial_mode, hosting_model: row.hosting_model, inventory_target: row.inventory_target,
    catalog_version: row.catalog_version, catalog_tier: row.catalog_tier, status: row.status, desired_policy: policyOf(row.desired_policy), observed_policy: policyOf(row.observed_policy),
    policy_revision: row.policy_revision, health_checked_at: instantOrNull(row.health_checked_at), operations_enabled: row.operations_enabled, created_at: instantOf(row.created_at),
    customer_id: row.customer_id,
  }
}

/**
 * What the workspace's own state allows, as the console derives it before it narrows by the execution lane: that needs the control
 * configuration, which a platform read does not take. A route that starts an operation checks the lane again.
 */
function availableOperationsOf(row: WorkspaceRow): string[] {
  if (!row.operations_enabled) return []
  const hasCatalog = Boolean(row.catalog_version && row.catalog_tier)
  if (row.status === 'registered') return hasCatalog ? ['tenant.create'] : []
  if (row.status !== 'active') return []
  return ['tenant.inspect', 'health', 'backup', ...(row.commercial_mode === 'saas' && hasCatalog ? ['tenant.entitle'] : [])]
}

/** Stage, status and error code of a shared workspace's provisioning; null for a workspace that was never onboarded that way. */
async function provisioningOf(pool: Pool, id: string) {
  try {
    const progress = await sharedProvisioningProgress(pool, id)
    return { job_id: progress.job_id, status: progress.status, stage: progress.stage, error_code: progress.error_code }
  } catch (error) {
    if (error instanceof Error && error.message === 'shared_onboarding_missing') return null
    throw error
  }
}

const workspacesList: PlatformRoute<PlatformWorkspaceListInput> = {
  name: 'workspaces.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/workspaces$/,
  capability: 'workspaces.read',
  input: platformWorkspaceListInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    // One snapshot covers the page and the total, including a page beyond the last row.
    const result = await pool.query(`WITH found AS (
        SELECT ${WORKSPACE_FIELDS} FROM ${WORKSPACE_FROM}
        WHERE ($1='' OR t.name ILIKE $1) AND ($2='' OR t.commercial_mode=$2)
      ), page AS (SELECT * FROM found ORDER BY created_at DESC,id DESC LIMIT ${PLATFORM_READ_PAGE_SIZE} OFFSET $3)
      SELECT totals.total,page.* FROM (SELECT count(*)::int AS total FROM found) totals LEFT JOIN page ON true ORDER BY page.created_at DESC,page.id DESC`,
      [input.q ? contains(input.q) : '', input.mode ?? '', pageOffset(input.page)])
    const rows: WorkspaceRow[] = result.rows.filter(row => row.id !== null)
    return listAnswer(platformWorkspaceListSchema, input.page, rows.map(workspaceItem), result.rows[0].total)
  },
}

const workspacesState: PlatformRoute<Record<string, never>> = {
  name: 'workspaces.state',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/state$`),
  capability: 'workspaces.read',
  input: platformWorkspaceStateInputSchema,
  target: match => match[1]!,
  async handler({ pool, match }) {
    const id = match[1]!
    const found = await pool.query(`SELECT ${WORKSPACE_FIELDS} FROM ${WORKSPACE_FROM} WHERE t.id=$1`, [id])
    if (!found.rowCount) throw new CommercialHttpError('not_found', 404)
    const row: WorkspaceRow = found.rows[0]
    const recent = await allOperations(pool, id, 1, null)
    return recordAnswer(platformWorkspaceStateSchema, {
      ...workspaceItem(row),
      available_operations: availableOperationsOf(row),
      provisioning: await provisioningOf(pool, id),
      recent_operations: recent.items.slice(0, PLATFORM_WORKSPACE_RECENT_OPERATIONS).map(operationItem),
    })
  },
}

export const WORKSPACES_ROUTES: readonly PlatformRoute[] = [workspacesList, workspacesState]
