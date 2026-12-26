import {requestRestorePublication,restorePublication} from './shared/restore-publication.js'
import { accountCapabilities, vendorActorIssuer } from './admin-auth/grants.js'
import { commercialHttp } from './commercial/http.js'
import { customerHttp, type PaymentRuntime } from './commercial/customer-http.js'
import { returnOriginFromEnv } from './commercial/return-origin.js'
import { routesB, paymentEventsHttp, RECEIPT_UPLOAD_PATH } from './commercial/routes-b.js'
import type { ReceiptFile } from './commercial/receipts.js'
import { paymentAdapterFromEnv } from './commercial/payment-adapter.js'
import { expectBeats, readHealth, recordAvailability } from './service-health.js'
import { CommercialHttpError } from './commercial/lifecycle.js'
import { assertCatalogCompatible, CatalogGateError, catalogGatePayload } from './commercial/catalog-gate.js'
import { invitationPublicHttp, invitationVendorHttp, verifiedAcceptTenant } from './commercial/invitation-http.js'
import { FIND_WORKSPACE_BODY_LIMIT, FIND_WORKSPACE_PATH, workspaceLookupHandler } from './commercial/workspace-lookup-http.js'
import { humanCheckFromEnv, type HumanCheck, type HumanCheckSettings } from './public-site/human-check.js'
import { odooSetPassword } from './commercial/invitation-odoo.js'
import type { SetPassword } from './commercial/invitations.js'
import { internalEffectPasswordAdapter } from './commercial/invitation-effect-client.js'
import { listAudit } from './audit-feed.js'
import { allOperationCounts, allOperations, sharedOperationDetail, withTenantLabels } from './operation-feed.js'
import {approveOdooRestore,odooJobProgress} from './shared/odoo-backup.js'
import {loadSharedRuntimeConfig} from './shared/runtime-config.js'
import { canonicalJson, RECEIPT_MAX_BYTES, sharedOnboardingRequestSchema } from '@liwan/commercial-contracts'
import { onboardSharedTenant, sharedProvisioningProgress, sharedOnboardingEnabled } from './shared/onboarding.js'
import { z } from 'zod'
import { actorName, AdminAuthError } from './admin-auth/accounts.js'
import { resolveSession } from './admin-auth/sessions.js'
import { STEP_UP_CAPABILITIES } from './admin-auth/roles.js'
import { adminAuthHttp } from './admin-auth/routes.js'
import { accountsHttp } from './admin-auth/accounts-http.js'
import { leadsHttp } from './leads/http.js'
import { platformHttp } from './platform/http.js'
import { aiProviderHttp } from './ai-provider/http.js'
import { defaultWebAuthn, type WebAuthnLib } from './admin-auth/webauthn.js'
import { enqueueSharedJob } from './shared/job-store.js'
import { readTenantStorage, requestTenantStorage } from './shared/tenant-storage.js'
import { listSharedBackups } from './shared/backup-list.js'
import { listBackupStatus } from './shared/backup-status.js'
import { requestSharedJobRecovery, UnsupportedRecoveryOperation } from './shared/job-recovery.js'
import { requestSharedJobAbandon, UnsupportedAbandonOperation } from './shared/job-abandon.js'
import { createHash, randomUUID } from 'node:crypto'
import { requirePublishableSource } from './shared/catalog-source.js'
import { runCatalogCheck } from './shared/catalog-check.js'
import { readFile, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { createServer, type IncomingHttpHeaders, type IncomingMessage, type ServerResponse } from 'node:http'
import { createServer as createHttpsServer } from 'node:https'
import { isIP } from 'node:net'
import { clientAddressBucket } from './client-address-bucket.js'
import { isPublicSiteEndpoint, PUBLIC_CONTACT_BODY_LIMIT, publicSiteHandler } from './public-site/http.js'
import { DEMO_BODY_LIMIT, demoHandler, isDemoEndpoint } from './demo/http.js'
import { createCrmClient } from './demo/crm-client.js'
import { DEMO_MAIL_TIMEOUT_MS } from './demo/mail.js'
import { mailAdapterFromEnv, type MailAdapter } from './commercial/mail-adapter.js'
import type { Pool, PoolClient } from 'pg'
import { abandonJobRequestSchema, auditListQuerySchema, operationListStatusSchema, operationRequestSchema, operationsGrantSchema, operationStatusesOf, reasonRequestSchema, retryRequestSchema, sharedBackupListSchema, sharedRestoreApprovalRequestSchema, sharedRestoreApprovalSchema, tenantCreateSchema, type VendorCapability } from '@liwan/commercial-contracts'
import { readServiceAssertion, verifyServiceRequest } from '@liwan/commercial-contracts/server'
import type { Config } from './config.js'
import { hasUnresolvedMutation, transaction } from './db.js'
import { disabledRouteRefusal } from './entitlements/source.js'
import { claimServiceNonce } from './service-nonces.js'
import { publishRegistryMutation, recoverRegistry, RegistryError, registryMutationSchema } from './shared/registry-store.js'
import { logCode, logText } from './log-text.js'
import { LIWAN_EVENTS_BODY_LIMIT, LIWAN_EVENTS_PATH, liwanEventReceiver, type EventReceiverDeps } from './events/receiver.js'

// No shared durable publisher/fenced adapter is wired. Never fall back to the
// dedicated inventory in a shared (or misspelled) process configuration.
export function dedicatedExecutionEnabled(): boolean {
  return (process.env.LIWAN_TENANCY_MODE ?? 'dedicated') === 'dedicated'
}
const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const TENANT_FIELDS = 'id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,status,desired_policy,observed_policy,policy_revision,health_checked_at,operations_enabled,created_at'
const OP_FIELDS = 'id,tenant_id,type,status,stage,request_id,reason,result,created_at,updated_at'
// A restore request carries no caller-owned authority: only the approval ID.
const restoreRequestSchema = z.strictObject({
  schemaVersion: z.literal(1), requestId: z.uuid(), operation: z.literal('restore'), approvalId: z.uuid(),
})

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public field?: string) { super(message) }
}

function operationSource(url: URL, allowed: string[]): string {
  const values = url.searchParams.getAll('source')
  if (values.length > 1 || (values.length === 1 && !allowed.includes(values[0]))) throw new ApiError(422, 'invalid', 'Invalid operation source', 'source')
  return values[0] ?? 'legacy'
}

/** Per client address: accept and check 10 a minute each. */
const INVITATION_LIMITS: Record<string, { max: number; windowMs: number }> = {
  '/v1/invitations/accept': { max: 10, windowMs: 60000 },
  '/v1/invitations/check': { max: 10, windowMs: 60000 },
}

const INVITATION_MESSAGES = {
  invalid_invitation: 'Invitation could not be accepted',
  password_rejected: 'Password was rejected',
  account_unavailable: 'Account is unavailable',
  in_progress: 'Another request is in progress',
  unavailable: 'Invitation acceptance is unavailable',
} as const

function respond(res: ServerResponse, status: number, data: unknown): void {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff' })
  res.end(JSON.stringify(data))
}

/** Receipt bodies held in memory at once, before their signatures can be checked. */
const MAX_UPLOADS_IN_FLIGHT = 4
/** How long one receipt body may take to arrive: a stalled sender gives its slot back. */
const UPLOAD_BODY_DEADLINE_MS = 30_000
async function bodyBuffer(req: IncomingMessage, maxBytes: number): Promise<Buffer> {
  const chunks: Buffer[] = []
  let size = 0
  for await (const chunk of req) {
    const bytes = Buffer.from(chunk)
    size += bytes.length
    if (size > maxBytes) throw new ApiError(413, 'too_large', 'Request body is too large')
    chunks.push(bytes)
  }
  return Buffer.concat(chunks)
}
/** An upload's body within its deadline. Past it the answer is 408 and closes the connection, which ends the unread body too. */
async function uploadBody(req: IncomingMessage, res: ServerResponse, deadlineMs: number): Promise<Buffer> {
  let timer: NodeJS.Timeout | undefined
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => { res.setHeader('connection', 'close'); reject(new ApiError(408, 'request_timeout', 'The request body took too long to arrive')) }, deadlineMs)
  })
  try { return await Promise.race([bodyBuffer(req, RECEIPT_MAX_BYTES), late]) } finally { clearTimeout(timer) }
}
const bodyBytes = async (req: IncomingMessage, maxBytes = 65536): Promise<string> => (await bodyBuffer(req, maxBytes)).toString('utf8')

/** A stored file leaves only as a download: never sniffed, rendered or cached. */
function respondFile(res: ServerResponse, file: ReceiptFile): void {
  res.writeHead(200, { 'content-type': file.media_type, 'content-length': file.content.length, 'content-disposition': `attachment; filename="${file.filename}"`,
    'cache-control': 'no-store', 'x-content-type-options': 'nosniff', 'content-security-policy': "default-src 'none'; sandbox" })
  res.end(file.content)
}

