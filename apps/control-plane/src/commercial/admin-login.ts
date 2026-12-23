import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import type { Pool } from 'pg'
import { CommercialHttpError } from './lifecycle.js'
import { enqueueOutbox, leaseOutboxRow, completeOutbox, deferOutbox } from './outbox.js'
import { assertManagerReachable, withTenantInvitationLock } from './invitations.js'
import { invalidateDeletionCode, lockCustomerDeletion } from './tenant-deletion.js'
import { assertCustomerNotRetiring } from './tenant-deletion-read.js'
import { isTenantHost, workspaceCard, workspaceOrigin, type ReturnOrigin } from './return-origin.js'
import type { MailAdapter } from './mail-adapter.js'
import { englishWorkspaceName, sendMail, type MailBlock, type MailContent } from './mail-layout.js'

export const ADMIN_LOGIN_NOTICE_KIND = 'admin_login.notice'
/** The same address rule the vendor's customer creation uses (the vendor is trusted with any valid address).
 *  `dry_run` only reports what the change would meet, so the console can warn before the vendor confirms; it needs no reason and writes nothing. */
export const adminLoginChangeSchema = z.strictObject({ admin_login: z.email().max(100), reason: z.string().trim().min(3).max(1000).optional(), dry_run: z.boolean().optional() })
  .refine(body => body.dry_run === true || body.reason !== undefined, { path: ['reason'] })
export const ADMIN_LOGIN_CHANGED_ACTION = 'customer.admin_login_changed'

type NoticePayload = { customer_id: string; role: 'previous' | 'new'; to: string; previous: string; current: string }

export type AdminLoginChange = { customer_id: string; admin_login: string; reason: string; actor: string; client_address: string | null }
export type AdminLoginChangeResult = { admin_login: string; previous_admin_login: string | null; deletion_code_invalidated: boolean }
/** What a change would meet: how many OTHER customers already hold the address (nothing prevents it, but "find my workspace" then lists them all to that mailbox). */
export type AdminLoginPreview = { other_customers_with_address: number }

const activated = async (c: Pick<Pool, 'query'>, tenantId: string) =>
  (await c.query('SELECT EXISTS (SELECT 1 FROM admin_invitations WHERE tenant_id=$1 AND consumed_at IS NOT NULL) AS activated', [tenantId])).rows[0].activated === true

async function workspaceOf(pool: Pick<Pool, 'query'>, customerId: string): Promise<string> {
  const found = (await pool.query('SELECT tenant_id FROM customers WHERE id=$1', [customerId])).rows[0]
  if (!found) throw new CommercialHttpError('not_found', 404)
  if (!found.tenant_id) throw new CommercialHttpError('no_workspace', 409)
  return found.tenant_id
}

/** Refuses a workspace whose address cannot be changed: one that is being or has been deleted, one whose manager is not this control plane's
 *  (`assertManagerReachable`, which `lock` is for), and one whose manager has not accepted an invitation yet. Until then the address was fixed at provisioning (the first Odoo manager carries it), so a
 *  new address could never accept an invitation. */
async function assertChangeable(c: Pick<Pool, 'query'>, customerId: string, tenantId: string, lock = false): Promise<void> {
  await assertCustomerNotRetiring(c, customerId)
  await assertManagerReachable(c, tenantId, lock)
  if (!await activated(c, tenantId)) throw new CommercialHttpError('workspace_not_activated', 409)
}

export async function previewAdminLogin(pool: Pool, customerId: string, admin_login: string): Promise<AdminLoginPreview> {
  await assertChangeable(pool, customerId, await workspaceOf(pool, customerId))
  const others = (await pool.query('SELECT count(*)::int AS n FROM customers WHERE id<>$1 AND lower(admin_login)=$2', [customerId, admin_login.trim().toLowerCase()])).rows[0].n
  return { other_customers_with_address: others }
}

/**
 * Changes the address that receives every control-plane mail for the customer's activated workspace (billing, trial, cancellation and
 * deletion notices, the manager's own invitation requests, and the workspace onboarding address the password setter checks), under the tenant's invitation lock so it cannot interleave with an issue or a
 * self re-issue. It never touches the workspace itself: no Odoo user, password or login changes, so the new person must already hold an
 * account there. A workspace that `assertChangeable` refuses has nothing written.
 *
 * Mail that is queued but not yet sent reads the address when it is sent, so it follows the change; a deletion code already mailed to
 * the old address is killed; every unused invitation to the old address is revoked. Both addresses are told.
 */
