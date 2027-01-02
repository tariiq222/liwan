import type { PoolClient } from 'pg'
import type { Config } from '../config.js'
import type { RegistryActor } from './registry-store.js'
import { tenantRetiringSql } from '../commercial/tenant-deletion-read.js'
import { sharedJobSchema, sharedJournalSchema, sharedReceiptSchema } from '@liwan/commercial-contracts/shared'
import { assertSameBinding, businessKey, payloadDigest } from './provisioning.js'

// Object identity is a server capability; an HTTP issuer/UID cannot forge it.
const authorities = new WeakMap<RegistryActor, string>()
export function commercialEnrollmentActor(config: Config, requestId: string): RegistryActor {
  const actor = { issuer: `${config.installationId}:commercial-fulfillment`, actorUid: 1 }
  authorities.set(actor, requestId)
  return actor
}
export function isCommercialEnrollmentActor(actor: RegistryActor) { return authorities.has(actor) }
/** Single durable paid-new-order rule, reused by dispatcher SQL and locked worker/
 * onboarding/registry checks. SQL expressions are internal constants, never input.
 * No schema view/function exists: keep this predicate authoritative here. */
export function commercialEnrollmentAuthoritySql(requestId: string) {
  return `SELECT 1 FROM customers c JOIN subscriptions s ON s.customer_id=c.id JOIN orders o ON o.subscription_id=s.id
    WHERE c.enrollment_request_id::text=${requestId} AND c.admin_login IS NOT NULL AND o.kind='new'
    AND o.payment_state IN ('paid','not_required') AND NOT o.cancelled
    AND o.target_revision_id IN (s.target_revision_id,s.applied_revision_id)
    AND (c.tenant_id IS NULL OR c.tenant_id::text=${requestId}) AND (s.tenant_id IS NULL OR s.tenant_id::text=${requestId})`
}
/** SQL: the customer of the workspace named by `tenantId`, a uuid expression, has a first order that is still open. It may give the authority above
 * later, once it is paid or linked, so what cannot be undone must not be decided on the authority's absence alone. Only an order that is
 * cancelled, or whose money went back or never came, never gives it. */
export const openEnrollmentOrderSql = (tenantId: string) =>
  `EXISTS(SELECT 1 FROM customers c JOIN orders o ON o.customer_id=c.id WHERE (c.enrollment_request_id=${tenantId} OR c.tenant_id=${tenantId})
    AND o.kind='new' AND NOT o.cancelled AND o.payment_state NOT IN ('refund_pending','refunded','reversed'))`
/** The same in the caller's transaction. It holds the customer, whose lock accepting an order and issuing a replacement both take first, so none appears before the commit. */
export async function hasOpenOrder(client: PoolClient, tenantId: string): Promise<boolean> {
  await client.query('SELECT id FROM customers WHERE enrollment_request_id=$1 OR tenant_id=$1 FOR SHARE', [tenantId])
  return (await client.query(`SELECT ${openEnrollmentOrderSql('$1')} AS open`, [tenantId])).rows[0].open === true
}
/** The same authority for a workspace founded from a Liwan subscription: a customer whose subscription is bound to the tenant that the
 * billing source feeds. The subscription's status is not read, so a suspension during the build does not stop it; a workspace being
 * deleted has none. `requestId` is a uuid expression. */
export function billingSourceAuthoritySql(requestId: string) {
  return `SELECT 1 FROM billing_source_subscriptions b JOIN customers c ON c.tenant_id=b.control_tenant_id JOIN entitlement_state st ON st.control_tenant_id=b.control_tenant_id
    WHERE b.control_tenant_id=${requestId} AND c.enrollment_request_id=${requestId} AND st.source='billing_source' AND NOT ${tenantRetiringSql('c.id')}`
}
/** SQL: the billing source feeds the tenant named by `tenantId`, a uuid expression: its workspace came from a Liwan subscription. */
export const billingSourceFeedsSql = (tenantId: string) =>
  `(EXISTS(SELECT 1 FROM billing_source_subscriptions s WHERE s.control_tenant_id=${tenantId}) OR EXISTS(SELECT 1 FROM entitlement_state e WHERE e.control_tenant_id=${tenantId} AND e.source='billing_source'))`
/** Persisted service authority is provision-only and must match the linked tenant,
 * request, and original onboarding actor. An issuer suffix alone is never enough. */
export function commercialProvisionAuthoritySql() {
  return `queued.payload->>'operation'='provision' AND queued.issuer LIKE '%:commercial-fulfillment' AND queued.actor_uid=1
    AND queued.control_tenant_id::text=queued.payload->>'requestId'
    AND EXISTS (SELECT 1 FROM shared_onboardings enrollment WHERE enrollment.control_tenant_id=queued.control_tenant_id
      AND enrollment.request_id::text=queued.payload->>'requestId' AND enrollment.issuer=queued.issuer AND enrollment.actor_uid=queued.actor_uid)
    AND (EXISTS (${commercialEnrollmentAuthoritySql("queued.payload->>'requestId'")}
      AND c.tenant_id=queued.control_tenant_id AND s.tenant_id=queued.control_tenant_id)
      OR EXISTS (${billingSourceAuthoritySql('queued.control_tenant_id')}))`
}
export async function requireCommercialEnrollmentAuthority(client: PoolClient, actor: RegistryActor, tenantId?: string) {
  const requestId = authorities.get(actor)
  if (!requestId || (tenantId && tenantId !== requestId)) throw Error('commercial_enrollment_forbidden')
  const row = await client.query(`${commercialEnrollmentAuthoritySql('$1')} FOR SHARE OF c,s,o`, [requestId])
  if (!row.rowCount && !await holdsBillingSourceAuthority(client, requestId)) throw Error('commercial_enrollment_forbidden')
}
/** Locks subscription, customer and entitlement state one statement at a time, the order of every writer of the billing source: a joined
 * lock takes them in the plan's order, and the heartbeat of a build would deadlock with a pack credit. The predicate is read after the
 * locks, so it sees what the writer they waited for committed. */
