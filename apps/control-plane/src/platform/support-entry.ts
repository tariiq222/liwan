import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { z } from 'zod'
import { supportEntryClaimsSchema } from '@liwan/commercial-contracts/support-entry'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { lockCustomerDeletion } from '../commercial/tenant-deletion.js'
import { transaction } from '../db.js'
import { lockTenantJobs } from '../shared/job-store.js'
import { registryTargetSchema } from '../shared/registry-store.js'
import { maintenanceOpenSql } from '../shared/workspace-maintenance-read.js'
import { platformActorLabel, resolvePlatformActor, type PlatformAuthority } from './actors.js'
import { uuidPath } from './read/common.js'
import type { PlatformRoute, PlatformRouteContext } from './routes.js'

const fingerprint = z.string().regex(/^[0-9a-f]{64}$/)
const issueInput = z.strictObject({ employee_name: supportEntryClaimsSchema.shape.employee.shape.name, reason: z.string().trim().min(1).max(500).refine(value => !/[\u0000-\u001f\u007f-\u009f]/u.test(value)), staff_grant: fingerprint })
const checkInput = z.strictObject({ entry_id: z.uuid(), grant_id: z.uuid(), staff_grant: fingerprint })
const forbidden = () => new CommercialHttpError('forbidden', 403)
const action = 'support_entry.issued'
const MAX_VISIT_SECONDS = 30 * 60 + 60
const bindingSchema = registryTargetSchema
const receiptSchema = z.strictObject({
  workspace_id: supportEntryClaimsSchema.shape.workspace_id, issuer: z.string(), subject: z.string(), user_id: z.number().int().positive(),
  grant_id: z.uuid(), read_grant_id: z.uuid(), staff_grant: fingerprint, employee_name: issueInput.shape.employee_name,
  binding: bindingSchema, issued_at: z.number().int().nonnegative(), expires_at: z.number().int().nonnegative(), restored_at: z.string().nullable(),
})
type Binding = z.infer<typeof bindingSchema>
type State = { binding: Binding; readGrant: PlatformAuthority; now: number; restoredAt: string | null }

/** Lock and re-read both original CP grant rows; no preflight authority is cached. Readers share these locks. */
async function lockedState(client: PoolClient, actor: PlatformAuthority, workspaceId: string): Promise<State> {
  await client.query("SET LOCAL lock_timeout='2000ms'")
  const identity = { issuer: actor.issuer, subject: actor.subject, user_id: actor.user_id }
  const current = await resolvePlatformActor(client, identity, 'workspaces.support.enter', true)
  const readGrant = await resolvePlatformActor(client, identity, 'workspaces.read', true)
  if (!current || current.grant_id !== actor.grant_id || !readGrant) throw forbidden()
  const customers = await client.query('SELECT id FROM customers WHERE tenant_id=$1 ORDER BY id', [workspaceId])
  for (const customer of customers.rows) await lockCustomerDeletion(client, customer.id)
  await lockTenantJobs(client, workspaceId)
  await client.query('SELECT 1 FROM tenants WHERE id=$1 FOR SHARE', [workspaceId])
  await client.query('SELECT 1 FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE', [workspaceId])
  // A separate statement after acquiring the target locks gets a fresh snapshot after a concurrent publication.
  const row = (await client.query(`SELECT t.status,t.commercial_mode,t.hosting_model,t.operations_enabled,
    b.tenant_id,b.host,b.database_name,b.filestore,b.enabled,b.retired,b.registry_revision::float8 AS registry_revision,
    ${maintenanceOpenSql('t.id')} AS maintenance_open,
    EXISTS (SELECT 1 FROM customers c JOIN tenant_deletion_requests d ON d.customer_id=c.id WHERE c.tenant_id=t.id AND d.state IN ('requested','confirmed','due','deleting','deleted')) AS deletion_open,
    EXISTS (SELECT 1 FROM demo_sessions d WHERE d.tenant_id=b.tenant_id OR d.host=b.host OR d.database_name=b.database_name) AS demo,
    (EXISTS (SELECT 1 FROM shared_jobs j WHERE j.control_tenant_id=t.id AND j.payload->>'operation'='restore' AND j.state IN ('queued','running','needs_intervention'))
      OR EXISTS (SELECT 1 FROM shared_restore_publications p WHERE p.control_tenant_id=t.id AND p.status='queued')) AS restore_open
    FROM tenants t JOIN shared_registry_bindings b ON b.control_tenant_id=t.id WHERE t.id=$1`, [workspaceId])).rows[0]
  if (!row || row.status !== 'active' || row.commercial_mode !== 'saas' || row.hosting_model !== 'shared_managed' || !row.operations_enabled || !row.enabled || row.retired || row.maintenance_open || row.deletion_open || row.demo || row.restore_open) throw forbidden()
  const binding = bindingSchema.safeParse({ tenantId: row.tenant_id, host: row.host, database: row.database_name, filestore: row.filestore, enabled: row.enabled, retired: row.retired, registryRevision: row.registry_revision })
  if (!binding.success) throw forbidden()
  const clock = (await client.query('SELECT restored_at,clock_timestamp() AS now FROM control_plane_state WHERE singleton=true FOR SHARE')).rows[0]
  if (!clock) throw forbidden()
  return { binding: binding.data, readGrant, now: Math.floor((clock.now as Date).getTime() / 1000), restoredAt: (clock.restored_at as Date | null)?.toISOString() ?? null }
}
const targetAnswer = (entryId: string, workspaceId: string, grantId: string, binding: Binding) => ({ entry_id: entryId, workspace_id: workspaceId, host: binding.host, database: binding.database, grant_id: grantId })