export async function changeAdminLogin(pool: Pool, input: AdminLoginChange): Promise<AdminLoginChangeResult> {
  const tenantId = await workspaceOf(pool, input.customer_id)
  const next = input.admin_login.trim().toLowerCase()
  return withTenantInvitationLock(pool, tenantId, async c => {
    // The deletion takes this lock before any row of the customer or its tenant; so does the change, which invalidates its code below.
    await lockCustomerDeletion(c, input.customer_id)
    await assertChangeable(c, input.customer_id, tenantId, true)
    const customer = (await c.query('SELECT name,admin_login FROM customers WHERE id=$1 FOR UPDATE', [input.customer_id])).rows[0]
    const previous: string | null = customer.admin_login
    if (previous?.toLowerCase() === next) throw new CommercialHttpError('admin_login_unchanged', 409)
    await c.query('UPDATE customers SET admin_login=$2 WHERE id=$1', [input.customer_id, next])
    // The onboarding keeps the address the first manager was provisioned with: the password setter and the console's workspace read it, so it moves with the address on record.
    await c.query('UPDATE shared_onboardings SET admin_login=$2 WHERE control_tenant_id=$1', [tenantId, next])
    if (previous) await c.query('UPDATE admin_invitations SET revoked_at=now() WHERE tenant_id=$1 AND admin_login=$2 AND consumed_at IS NULL AND revoked_at IS NULL', [tenantId, previous])
    const deletionCodeInvalidated = await invalidateDeletionCode(c, { actor: input.actor, client_address: input.client_address }, input.customer_id, input.reason)
    await c.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), input.actor, ADMIN_LOGIN_CHANGED_ACTION, input.customer_id, input.reason, JSON.stringify({
        previous_admin_login: previous, admin_login: next, tenant_id: tenantId, deletion_code_invalidated: deletionCodeInvalidated, client_address: input.client_address })])
    const change = randomUUID()
    for (const [role, to] of [['previous', previous], ['new', next]] as const) {
      if (!to) continue
      await enqueueOutbox(c, { kind: ADMIN_LOGIN_NOTICE_KIND, aggregate_id: input.customer_id, dedupe_key: `${change}:${role}`,
        payload: { customer_id: input.customer_id, role, to, previous: previous ?? '', current: next } satisfies NoticePayload })
    }
    return { admin_login: next, previous_admin_login: previous, deletion_code_invalidated: deletionCodeInvalidated }
  })
}

/** The notice to the previous or the new address. It carries no link that acts. */
export function adminLoginNotice(payload: NoticePayload, companyName: string, origin: string | null, tenantHost = false): MailContent {
  const previous = payload.previous || '-'
  const english = englishWorkspaceName(companyName, origin, tenantHost)
  const body: MailBlock = payload.role === 'previous'
    ? { type: 'p', ar: `تغيّر عنوان إشعارات حساب ${companyName} من ${payload.previous} إلى ${payload.current}، ولن تصلك الإشعارات بعد الآن.`,
        en: `The address for ${english} account notices changed from ${payload.previous} to ${payload.current}, so you will no longer receive them.` }
    : { type: 'p', ar: `صار هذا العنوان يستقبل إشعارات حساب ${companyName}: الإشعارات وفواتير الاشتراك ورمز تأكيد حذف مساحة العمل. العنوان السابق: ${previous}.`,
        en: `This address now receives account notices for ${english}: notices, subscription billing and the workspace deletion code. The previous address was ${previous}.` }
  return { title: { ar: 'تغيّر عنوان إشعارات حسابك', en: 'Your account notice address changed' }, tag: { ar: 'الحساب', en: 'Account' },
    blocks: [body, ...workspaceCard(companyName, origin),
      { type: 'note', ar: 'إن لم تكن تتوقع هذا التغيير فراسلنا فورًا.', en: 'If you did not expect this change, write to us right away.' }] }
}

/** Sends every queued change notice, each once: leased so two workers send it once, deferred with a backoff when the send fails. */
export async function sendAdminLoginNotices(pool: Pool, input: { mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  const rows = (await pool.query(`SELECT o.id,o.payload,c.name FROM commercial_outbox o JOIN customers c ON c.id::text=o.aggregate_id
    WHERE o.kind=$1 AND o.status='pending' AND o.next_attempt_at <= now() ORDER BY o.created_at,o.id LIMIT 50`, [ADMIN_LOGIN_NOTICE_KIND])).rows as { id: string; payload: NoticePayload; name: string }[]
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    if (!await leaseOutboxRow(pool, row.id)) continue
    try {
      const origin = await workspaceOrigin(input.returnOrigin, row.payload.customer_id)
      const notice = adminLoginNotice(row.payload, row.name, origin, isTenantHost(input.returnOrigin, origin))
      await sendMail(input.mail, { to: row.payload.to, message_id: `admin-login-${row.id}@liwan`, content: notice })
      await completeOutbox(pool, row.id)
      sent++
    } catch (error) { await deferOutbox(pool, row.id, error instanceof Error ? error.message.slice(0, 200) : 'admin_login_notice_failed') }
  }
  return sent
}