function parseJson<T>(raw: string, schema: { safeParse(value: unknown): { success: boolean; data?: T; error?: { issues: Array<{ path: PropertyKey[] }> } } }): T {
  let value: unknown
  try { value = JSON.parse(raw) } catch { throw new ApiError(422, 'invalid', 'Invalid JSON body') }
  const parsed = schema.safeParse(value)
  if (!parsed.success) throw new ApiError(422, 'invalid', 'Invalid request body', String(parsed.error?.issues[0]?.path[0] ?? 'body'))
  return parsed.data as T
}

export type OperatorTarget = { kind: 'scratch' | 'customer'; commercial_mode: 'saas' | 'non_saas'; release_root?: string }
export type TargetLane =
  | { kind: 'scratch'; target: OperatorTarget }
  | { kind: 'compose-local'; target: { kind: 'customer'; commercial_mode: 'saas' }; inventoryPath: string; stateDir: string; descriptorDigest: string; descriptorBytes: Buffer; catalogVersion: string; catalogSha256: string; allowedOperations: string[] }

async function readInventoryFile(path: string): Promise<unknown> {
  const file = await stat(path)
  if (!file.isFile() || file.size > 65536) throw new ApiError(503, 'inventory_unavailable', 'Operator inventory is unavailable')
  try { return JSON.parse(await readFile(path, 'utf8')) } catch { throw new ApiError(503, 'inventory_unavailable', 'Operator inventory is unavailable') }
}

export async function inventory(config: Config): Promise<{ version: number; targets: Record<string, OperatorTarget> }> {
  const raw = await readInventoryFile(config.inventoryPath)
  const data = raw as { version?: number; targets?: Record<string, { kind?: string; database?: string; classification_file?: string; release_root?: string }> }
  if (data.version !== 2 || !data.targets || typeof data.targets !== 'object' || Array.isArray(data.targets)) throw new ApiError(503, 'inventory_unavailable', 'Operator inventory is unavailable')
  const targets: Record<string, { kind: 'scratch' | 'customer'; commercial_mode: 'saas' | 'non_saas'; release_root?: string }> = {}
  for (const [id, item] of Object.entries(data.targets)) {
    if (!/^[a-z][a-z0-9._-]{0,63}$/.test(id) || !item || (item.kind !== 'scratch' && item.kind !== 'customer') || !item.classification_file || !item.database) throw new ApiError(503, 'inventory_unavailable', 'Operator inventory is unavailable')
    const classification = JSON.parse(await readFile(item.classification_file, 'utf8')) as { schema_version?: number; database?: string; commercial_mode?: string; entitlement_source?: string }
    if (classification.schema_version !== 1 || classification.database !== item.database || !['saas','non_saas'].includes(classification.commercial_mode ?? '') || classification.entitlement_source !== (classification.commercial_mode === 'saas' ? 'control_plane' : 'local_policy')) throw new ApiError(503, 'inventory_unavailable', 'Operator inventory classification is invalid')
    targets[id] = { kind: item.kind, commercial_mode: classification.commercial_mode as 'saas' | 'non_saas', release_root: item.release_root }
  }
  return { version: 2, targets }
}

export async function resolveTargetLane(config: Config, targetId: string, commercialMode: 'saas' | 'non_saas'): Promise<TargetLane> {
  if (!dedicatedExecutionEnabled()) throw new ApiError(503, 'shared_execution_unavailable', 'Shared execution is unavailable')
  if (!/^[a-z][a-z0-9._-]{0,63}$/.test(targetId)) throw new ApiError(422, 'target_not_authorized', 'Operator target is not authorized')
  const scratch = (await inventory(config)).targets[targetId]
  if (scratch && config.managedInventoryPath) {
    const managedRaw = await readInventoryFile(config.managedInventoryPath)
    const managedData = managedRaw as { schema_version?: unknown; targets?: unknown }
    if (managedData.schema_version === 3 && managedData.targets && typeof managedData.targets === 'object' && !Array.isArray(managedData.targets) && Object.hasOwn(managedData.targets, targetId)) {
      throw new ApiError(422, 'target_not_authorized', 'Operator target is not authorized')
    }
  }
  if (scratch) {
    if (scratch.kind !== 'scratch' || scratch.commercial_mode !== commercialMode) throw new ApiError(422, 'target_not_authorized', 'Operator target is not authorized')
    return { kind: 'scratch', target: scratch }
  }
  if (commercialMode !== 'saas' || !config.managedInventoryPath) throw new ApiError(422, 'target_not_authorized', 'Operator target is not authorized')
  const raw = await readInventoryFile(config.managedInventoryPath)
  const data = raw as { schema_version?: unknown; targets?: unknown }
  if (data.schema_version !== 3 || !data.targets || typeof data.targets !== 'object' || Array.isArray(data.targets)) throw new ApiError(503, 'inventory_unavailable', 'Managed inventory is unavailable')
  const targets = data.targets as Record<string, unknown>
  const descriptor = targets[targetId]
  if (!/^tgt_[a-z0-9_]{1,59}$/.test(targetId) || !descriptor || typeof descriptor !== 'object' || Array.isArray(descriptor)) throw new ApiError(422, 'target_not_authorized', 'Operator target is not authorized')
  const entry = descriptor as Record<string, unknown>
  const adapter = entry.adapter as Record<string, unknown> | undefined
  const resources = entry.resource_refs as Record<string, unknown> | undefined
  const databaseName = resources?.db_name
  const ports = resources?.ports as Record<string, unknown> | undefined
  const secrets = entry.secret_refs as Record<string, unknown> | undefined
  const release = entry.release_ref as Record<string, unknown> | undefined
  const allowedOperations = ['tenant.preflight', 'tenant.inspect', 'health', 'tenant.create', 'tenant.entitle']
  const identityKind = release?.identity_kind
  const releaseImages = ['odoo_image', 'web_image', 'proxy_image']
  if (Object.keys(entry).sort().join(',') !== ['adapter','allowed_operations','commercial_mode','descriptor_digest','environment_id','release_ref','resource_refs','revision','secret_refs'].sort().join(',') ||
      !adapter || Object.keys(adapter).sort().join(',') !== 'kind,version' || adapter.kind !== 'compose-local' || adapter.version !== 1 || entry.commercial_mode !== 'saas' ||
      typeof entry.environment_id !== 'string' || !/^[a-z][a-z0-9-]{0,62}$/.test(entry.environment_id) ||
      !resources || Object.keys(resources).sort().join(',') !== 'backup_root,compose_file,data_dir,db_name,ports,project' ||
      typeof resources.project !== 'string' || !/^[a-z][a-z0-9-]{0,62}$/.test(resources.project) ||
      typeof databaseName !== 'string' || !/^liwan_scratch_[a-z0-9_]{1,42}$/.test(databaseName) || ['odoo19', 'production', 'prod', 'postgres', 'template0', 'template1'].some((token) => databaseName.split('_').includes(token)) ||
      ['compose_file','data_dir','backup_root'].some((key) => typeof resources[key] !== 'string' || !(resources[key] as string).startsWith('/') || (resources[key] as string).split('/').includes('..')) ||
      !ports || Object.keys(ports).sort().join(',') !== 'db,odoo,web' || ['db','odoo','web'].some((key) => !Number.isSafeInteger(ports[key]) || (ports[key] as number) < 1 || (ports[key] as number) > 65535 || [80, 443, 3000, 5432, 8069, 8072].includes(ports[key] as number)) || new Set(['db','odoo','web'].map((key) => ports[key])).size !== 3 ||
      !secrets || Object.keys(secrets).sort().join(',') !== 'admin_password,db_password' || ['admin_password','db_password'].some((key) => typeof secrets[key] !== 'string' || !(secrets[key] as string)) ||
      !release || Object.keys(release).sort().join(',') !== 'catalog_sha256,catalog_version,identity_kind,odoo_image,proxy_image,web_image' ||
      ['catalog_version','odoo_image','web_image','proxy_image'].some((key) => typeof release[key] !== 'string' || !(release[key] as string)) ||
      typeof release.catalog_sha256 !== 'string' || !/^sha256:[a-f0-9]{64}$/.test(release.catalog_sha256) || !['image_id','repo_digest'].includes(String(identityKind)) ||
      (identityKind === 'image_id' && releaseImages.some((key) => typeof release[key] !== 'string' || !/^sha256:[a-f0-9]{64}$/.test(release[key] as string))) ||
      !Array.isArray(entry.allowed_operations) || entry.allowed_operations.length === 0 || entry.allowed_operations.some((operation) => !allowedOperations.includes(String(operation))) || !entry.allowed_operations.includes('tenant.create') ||
      !Number.isSafeInteger(entry.revision) || (entry.revision as number) < 0 ||
      typeof entry.descriptor_digest !== 'string' || !/^sha256:[a-f0-9]{64}$/.test(entry.descriptor_digest)) {
    throw new ApiError(422, 'target_not_authorized', 'Managed target descriptor is not authorized')
  }
  const descriptorForDigest = Object.fromEntries(Object.entries(entry).filter(([key]) => key !== 'descriptor_digest'))
  const descriptorBytes = Buffer.from(canonicalJson({ target: targetId, descriptor: descriptorForDigest }), 'utf8')
  const digest = `sha256:${createHash('sha256').update(descriptorBytes).digest('hex')}`
  if (digest !== entry.descriptor_digest) throw new ApiError(422, 'target_not_authorized', 'Managed target descriptor is not authorized')
  return { kind: 'compose-local', target: { kind: 'customer', commercial_mode: 'saas' }, inventoryPath: config.managedInventoryPath, stateDir: config.stateDir, descriptorDigest: digest, descriptorBytes, catalogVersion: release.catalog_version as string, catalogSha256: release.catalog_sha256 as string, allowedOperations: entry.allowed_operations as string[] }
}