async function holdsBillingSourceAuthority(client: PoolClient, requestId: string): Promise<boolean> {
  await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR SHARE', [requestId])
  await client.query('SELECT 1 FROM customers WHERE enrollment_request_id=$1 FOR SHARE', [requestId])
  await client.query('SELECT 1 FROM entitlement_state WHERE control_tenant_id=$1 FOR SHARE', [requestId])
  return Boolean((await client.query(billingSourceAuthoritySql('$1::uuid'), [requestId])).rowCount)
}
/** Reconstitute only inside the trusted worker, never from an HTTP actor. */
export function provisioningActor(config: Config, row: { issuer: string; actor_uid: number | string; request_id: string }): RegistryActor {
  return row.issuer === `${config.installationId}:commercial-fulfillment` && Number(row.actor_uid) === 1
    ? commercialEnrollmentActor(config, row.request_id)
    : { issuer: row.issuer, actorUid: Number(row.actor_uid) }
}

/** The host recovery command may recognize an existing service owner, never invent one.
 * The caller supplies its trusted local installation, and holds publication serialization.
 * Identity rows and current commercial authority stay locked until the route becomes visible. */
export async function requireCommercialRecoveryOwner(client: PoolClient, installationId: string, controlTenantId: string): Promise<void> {
  const forbidden = () => { throw Error('commercial_enrollment_forbidden') }
  const onboarding = (await client.query('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1 FOR SHARE', [controlTenantId])).rows[0]
  if (!onboarding || onboarding.control_tenant_id !== controlTenantId || onboarding.request_id !== controlTenantId
    || onboarding.issuer !== `${installationId}:commercial-fulfillment` || Number(onboarding.actor_uid) !== 1
    || onboarding.stage !== 'activating' || !onboarding.job_id || onboarding.founding_sha256 || onboarding.founding) return forbidden()
  const job = (await client.query('SELECT * FROM shared_jobs WHERE id=$1 FOR SHARE', [onboarding.job_id])).rows[0]
  const binding = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE', [controlTenantId])).rows[0]
  const tenant = (await client.query('SELECT * FROM tenants WHERE id=$1 FOR SHARE', [controlTenantId])).rows[0]
  if (!job || job.id !== onboarding.job_id || job.control_tenant_id !== controlTenantId || job.issuer !== onboarding.issuer
    || Number(job.actor_uid) !== 1 || job.state !== 'verified' || job.payload_digest !== onboarding.job_digest
    || !binding?.enabled || binding.retired || binding.control_tenant_id !== controlTenantId || binding.host !== onboarding.host
    || binding.tenant_id !== onboarding.tenant_slug || binding.database_name !== onboarding.database_name
    || !tenant || tenant.id !== controlTenantId || tenant.commercial_mode !== 'saas' || tenant.hosting_model !== 'shared_managed'
    || !tenant.operations_enabled || !['provisioning', 'active'].includes(tenant.status)) return forbidden()
  const parsed = sharedJobSchema.safeParse(job.payload), receipt = sharedReceiptSchema.safeParse(job.receipt), journal = sharedJournalSchema.safeParse(job.journal)
  if (!parsed.success || parsed.data.operation !== 'provision' || parsed.data.foundingSha256 !== undefined
    || !receipt.success || !journal.success) return forbidden()
  const payload = parsed.data, target = payload.binding
  try {
    assertSameBinding(target, receipt.data.binding)
    assertSameBinding(target, journal.data.job.binding)
  } catch (error) {
    if (error instanceof Error && error.message === 'tenant_binding_mismatch') return forbidden()
    throw error
  }
  if (payload.requestId !== controlTenantId || payloadDigest(payload) !== job.payload_digest || businessKey(payload) !== job.business_key
    || target.tenantId !== binding.tenant_id || target.database !== binding.database_name || target.filestore !== binding.filestore
    || target.registryRevision + 1 !== Number(binding.registry_revision) || receipt.data.operation !== 'provision'
    || receipt.data.payloadDigest !== job.payload_digest || receipt.data.businessKey !== job.business_key
    || receipt.data.attemptId !== job.attempt_id || journal.data.attemptId !== job.attempt_id || journal.data.stage !== 'verified'
    || journal.data.sequence !== receipt.data.sequence || payloadDigest(journal.data.job) !== job.payload_digest
    || journal.data.job.operation !== 'provision' || journal.data.job.requestId !== controlTenantId
    || journal.data.job.foundingSha256 !== undefined) return forbidden()
  const service = commercialEnrollmentActor({ installationId } as Config, controlTenantId)
  await requireCommercialEnrollmentAuthority(client, service, controlTenantId)
  // Read after the commercial locks, including the exact customer/subscription tenant links.
  if (!(await client.query(`SELECT queued.id FROM shared_jobs queued WHERE queued.id=$1 AND (${commercialProvisionAuthoritySql()})`, [job.id])).rowCount) return forbidden()
}