async function issue({ pool, actor, match, input, platform }: PlatformRouteContext<z.infer<typeof issueInput>>) {
  if (!platform?.supportEntrySigner) throw new CommercialHttpError('service_unavailable', 503)
  const signer = platform.supportEntrySigner, workspaceId = match[1]!
  return transaction(pool, async client => {
    const state = await lockedState(client, actor, workspaceId)
    const entryId = randomUUID()
    const signed = signer({ entry_id: entryId, workspace_id: workspaceId, employee: { id: actor.user_id, name: input.employee_name } }, state.now)
    const receipt = receiptSchema.parse({ workspace_id: workspaceId, issuer: actor.issuer, subject: actor.subject, user_id: actor.user_id,
      grant_id: actor.grant_id, read_grant_id: state.readGrant.grant_id, staff_grant: input.staff_grant, employee_name: input.employee_name,
      binding: state.binding, issued_at: signed.payload.iat, expires_at: signed.payload.exp, restored_at: state.restoredAt })
    // The entry id is the audit primary key. Neither bearer nor signature is persisted or logged.
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [entryId, platformActorLabel(actor), action, workspaceId, input.reason, receipt])
    return { status: 200, data: { ...targetAnswer(entryId, workspaceId, actor.grant_id, state.binding), token: signed.token, expires_at: signed.payload.exp } }
  })
}
async function check({ pool, actor, match, input, platform }: PlatformRouteContext<z.infer<typeof checkInput>>) {
  if (!platform?.supportEntrySigner) throw new CommercialHttpError('service_unavailable', 503)
  const workspaceId = match[1]!
  return transaction(pool, async client => {
    const state = await lockedState(client, actor, workspaceId)
    const event = (await client.query('SELECT actor,action,subject,metadata FROM audit_events WHERE id=$1 FOR SHARE', [input.entry_id])).rows[0]
    const parsed = receiptSchema.safeParse(event?.metadata)
    if (!parsed.success || event.action !== action || event.subject !== workspaceId || event.actor !== platformActorLabel(actor)) throw forbidden()
    const receipt = parsed.data
    if (receipt.workspace_id !== workspaceId || receipt.issuer !== actor.issuer || receipt.subject !== actor.subject || receipt.user_id !== actor.user_id || receipt.grant_id !== actor.grant_id || input.grant_id !== actor.grant_id || receipt.read_grant_id !== state.readGrant.grant_id || receipt.staff_grant !== input.staff_grant || receipt.restored_at !== state.restoredAt || state.now < receipt.issued_at || state.now >= receipt.issued_at + MAX_VISIT_SECONDS || JSON.stringify(receipt.binding) !== JSON.stringify(state.binding)) throw forbidden()
    return { status: 200, data: targetAnswer(input.entry_id, workspaceId, actor.grant_id, state.binding) }
  })
}

export const SUPPORT_ENTRY_ROUTES: readonly PlatformRoute[] = [
  { name: 'workspaces.support.issue', method: 'POST', pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/support/issue$`), capability: 'workspaces.support.enter', input: issueInput, target: match => match[1]!, handler: issue },
  { name: 'workspaces.support.check', method: 'POST', pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/support/check$`), capability: 'workspaces.support.enter', input: checkInput, target: match => match[1]!, handler: check },
]