/** What an assertion must be besides signed: from a vendor account, through this installation's console. */
const fromThisConsole = <T extends { actor: number | 'anonymous'; issuer: string }>(assertion: T | null, config: Config): assertion is T & { actor: number } =>
  typeof assertion?.actor === 'number' && assertion.issuer === config.installationId

/** Refuses an upload by its headers alone. The signature covers the bytes, so it is still checked over them once they are read. */
function assertReceivable(req: IncomingMessage, config: Config): void {
  if (!fromThisConsole(readServiceAssertion({ headers: req.headers }), config)) throw new ApiError(401, 'unauthorized', 'Invalid service assertion')
  const length = req.headers['content-length']
  if (!length || !/^[0-9]+$/.test(length)) throw new ApiError(411, 'length_required', 'Content-Length is required')
  if (Number(length) > RECEIPT_MAX_BYTES) throw new ApiError(413, 'too_large', 'Request body is too large')
}

async function authorize(pool: Pool, req: IncomingMessage, raw: string | Uint8Array, config: Config): Promise<{ actor: number; capabilities: VendorCapability[]; stepUpFresh: boolean; method: string }> {
  const signed = verifyServiceRequest({ method: req.method ?? '', path: req.url ?? '', body: raw, key: config.key, headers: req.headers })
  if (!fromThisConsole(signed, config)) throw new ApiError(401, 'unauthorized', 'Invalid service assertion')
  const actor = signed.actor
  return transaction(pool, async (client) => {
    if (!await claimServiceNonce(client, signed)) throw new ApiError(401, 'unauthorized', 'Replayed service assertion')
    let session
    try { session = await resolveSession(client, req.headers['x-liwan-session'], new Date()) } catch (error) { if (error instanceof AdminAuthError) throw new ApiError(401, 'unauthorized', 'Session is not valid'); throw error }
    if (session.accountId !== actor) throw new ApiError(401, 'unauthorized', 'Session is not valid')
    const capabilities = await accountCapabilities(client, actor)
    if (!capabilities?.length) throw new ApiError(403, 'forbidden', 'Vendor account holds no role')
    return { actor, capabilities, stepUpFresh: session.stepUpFresh, method: (req.method ?? '').toUpperCase() }
  })
}

function requireCapability(auth: { capabilities: VendorCapability[]; stepUpFresh?: boolean; method?: string }, capability: VendorCapability): void {
  if (!auth.capabilities.includes(capability)) throw new ApiError(403, 'forbidden', 'Vendor capability is required')
  if (auth.method !== 'GET' && STEP_UP_CAPABILITIES.includes(capability) && !auth.stepUpFresh) throw new ApiError(403, 'step_up_required', 'Confirm with your passkey')
}

/** Catalog publication always needs a fresh passkey confirmation. */
export function requireStepUp(auth: { stepUpFresh?: boolean }): void {
  if (!auth.stepUpFresh) throw new ApiError(403, 'step_up_required', 'Confirm with your passkey')
}

function pageFrom(url: URL): number {
  const page = Number(url.searchParams.get('page') ?? '1')
  if (!Number.isInteger(page) || page < 1 || page > 10000) throw new ApiError(422, 'invalid', 'Invalid page', 'page')
  return page
}

async function availableTenantOperations(pool: Pool, config: Config, tenant: Record<string, unknown>): Promise<string[]> {
  if (!dedicatedExecutionEnabled() || tenant.operations_enabled !== true) return []
  const lane = await resolveTargetLane(config, String(tenant.inventory_target), tenant.commercial_mode as 'saas' | 'non_saas')
  if (tenant.status === 'registered') {
    if (!tenant.catalog_version || !tenant.catalog_tier) return []
    if (lane.kind === 'compose-local') {
      const catalog = await pool.query('SELECT solution,source_sha256 FROM catalog_entries WHERE version=$1 AND status=$2', [tenant.catalog_version, 'published'])
      if (!catalog.rowCount || tenant.catalog_version !== lane.catalogVersion || `sha256:${catalog.rows[0].source_sha256}` !== lane.catalogSha256 || !(catalog.rows[0].solution?.tiers as Array<{ id: string }> | undefined)?.some((tier) => tier.id === tenant.catalog_tier)) return []
    }
    return lane.kind === 'compose-local' && !lane.allowedOperations.includes('tenant.create') ? [] : ['tenant.create']
  }
  if (tenant.status !== 'active') return []
  if (lane.kind === 'compose-local') return ['tenant.inspect', 'health'].filter((operation) => lane.allowedOperations.includes(operation))
  return ['tenant.inspect', 'health', 'backup', ...(tenant.commercial_mode === 'saas' && tenant.catalog_version && tenant.catalog_tier ? ['tenant.entitle'] : [])]
}

async function audit(client: PoolClient, actor: number, action: string, subject: string, reason: string): Promise<void> {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(), actorName({ id: actor }), action, subject, reason])
}

function digest(value: unknown): string { return createHash('sha256').update(JSON.stringify(value)).digest('hex') }

async function operationDetail(pool: Pool, id: string) {
  const row = await pool.query(`SELECT ${OP_FIELDS} FROM operations WHERE id=$1`, [id])
  if (!row.rowCount) throw new ApiError(404, 'not_found', 'Operation not found')
  const events = await pool.query('SELECT stage,status,at FROM operation_events WHERE operation_id=$1 ORDER BY id', [id])
  return { ...(await withTenantLabels(pool, [row.rows[0]]))[0], events: events.rows }
}

async function enqueue(pool: Pool, config: Config, auth: { actor: number }, tenantId: string, value: Record<string, unknown>): Promise<{ status: number; data: unknown }> {
  if (!dedicatedExecutionEnabled()) throw new ApiError(503, 'shared_execution_unavailable', 'Shared execution is unavailable')
  const input = parseJson(JSON.stringify(value), operationRequestSchema)
  const requestId = String(input.request_id)
  const kind = String(input.type)
  return transaction(pool, async (client) => {
    const tenantQuery = await client.query('SELECT * FROM tenants WHERE id=$1 FOR UPDATE', [tenantId])
    if (!tenantQuery.rowCount) throw new ApiError(404, 'not_found', 'Installation not found')
    const tenant = tenantQuery.rows[0]
    const original = await client.query(`SELECT ${OP_FIELDS},payload_digest,actor_uid,issuer FROM operations WHERE request_id=$1`, [requestId])
    const payloadDigest = digest(input)
    if (original.rowCount) {
      if (String(original.rows[0].actor_uid) !== String(auth.actor) || original.rows[0].issuer !== vendorActorIssuer(config.installationId) || original.rows[0].tenant_id !== tenantId || original.rows[0].payload_digest !== payloadDigest) throw new ApiError(409, 'conflict', 'Request ID is already in use')
      const { payload_digest: _digest, actor_uid: _actor, issuer: _issuer, ...data } = original.rows[0]
      if (data.type === 'status') data.payload = { request_id: (data.payload as Record<string, unknown>).receipt_request_id, operation: (data.payload as Record<string, unknown>).operation, operation_id: (data.payload as Record<string, unknown>).operation_id }
      return { status: 200, data }
    }
    if (['tenant.create','tenant.entitle','backup','upgrade','restore'].includes(kind) && await hasUnresolvedMutation(client, tenantId)) throw new ApiError(409, 'reconciliation_required', 'An unresolved operation requires reconciliation')
    if (!tenant.operations_enabled) throw new ApiError(403, 'operations_disabled', 'Operations are disabled for this installation')
    const lane = await resolveTargetLane(config, tenant.inventory_target, tenant.commercial_mode)
    const target = lane.target
    if (kind === 'tenant.create' && tenant.status !== 'registered') throw new ApiError(409, 'conflict', 'Installation has already entered provisioning')
    if (lane.kind === 'compose-local' && (kind !== 'status' && (kind !== 'tenant.create' && kind !== 'tenant.inspect' && kind !== 'health' || !lane.allowedOperations.includes(kind)))) throw new ApiError(422, 'operation_unavailable', 'This managed operation is not authorized in this slice')
    if (kind === 'tenant.entitle' && tenant.commercial_mode === 'non_saas') throw new ApiError(422, 'local_policy_protected', 'This installation uses an independent local policy')
    if (kind === 'tenant.create') {
      if (!tenant.catalog_version || !tenant.catalog_tier) throw new ApiError(422, 'catalog_required', 'Select a published catalog version and tier before provisioning')
      const catalog = await client.query('SELECT solution,source_sha256 FROM catalog_entries WHERE version=$1 AND status=$2', [tenant.catalog_version, 'published'])
      if (!catalog.rowCount || !(catalog.rows[0].solution?.tiers as Array<{id:string}> | undefined)?.some((tier) => tier.id === tenant.catalog_tier)) throw new ApiError(422, 'catalog_required', 'Published catalog tier is unavailable')
      if (lane.kind === 'compose-local' && (tenant.catalog_version !== lane.catalogVersion || `sha256:${catalog.rows[0].source_sha256}` !== lane.catalogSha256)) throw new ApiError(422, 'catalog_required', 'Published catalog does not match managed target release')
    }
    if (kind !== 'tenant.create' && tenant.status === 'registered') throw new ApiError(422, 'invalid', 'Installation must be provisioned first')
    if (input.type === 'restore') {
      const approval = await client.query('SELECT id FROM restore_approvals WHERE id=$1 AND tenant_id=$2 AND backup_id=$3 AND action=$4 AND expires_at>now() AND used_by IS NULL FOR UPDATE', [input.approval_id, tenantId, input.backup_id, 'restore'])
      if (!approval.rowCount) throw new ApiError(422, 'approval_required', 'A matching persisted restore approval is required')
    }
    if (input.type === 'upgrade') {
      if (lane.kind === 'compose-local' || !(target as OperatorTarget).release_root || !/^[a-z][a-z0-9._-]{0,63}$/.test(String(input.release_id))) throw new ApiError(422, 'invalid', 'Trusted release is unavailable')
      const release = await stat(join((target as OperatorTarget).release_root!, String(input.release_id))).catch(() => null)
      if (!release?.isFile()) throw new ApiError(422, 'invalid', 'Trusted release is unavailable')
    }
    const id = randomUUID()
    // Dedicated enqueue remains compatible with existing migrated installations.
    // Shared enqueue is refused above; its future store must persist a bound job
    // and business_key atomically rather than adding a key to a legacy payload.
    let inserted
    try { inserted = await client.query(`INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,request_id,reason,payload,payload_digest) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING ${OP_FIELDS}`, [id, tenantId, auth.actor, vendorActorIssuer(config.installationId), kind, requestId, input.reason, input, payloadDigest]) }
    catch (error) {
      if ((error as { code?: string }).code === '23505') {
        if ((error as { constraint?: string }).constraint === 'operations_business_key_unique') throw new ApiError(409, 'conflict', 'Installation has already entered provisioning')
        throw new ApiError(409, 'conflict', 'Request ID is already in use')
      }
      throw error
    }
    await client.query('INSERT INTO operation_events(operation_id,stage,status) VALUES($1,$2,$3)', [id, 'queued', 'queued'])
    if (input.type === 'restore') await client.query('UPDATE restore_approvals SET used_by=$1 WHERE id=$2', [id, input.approval_id])
    if (kind === 'tenant.create') await client.query('UPDATE tenants SET status=$1 WHERE id=$2', ['provisioning', tenantId])
    await audit(client, auth.actor, `operation.${kind}.queued`, tenantId, input.reason)
    return { status: 202, data: inserted.rows[0] }
  })
}

/** The Nuxt server is the only caller of the public invitation routes, so the socket address is always its own. The real
 * visitor's address is trusted only when the BFF signed it with the customer service key (domain-separated from the other
 * public signatures); anything else, including a forged or stale header, falls back to the socket address. */
const INVITATION_CLIENT_HEADER = 'x-liwan-client-ip'
function invitationClientAddress(req: IncomingMessage, pathname: string, service: { issuer?: string; key?: string }): string {
  const claimed = req.headers[INVITATION_CLIENT_HEADER]
  if (typeof claimed === 'string' && isIP(claimed) && service.issuer && service.key) {
    const signed = verifyServiceRequest({ method: 'POST', path: pathname, body: `liwan-invitation-client:${claimed}\n`, headers: req.headers, key: service.key, anonymous: true })
    if (signed?.issuer === service.issuer) return claimed
  }
  return req.socket.remoteAddress ?? 'unknown'
}

/** The address the vendor BFF observed for the signed-in vendor (it always sets the header, apps/vendor-admin/server/utils/control.ts); not an address when malformed. */
function vendorClientAddress(headers: IncomingHttpHeaders): string | undefined {
  const claimed = headers['x-liwan-client-ip']
  return typeof claimed === 'string' && isIP(claimed) ? claimed : undefined
}

/** The health of the services for the overview: the reasons only for who may run operations, and null when the table cannot be read (the overview never fails because of health). */
async function overviewHealth(pool: Pool, auth: { capabilities: VendorCapability[] }) {
  try { return await readHealth(pool, { includeDetail: auth.capabilities.includes('vendor.operations.run') }) }
  catch (e) { console.error('service health unreadable: %s', logText(e)); return null }
}

export function createApp(pool: Pool, config: Config & { tls?: { key: Buffer; cert: Buffer } }, deps?: { webauthn?: WebAuthnLib; humanCheck?: HumanCheck; uploadDeadlineMs?: number } & EventReceiverDeps) {
  // Dedicated: the first LIWAN_PAYMENT_RETURN_ORIGINS entry. Shared: each customer's own tenant host, checked against that allowlist.
  const paymentRuntime: PaymentRuntime = {adapter:null,returnOrigin:returnOriginFromEnv(pool,process.env)}
  // Payment routes fail closed without an adapter; the other routes stay available. The reason is logged, never the secret.
  const startedAt = new Date()
  try { paymentRuntime.adapter=paymentAdapterFromEnv(process.env); void recordAvailability(pool, 'api_payment_adapter', { startedAt }) } catch (e) { console.error('commercial payment adapter unavailable: %s', logText(e)); void recordAvailability(pool, 'api_payment_adapter', { startedAt, error: e }) }
  // In shared mode the worker and its scheduler are part of the product: say so at start, so that a worker that never starts is stale and alerted on.
  // The mode alone decides, not a readable runtime config: a worker that cannot start because of its config is the very case to alert on.
  if (process.env.LIWAN_TENANCY_MODE === 'shared') void expectBeats(pool, ['shared_worker', 'commercial_scheduler'])
  // Password setting runs in control-worker (the only Docker-capable process); unset channel = acceptance fails closed.
  const effect = config.internalEffect
  const setPassword: SetPassword | undefined = process.env.LIWAN_TENANCY_MODE === 'shared' && effect?.url && effect.ca
    ? odooSetPassword(internalEffectPasswordAdapter({ url: effect.url, key: effect.key, ca: effect.ca })) : undefined
  const bffKey = config.customerCommercialServiceKey
  const bffIssuer = config.customerCommercialIssuer
  const bffService = bffKey !== config.key && bffIssuer !== config.installationId ? { issuer: bffIssuer, key: bffKey } : {}
  let invitationsInFlight = 0
  let uploadsInFlight = 0
  const invitationAttempts = new Map<string, { count: number; expiresAt: number }>()
  let invitationCleanupAt = 0
  /** Counts one more attempt under `key` and says whether the budget is spent; the table forgets a window once it has passed. */
  const overLimit = (key: string, limit: { max: number; windowMs: number }) => {
    const now = Date.now()
    if (now >= invitationCleanupAt) {
      for (const [k, attempt] of invitationAttempts) if (attempt.expiresAt <= now) invitationAttempts.delete(k)
      invitationCleanupAt = now + 60000
    }
    let attempt = invitationAttempts.get(key)
    if (!attempt || attempt.expiresAt <= now) {
      attempt = { count: 0, expiresAt: now + limit.windowMs }
      invitationAttempts.set(key, attempt)
    }
    return ++attempt.count > limit.max
  }
  // The Turnstile check serves the contact form and "find my workspace"; a missing or invalid key leaves it undefined and both fail closed.
  let humanCheckSettings: HumanCheckSettings | undefined
  try { humanCheckSettings = humanCheckFromEnv(process.env) } catch { console.error('[control-plane] human check configuration invalid') }
  const humanCheck = deps?.humanCheck ?? humanCheckSettings?.verify
  const workspaceLookup = workspaceLookupHandler(pool, { service: bffService, humanCheck, overLimit, bucket: clientAddressBucket })
  const liwanEvents = liwanEventReceiver(pool, config, deps)
  const publicSite = publicSiteHandler(pool, { service: bffService, humanCheck, widget: humanCheckSettings, notifyEmail: config.contactNotifyEmail, overLimit, bucket: clientAddressBucket })
  // The disposable demo answers 404 unless configured. A wrong mail configuration keeps every accepted form a lead and sends no code.
  let demo: ReturnType<typeof demoHandler> | undefined
  if (config.demo) {
    let mail: MailAdapter | undefined
    try { mail = mailAdapterFromEnv(process.env, DEMO_MAIL_TIMEOUT_MS) } catch (e) { console.error('demo mail adapter unavailable: %s', logCode(e)) }
    demo = demoHandler(pool, { service: bffService, settings: config.demo, domainSuffix: () => loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!).domainSuffix,
      crm: createCrmClient({ url: config.demo.crmUrl }), mail, humanCheck, overLimit, bucket: clientAddressBucket })
  }
  const handler = async (req: IncomingMessage, res: ServerResponse) => {
    try {
      const method = req.method ?? ''
      const path = req.url ?? ''
      if (path === '/healthz' && method === 'GET') {
        await pool.query('SELECT 1')
        return respond(res, 200, { status: 'ok' })
      }
      if (!path.startsWith('/v1/')) throw new ApiError(404, 'not_found', 'Endpoint not found')
      const url = new URL(path, 'http://localhost')
      const pathname = url.pathname
      // Authenticated by its signature alone, before any other body read or vendor, customer or session check.
      if (pathname === LIWAN_EVENTS_PATH) {
        if (!liwanEvents || method !== 'POST') throw new ApiError(404, 'not_found', 'Endpoint not found')
        const answer = await liwanEvents(await bodyBuffer(req, LIWAN_EVENTS_BODY_LIMIT), req.headers)
        return respond(res, answer.status, answer.data)
      }
      if (pathname === '/v1/invitations/accept' || pathname === '/v1/invitations/check') {
        if (method !== 'POST') return respond(res, 404, { code: 'not_found', message: 'Endpoint not found' })
        // The workspace an accept is bound to is trusted only as signed by the Nuxt server; the tenant is never read from the body.
        // The same signature covers the visitor address, so the budget below counts the visitor the edge named.
        const accept = pathname === '/v1/invitations/accept' ? await verifiedAcceptTenant(pool, req.headers, bffService) : null
        const tenant = accept?.tenant_id
        // Unsigned forwarding headers are never trusted for this public limit.
        // accept and check count separately so a page-load check never uses up the accept budget.
        const limit = INVITATION_LIMITS[pathname]!
        const visitor = accept ? accept.client_address : invitationClientAddress(req, pathname, bffService)
        const ip = `${pathname}|${clientAddressBucket(visitor)}`
        if (overLimit(ip, limit)) return respond(res, 429, { code: 'rate_limited', message: 'Too many requests' })
        if (invitationsInFlight >= 4) return respond(res, 503, { code: 'unavailable', message: INVITATION_MESSAGES.unavailable })
        invitationsInFlight++
        try {
          const response = await invitationPublicHttp(pool, { method, pathname, raw: await bodyBytes(req), setPassword, tenant })
          return respond(res, response!.status, response!.data)
        } catch (error) {
          // Fixed table only: never error text, which could carry request material.
          const known = error instanceof CommercialHttpError && error.code in INVITATION_MESSAGES
          const status = known ? (error as CommercialHttpError).status : error instanceof ApiError ? 400 : 503
          const code = known ? (error as CommercialHttpError).code as keyof typeof INVITATION_MESSAGES : status === 400 ? 'invalid_invitation' : 'unavailable'
          return respond(res, status, { code, message: INVITATION_MESSAGES[code] })
        } finally { invitationsInFlight-- }
      }
      if (pathname === FIND_WORKSPACE_PATH) {
        const answer = await workspaceLookup(method, await bodyBytes(req, FIND_WORKSPACE_BODY_LIMIT), req.headers)
        return respond(res, answer.status, answer.data)
      }
      if (isPublicSiteEndpoint(pathname)) {
        const answer = await publicSite(pathname, method, await bodyBytes(req, PUBLIC_CONTACT_BODY_LIMIT), req.headers)
        return respond(res, answer.status, answer.data)
      }
      if (isDemoEndpoint(pathname)) {
        if (!demo) throw new ApiError(404, 'not_found', 'Endpoint not found')
        const answer = await demo(pathname, method, await bodyBytes(req, DEMO_BODY_LIMIT), req.headers)
        return respond(res, answer.status, answer.data)
      }
      let upload: { content: Buffer; media_type: string | undefined } | undefined
      if (method === 'POST' && RECEIPT_UPLOAD_PATH.test(pathname)) {
        assertReceivable(req, config)
        if (uploadsInFlight >= MAX_UPLOADS_IN_FLIGHT) throw new ApiError(503, 'unavailable', 'Too many uploads in progress')
        uploadsInFlight++
        try { upload = { content: await uploadBody(req, res, deps?.uploadDeadlineMs ?? UPLOAD_BODY_DEADLINE_MS), media_type: req.headers['content-type'] } } finally { uploadsInFlight-- }
      }
      const raw = upload ? '' : await bodyBytes(req)
      const adminResponse = await adminAuthHttp(pool, config, { webauthn: deps?.webauthn ?? defaultWebAuthn }, { method, pathname, path, raw, headers: req.headers, remoteAddress: req.socket.remoteAddress })
      if (adminResponse) {
        if (adminResponse.data !== undefined) return respond(res, adminResponse.status, adminResponse.data)
        res.writeHead(adminResponse.status, { 'cache-control': 'no-store' })
        return res.end()
      }
      const customerResponse=await customerHttp(pool,config,{method,path,raw,headers:req.headers},paymentRuntime)
      if(customerResponse)return respond(res,customerResponse.status,customerResponse.data)
      const eventResponse=await paymentEventsHttp(pool,{method,pathname,raw,headers:req.headers},paymentRuntime)
      if(eventResponse)return respond(res,eventResponse.status,eventResponse.data)
      const platformResponse=await platformHttp(pool,config.platform,{method,pathname,path,raw,headers:req.headers,remoteAddress:req.socket.remoteAddress})
      if(platformResponse)return respond(res,platformResponse.status,platformResponse.data)
      const auth = await authorize(pool, req, upload?.content ?? raw, config)
      const accountsResponse = await accountsHttp(pool, { method, pathname, raw, auth, requireCapability, fail: (status, code) => new ApiError(status, code, code) })
      if (accountsResponse) {
        if (accountsResponse.data !== undefined) return respond(res, accountsResponse.status, accountsResponse.data)
        res.writeHead(accountsResponse.status, { 'cache-control': 'no-store' })
        return res.end()
      }
      const leadsResponse = await leadsHttp(pool, { method, pathname, search: url.search, raw, auth, requireCapability, fail: (status, code) => new ApiError(status, code, code) })
      if (leadsResponse) return respond(res, leadsResponse.status, leadsResponse.data)
      const aiProviderResponse = await aiProviderHttp(pool, config, { method, pathname, raw, auth, requireCapability, fail: (status, code) => new ApiError(status, code, code) })
      if (aiProviderResponse) return respond(res, aiProviderResponse.status, aiProviderResponse.data)
      const commercialInput={method,pathname,search:url.search,raw,issuer:vendorActorIssuer(config.installationId),actor:auth.actor,capabilities:auth.capabilities,stepUpFresh:auth.stepUpFresh,clientAddress:vendorClientAddress(req.headers),upload}
      const invitationResponse = await invitationVendorHttp(pool, commercialInput)
      if (invitationResponse) return respond(res, invitationResponse.status, invitationResponse.data)
      let commercialResponse: { status: number; data: unknown; file?: ReceiptFile } | null
      try { commercialResponse=await commercialHttp(pool,commercialInput,config.billingSource?.mapping) }
      catch(e){if(!(e instanceof CommercialHttpError)||e.code!=='not_found')throw e;commercialResponse=await routesB(pool,commercialInput,url,paymentRuntime);if(!commercialResponse)throw e}
      if (commercialResponse?.file) return respondFile(res, commercialResponse.file)
      if (commercialResponse) return respond(res,commercialResponse.status,commercialResponse.data)
      if (method === 'POST' && pathname === '/v1/shared/tenants') {
        requireCapability(auth, 'vendor.tenants.manage')
        requireCapability(auth, 'vendor.operations.run')
        const result = await onboardSharedTenant(pool, config, {issuer:vendorActorIssuer(config.installationId),actorUid:auth.actor}, parseJson(raw, sharedOnboardingRequestSchema))
        return respond(res, result.replay ? 200 : 202, result)
      }
      const sharedProgress = pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/provisioning$`))
      if (method === 'GET' && sharedProgress) {
        requireCapability(auth, 'vendor.read')
        return respond(res, 200, await sharedProvisioningProgress(pool,sharedProgress[1]!))
      }
      // The backups of one workspace for the console: ids, times, names and states only (see shared/backup-list.ts).
      // Starting one (`POST .../jobs`, operation backup) takes the capture while the shared Odoo service keeps running:
      // nothing is stopped, so a failed capture leaves no service to recover (tools/shared_saas_lifecycle/odoo_backup.py, `capture`).
      const sharedBackups = pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/backups$`))
      if (method === 'GET' && sharedBackups) {
        requireCapability(auth, 'vendor.read')
        if (process.env.LIWAN_TENANCY_MODE !== 'shared') throw new ApiError(503, 'shared_execution_unavailable', 'Shared runtime is unavailable')
        const backups = await listSharedBackups(pool, sharedBackups[1]!)
        if (!backups) throw new ApiError(404, 'not_found', 'Workspace not found')
        return respond(res, 200, sharedBackupListSchema.parse(backups))
      }
      const publication=pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/restore-publications/(${UUID})$`))
      if(publication && (method==='GET'||method==='POST')){
        if(process.env.LIWAN_TENANCY_MODE!=='shared'||!config.sharedRuntimeConfigPath)throw new ApiError(503,'shared_execution_unavailable','Shared runtime is unavailable')
        if(method==='GET'){
          requireCapability(auth,'vendor.read')
          return respond(res,200,await restorePublication(pool,publication[1]!,publication[2]!))
        }
        requireCapability(auth,'vendor.operations.run');requireCapability(auth,'vendor.tenants.manage')
        const input=parseJson(raw,reasonRequestSchema)
        const result=await requestRestorePublication(pool,loadSharedRuntimeConfig(config.sharedRuntimeConfigPath),{issuer:vendorActorIssuer(config.installationId),actorUid:auth.actor},publication[1]!,publication[2]!,input.reason)
        return respond(res,result.status==='queued'?202:200,result)
      }
      const sharedRecover = pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/jobs/(${UUID})/recover$`))
      if (method === 'POST' && sharedRecover) {
        requireCapability(auth, 'vendor.operations.run')
        requireStepUp(auth)
        if (process.env.LIWAN_TENANCY_MODE !== 'shared') throw new ApiError(503, 'shared_execution_unavailable', 'Shared runtime is unavailable')
        const result = await requestSharedJobRecovery(pool, sharedRecover[1]!, sharedRecover[2]!, { issuer: vendorActorIssuer(config.installationId), actorUid: auth.actor }, parseJson(raw, reasonRequestSchema).reason)
        return respond(res, result.replay ? 200 : 202, result)
      }
      const sharedAbandon = pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/jobs/(${UUID})/abandon$`))
      if (method === 'POST' && sharedAbandon) {
        requireCapability(auth, 'vendor.operations.run')
        requireStepUp(auth)
        if (process.env.LIWAN_TENANCY_MODE !== 'shared') throw new ApiError(503, 'shared_execution_unavailable', 'Shared runtime is unavailable')
        const input = parseJson(raw, abandonJobRequestSchema)
        if (input.confirm_job_id !== sharedAbandon[2]) throw new ApiError(422, 'confirmation_mismatch', 'The confirmation does not name this job', 'confirm_job_id')
        const result = await requestSharedJobAbandon(pool, sharedAbandon[1]!, sharedAbandon[2]!, { issuer: vendorActorIssuer(config.installationId), actorUid: auth.actor }, input.reason)
        return respond(res, result.replay ? 200 : 202, result)
      }
      const realProgress=pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/jobs/(${UUID})$`))
      const realApproval=pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/restore-approvals$`))
      if((method==='GET' && realProgress)||(method==='POST' && realApproval)){
        if(process.env.LIWAN_TENANCY_MODE!=='shared'||!config.sharedRuntimeConfigPath)throw new ApiError(503,'shared_execution_unavailable','Shared runtime is unavailable')
        const runtime=loadSharedRuntimeConfig(config.sharedRuntimeConfigPath)
        if(realProgress){requireCapability(auth,'vendor.read');return respond(res,200,await odooJobProgress(pool,realProgress[1]!,realProgress[2]!))}
        requireCapability(auth,'vendor.operations.run')
        return respond(res,201,sharedRestoreApprovalSchema.parse(await approveOdooRestore(pool,runtime,{issuer:vendorActorIssuer(config.installationId),actorUid:auth.actor},realApproval![1]!,parseJson(raw,sharedRestoreApprovalRequestSchema))))
      }
      const tenantStorage = pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/storage$`))
      if (tenantStorage && ['GET', 'POST'].includes(method)) {
        if (!config.tenantStorageEnabled) throw new ApiError(503, 'tenant_storage_unavailable', 'Tenant storage is not enabled')
        if (method === 'GET') { requireCapability(auth, 'vendor.read'); return respond(res, 200, { storage: await readTenantStorage(pool, tenantStorage[1]!) }) }
        requireCapability(auth, 'vendor.operations.run')
        const input = parseJson(raw, z.strictObject({ operation: z.enum(['ensure', 'rotate']), reason: z.string().trim().min(3).max(1000) }))
        try { await requestTenantStorage(pool, tenantStorage[1]!, input.operation, { issuer: vendorActorIssuer(config.installationId), actorUid: auth.actor }, input.reason) }
        catch (error) {
          if (error instanceof Error && error.message === 'tenant_operations_unavailable') throw new ApiError(409, 'tenant_operations_unavailable', 'Tenant is not ready for storage')
          if (error instanceof Error && error.message === 'tenant_storage_not_ready') throw new ApiError(409, 'tenant_storage_not_ready', 'Tenant has no stored storage key to rotate; run ensure first')
          throw error
        }
        return respond(res, 202, { state: 'queued' })
      }
      const sharedQueue = pathname.match(new RegExp(`^/v1/shared/tenants/(${UUID})/jobs$`))
      if (method === 'POST' && sharedQueue) {
        requireCapability(auth, 'vendor.operations.run')
        if (process.env.LIWAN_TENANCY_MODE !== 'shared' || !config.tenantRegistryPath) throw new ApiError(503, 'shared_execution_unavailable', 'Shared queue is not configured')
        const input = parseJson(raw, z.strictObject({ reason: z.string().trim().min(3).max(1000), job: z.unknown() }))
        // Restore callers supply only the approval ID; binding, backup and
        // target are derived server-side from the durable approval authority.
        const rawJob = input.job ?? null
        const operation = rawJob && typeof rawJob === 'object' && !Array.isArray(rawJob) ? (rawJob as { operation?: unknown }).operation : undefined
        const job = operation === 'restore'
          ? parseJson(JSON.stringify(rawJob), restoreRequestSchema)
          : parseJson(JSON.stringify(rawJob), z.strictObject({
              schemaVersion: z.literal(1), requestId: z.uuid(), operation: z.enum(['provision','backup']),
            }))
        const result = await enqueueSharedJob(pool, sharedQueue[1]!, { issuer: vendorActorIssuer(config.installationId), actorUid: auth.actor }, job, input.reason)
        return respond(res, result.replay ? 200 : 202, result)
      }
      if (method === 'POST' && ['/v1/registry/mutations', '/v1/registry/recover'].includes(pathname)) {
        requireCapability(auth, 'vendor.tenants.manage')
        requireStepUp(auth)
        if (!config.tenantRegistryPath) throw new ApiError(503, 'registry_unavailable', 'Registry publication is not configured')
        const actor = { issuer: vendorActorIssuer(config.installationId), actorUid: auth.actor }
        const result = pathname === '/v1/registry/mutations'
          ? await publishRegistryMutation(pool, config.tenantRegistryPath, actor, parseJson(raw, registryMutationSchema))
          : await recoverRegistry(pool, config.tenantRegistryPath, actor, parseJson(raw, reasonRequestSchema).reason)
        return respond(res, 200, { snapshotRevision: result.snapshotRevision })
      }
      if (method === 'GET' && pathname === '/v1/context') return respond(res, 200, { enabled: true, capabilities: auth.capabilities, shared_onboarding_enabled: await sharedOnboardingEnabled(config) })
      if (method === 'GET' && pathname === '/v1/backup-status') {
        requireCapability(auth, 'vendor.read')
        return respond(res, 200, await listBackupStatus(pool, {
          page: pageFrom(url), directory: config.backupReportDir, registryPath: config.tenantRegistryPath,
          includeControl: auth.capabilities.includes('vendor.operations.run'),
        }))
      }
      if (method === 'GET' && pathname === '/v1/overview') {
        requireCapability(auth, 'vendor.read')
        const health = await overviewHealth(pool, auth)
        if (operationSource(url, ['legacy', 'all']) === 'all') return respond(res, 200, { ...await allOperationCounts(pool), health })
        const counts = await pool.query(`SELECT (SELECT count(*)::int FROM tenants) AS tenants, (SELECT count(*)::int FROM tenants WHERE status='active') AS active, (SELECT count(*)::int FROM operations WHERE status=ANY($1)) AS pending_operations, (SELECT count(*)::int FROM operations WHERE status=ANY($2)) AS failed_operations, (SELECT max(health_checked_at) FROM tenants) AS last_health_at`, [operationStatusesOf('pending'), operationStatusesOf('attention')])
        return respond(res, 200, { ...counts.rows[0], health })
      }
      if (method === 'GET' && pathname === '/v1/targets') {
        requireCapability(auth, 'vendor.tenants.manage')
        const scratchTargets = (await inventory(config)).targets
        let managedTargets: Record<string, unknown> = {}
        if (config.managedInventoryPath) {
          const managedRaw = await readInventoryFile(config.managedInventoryPath)
          const managedData = managedRaw as { schema_version?: unknown; targets?: unknown }
          if (managedData.schema_version !== 3 || !managedData.targets || typeof managedData.targets !== 'object' || Array.isArray(managedData.targets)) throw new ApiError(503, 'inventory_unavailable', 'Managed inventory is unavailable')
          managedTargets = managedData.targets as Record<string, unknown>
          if (Object.keys(managedTargets).some((id) => Object.hasOwn(scratchTargets, id))) throw new ApiError(503, 'inventory_unavailable', 'Operator inventory contains a duplicate target')
        }
        const managedItems = []
        for (const id of Object.keys(managedTargets)) {
          try {
            const lane = await resolveTargetLane(config, id, 'saas')
            if (lane.kind !== 'compose-local') throw new ApiError(503, 'inventory_unavailable', 'Managed target is not authorized')
            managedItems.push({ id, kind: 'customer' as const })
          } catch { throw new ApiError(503, 'inventory_unavailable', 'Managed target inventory is invalid') }
        }
        const items = [
          ...Object.entries(scratchTargets).map(([id, item]) => ({ id, kind: item.kind })),
          ...managedItems,
        ]
        return respond(res, 200, { items, total: items.length })
      }
      if (pathname === '/v1/tenants' && method === 'GET') {
        requireCapability(auth, 'vendor.read')
        const page = pageFrom(url)
        const q = url.searchParams.get('q')?.trim() ?? ''
        const mode = url.searchParams.get('mode') ?? ''
        if (mode && mode !== 'saas' && mode !== 'non_saas') throw new ApiError(422, 'invalid', 'Invalid commercial mode', 'mode')
        const where = `WHERE ($1='' OR name ILIKE '%'||$1||'%') AND ($2='' OR commercial_mode=$2)`
        const result = await pool.query(`SELECT ${TENANT_FIELDS}, count(*) OVER()::int AS total FROM tenants ${where} ORDER BY created_at DESC,id DESC LIMIT 25 OFFSET $3`, [q, mode, (page - 1) * 25])
        return respond(res, 200, { items: result.rows.map(({ total: _total, ...row }) => row), total: result.rows[0]?.total ?? 0 })
      }
      if (pathname === '/v1/tenants' && method === 'POST') {
        requireCapability(auth, 'vendor.tenants.manage')
        const input = parseJson(raw, tenantCreateSchema)
        const lane = await resolveTargetLane(config, input.inventory_target, input.commercial_mode)
        if (lane.kind === 'scratch' && lane.target.kind !== 'scratch') throw new ApiError(422, 'invalid', 'Select an authorized operator target', 'inventory_target')
        const data = await transaction(pool, async (client) => {
          if (input.catalog_version) {
            const catalog = await client.query('SELECT solution,source_sha256 FROM catalog_entries WHERE version=$1 AND status=$2', [input.catalog_version, 'published'])
            if (!catalog.rowCount) throw new ApiError(422, 'invalid', 'Catalog version is not published', 'catalog_version')
            if (!(catalog.rows[0].solution?.tiers as Array<{id:string}> | undefined)?.some((tier) => tier.id === input.catalog_tier)) throw new ApiError(422, 'invalid', 'Catalog tier is not published', 'catalog_tier')
            if (lane.kind === 'compose-local' && (input.catalog_version !== lane.catalogVersion || `sha256:${catalog.rows[0].source_sha256}` !== lane.catalogSha256)) throw new ApiError(422, 'invalid', 'Published catalog does not match managed target release', 'catalog_version')
          }
          try {
            const created = await client.query(`INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,operations_enabled) VALUES($1,$2,$3,$4,$5,$6,$7,$8) RETURNING ${TENANT_FIELDS}`, [randomUUID(), input.name, input.commercial_mode, input.hosting_model, input.inventory_target, input.catalog_version ?? null, input.catalog_tier ?? null, input.commercial_mode === 'saas'])
            await audit(client, auth.actor, 'tenant.registered', created.rows[0].id, input.reason)
            return created.rows[0]
          } catch (error) { if ((error as { code?: string }).code === '23505') throw new ApiError(409, 'conflict', 'Inventory target is already registered'); throw error }
        })
        return respond(res, 201, data)
      }
      const tenantMatch = pathname.match(new RegExp(`^/v1/tenants/(${UUID})$`))
      if (tenantMatch && method === 'GET') {
        requireCapability(auth, 'vendor.read')
        const result = await pool.query(`SELECT ${TENANT_FIELDS} FROM tenants WHERE id=$1`, [tenantMatch[1]])
        if (!result.rowCount) throw new ApiError(404, 'not_found', 'Installation not found')
        return respond(res, 200, { ...result.rows[0], available_operations: await availableTenantOperations(pool, config, result.rows[0]) })
      }
      const grantMatch = pathname.match(new RegExp(`^/v1/tenants/(${UUID})/operations-grant$`))
      if (grantMatch && method === 'POST') {
        requireCapability(auth, 'vendor.tenants.manage')
        const input = parseJson(raw, operationsGrantSchema)
        const result = await transaction(pool, async (client) => {
          const row = await client.query(`UPDATE tenants SET operations_enabled=$1 WHERE id=$2 AND status NOT IN ('deleting','deleted') RETURNING ${TENANT_FIELDS}`, [input.enabled, grantMatch[1]])
          if (!row.rowCount) {
            // A workspace that is being or has been deleted never gets its operations back through this route.
            if ((await client.query('SELECT 1 FROM tenants WHERE id=$1', [grantMatch[1]])).rowCount) throw new ApiError(409, 'tenant_retiring', 'The workspace is being deleted')
            throw new ApiError(404, 'not_found', 'Installation not found')
          }
          // Read after the update took the row, so a hand-over that landed first is seen; the refusal rolls the update back.
          // A route that is only off (a workspace still onboarding has one) keeps its switch, as `setOperationsSwitch` does.
          const refusal = await disabledRouteRefusal(client, grantMatch[1]!)
          if (refusal === 'tenant_hosted_elsewhere') throw new ApiError(409, refusal, 'The workspace is hosted elsewhere')
          await audit(client, auth.actor, input.enabled ? 'tenant.operations.enabled' : 'tenant.operations.disabled', grantMatch[1], input.reason)
          return row.rows[0]
        })
        // The grant has committed. A now-unavailable inventory must not turn
        // that committed write into an apparent failed request or grant actions.
        let availableOperations: string[] = []
        try { availableOperations = await availableTenantOperations(pool, config, result) } catch { /* fail closed */ }
        return respond(res, 200, { ...result, available_operations: availableOperations })
      }
      const tenantOpMatch = pathname.match(new RegExp(`^/v1/tenants/(${UUID})/operations$`))
      if (tenantOpMatch && method === 'POST') {
        requireCapability(auth, 'vendor.operations.run')
        const input = parseJson(raw, operationRequestSchema)
        const result = await enqueue(pool, config, auth, tenantOpMatch[1], input)
        return respond(res, result.status, result.data)
      }
      if (pathname === '/v1/operations' && method === 'GET') {
        requireCapability(auth, 'vendor.read')
        const page = pageFrom(url)
        const tenantId = url.searchParams.get('tenant_id') ?? ''
        if (tenantId && !new RegExp(`^${UUID}$`).test(tenantId)) throw new ApiError(422, 'invalid', 'Invalid tenant', 'tenant_id')
        const status = url.searchParams.get('status')
        const parsedStatus = status === null ? null : operationListStatusSchema.safeParse(status)
        if (parsedStatus && !parsedStatus.success) throw new ApiError(422, 'invalid', 'Invalid operation status', 'status')
        const statuses = parsedStatus ? operationStatusesOf(parsedStatus.data) : null
        if (operationSource(url, ['legacy', 'all']) === 'all') return respond(res, 200, await allOperations(pool, tenantId, page, statuses))
        const result = await pool.query(`SELECT ${OP_FIELDS},count(*) OVER()::int AS total FROM operations WHERE ($1='' OR tenant_id=$1::uuid) AND ($3::text[] IS NULL OR status=ANY($3)) ORDER BY created_at DESC,id DESC LIMIT 25 OFFSET $2`, [tenantId, (page - 1) * 25, statuses])
        return respond(res, 200, { items: await withTenantLabels(pool, result.rows.map(({ total: _total, ...row }) => row)), total: result.rows[0]?.total ?? 0 })
      }
      const opMatch = pathname.match(new RegExp(`^/v1/operations/(${UUID})$`))
      if (opMatch && method === 'GET') {
        requireCapability(auth, 'vendor.read')
        if (operationSource(url, ['legacy', 'shared']) === 'shared') {
          const operation = await sharedOperationDetail(pool, opMatch[1])
          if (!operation) throw new ApiError(404, 'not_found', 'Operation not found')
          return respond(res, 200, operation)
        }
        return respond(res, 200, await operationDetail(pool, opMatch[1]))
      }
      const retryMatch = pathname.match(new RegExp(`^/v1/operations/(${UUID})/retry$`))
      if (retryMatch && method === 'POST') {
        requireCapability(auth, 'vendor.operations.run')
        if (operationSource(url, ['legacy', 'shared']) === 'shared') throw new ApiError(422, 'retry_forbidden', 'Shared operations cannot be retried here')
        const input = parseJson(raw, retryRequestSchema)
        const old = await pool.query('SELECT tenant_id,type,status FROM operations WHERE id=$1', [retryMatch[1]])
        if (!old.rowCount) throw new ApiError(404, 'not_found', 'Operation not found')
        if (old.rows[0].status !== 'failed' || !['tenant.inspect','health'].includes(old.rows[0].type)) throw new ApiError(422, 'retry_forbidden', 'Only a failed read operation can be retried')
        const result = await enqueue(pool, config, auth, old.rows[0].tenant_id, { type: old.rows[0].type, request_id: input.request_id, reason: input.reason })
        return respond(res, result.status, result.data)
      }
      if (pathname === '/v1/catalog' && method === 'GET') {
        requireCapability(auth, 'vendor.read')
        const result = await pool.query('SELECT id,version,status,solution,created_at,published_at FROM catalog_entries ORDER BY created_at DESC')
        // Who imported and who published, in one query for the whole page: a vendor account resolves to its display
        // name, any other actor (the operator) stays as stored.
        const events = result.rowCount
          ? await pool.query(`SELECT DISTINCT ON (a.subject,a.action) a.subject,a.action,COALESCE(v.display_name,a.actor) AS actor
              FROM audit_events a LEFT JOIN vendor_accounts v ON a.actor='account:'||v.id
              WHERE a.subject=ANY($1::text[]) AND a.action IN ('catalog.imported','catalog.publish')
              ORDER BY a.subject,a.action,a.created_at DESC,a.id DESC`, [result.rows.map(row => String(row.id))])
          : { rows: [] }
        const actors = new Map(events.rows.map(row => [`${row.subject}:${row.action}`, String(row.actor)]))
        return respond(res, 200, {
          items: result.rows.map(row => ({ ...row, imported_by: actors.get(`${row.id}:catalog.imported`) ?? null, published_by: actors.get(`${row.id}:catalog.publish`) ?? null })),
          total: result.rowCount,
        })
      }
      const catalogMatch = pathname.match(new RegExp(`^/v1/catalog/(${UUID})/publish$`))
      if (catalogMatch && method === 'POST') {
        requireCapability(auth, 'vendor.catalog.manage')
        const input = parseJson(raw, reasonRequestSchema)
        requireStepUp(auth)
        const id = catalogMatch[1]
        const current = await pool.query('SELECT status,source_sha256,version FROM catalog_entries WHERE id=$1', [id])
        if (!current.rowCount) throw new ApiError(404, 'not_found', 'Catalog entry not found')
        if (current.rows[0].status !== 'validated') throw new ApiError(409, 'conflict', 'Catalog transition is unavailable')
        // A8: publish re-checks the source, not only import. An entry stored from a catalog file that has since
        // changed, or from an earlier catalog that is no longer the publishable one, would publish a version that sells
        // nothing (or the wrong thing); refuse it with the same code the import uses.
        let source
        try { source = await requirePublishableSource(config.repositoryRoot, current.rows[0].source_sha256) }
        catch { throw new ApiError(409, 'catalog_source_not_publishable', 'Catalog source is no longer publishable; import a new version') }
        // Validation may be long past and the repository can have moved on: re-run the check so a stale or broken
        // catalog is never published, and let the row stay exactly as it is.
        try { await runCatalogCheck(config) }
        catch { throw new ApiError(422, 'catalog_invalid', 'Trusted catalog validation failed') }
        const candidateSolution = JSON.parse(source.bytes.toString('utf8')) as Record<string, unknown>
        const currentVersion = String(current.rows[0].version)
        const result = await transaction(pool, async (client) => {
          await assertCatalogCompatible(client, candidateSolution, currentVersion)
          const row = await client.query("UPDATE catalog_entries SET status='published',published_at=now() WHERE id=$1 AND status='validated' RETURNING id,version,status,solution,created_at,published_at", [id])
          if (!row.rowCount) throw new ApiError(409, 'conflict', 'Catalog changed concurrently')
          await audit(client, auth.actor, 'catalog.publish', id, input.reason)
          return row.rows[0]
        })
        return respond(res, 200, result)
      }
      if (pathname === '/v1/audit' && method === 'GET') {
        requireCapability(auth, 'vendor.audit.read')
        const query = auditListQuerySchema.safeParse(Object.fromEntries(url.searchParams))
        if (!query.success) throw new ApiError(422, 'invalid', 'Invalid audit filter', String(query.error.issues[0]?.path[0] ?? 'query'))
        return respond(res, 200, await listAudit(pool, query.data))
      }
      throw new ApiError(404, 'not_found', 'Endpoint not found')
    } catch (error) {
      const known = error instanceof Error && ['shared_job_unavailable','shared_backup_unavailable','shared_restore_approval_unavailable','shared_artifact_mismatch','backup_format_retired','shared_job_forbidden','tenant_operations_unavailable','restore_target_reserved','shared_replay_forbidden','shared_onboarding_forbidden','idempotency_conflict','published_catalog_missing','catalog_tier_missing','shared_adapter_unavailable','shared_onboarding_missing','shared_job_not_recoverable','shared_job_not_abandonable','shared_reconciliation_required','tenant_unavailable','workspace_slug_unavailable'].includes(error.message) ? new ApiError(error.message.endsWith('forbidden') ? 403 : error.message === 'shared_adapter_unavailable' ? 503 : error.message === 'shared_onboarding_missing' ? 404 : 409,error.message,'Shared onboarding request rejected') : null
      const failure = error instanceof UnsupportedRecoveryOperation || error instanceof UnsupportedAbandonOperation ? new ApiError(409, error.message, error.detail) : known ?? (error instanceof z.ZodError ? new ApiError(422,'invalid','Invalid request body',String(error.issues[0]?.path[0]??'body')) : error instanceof ApiError ? error : error instanceof RegistryError ? new ApiError(error.status, error.code, 'Registry operation rejected') : new ApiError(503, 'service_unavailable', 'Control service is unavailable'))
      if (error instanceof CatalogGateError) return respond(res, error.status, catalogGatePayload(error))
      if (error instanceof CommercialHttpError) {
        const affectedCount = error.issues.find(i => i.affected_count !== undefined)?.affected_count
        return respond(res, error.status, {
          code: error.code,
          message: error.code,
          ...(error.field ? { field: error.field } : {}),
          ...(error.issues.length ? { issues: error.issues } : {}),
          ...(Object.keys(error.detail).length ? { detail: error.detail } : {}),
          ...(affectedCount !== undefined ? { affected_count: affectedCount } : {}),
        })
      }
      return respond(res, failure.status, { code: failure.code, message: failure.message, ...(failure.field ? { field: failure.field } : {}) })
    }
  }
  const server = config.tls ? createHttpsServer(config.tls, handler) : createServer(handler)
  return server
}
