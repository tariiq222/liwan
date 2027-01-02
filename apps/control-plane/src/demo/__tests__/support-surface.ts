import { randomUUID } from 'node:crypto'
import type { IncomingHttpHeaders } from 'node:http'
import type { Pool, PoolClient } from 'pg'
import { demoSignedBody, type DemoAction } from '@liwan/commercial-contracts'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import type { MailAdapter, MailMessage } from '../../commercial/mail-adapter.js'
import { CrmError, type CrmClient, type LeadForm } from '../crm-client.js'
import { createDemoCrmReadiness } from '../crm-readiness.js'
import { demoKeys, emailKey } from '../crypto.js'
import type { DemoSettings } from '../settings.js'

export const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9_]+$/.test(parsed.pathname.slice(1))) throw new Error('Requires an isolated loopback scratch database')
}

export const settings: DemoSettings = {
  secret: 'synthetic-demo-secret-'.repeat(2), maxConcurrent: 10, cooldownDays: 30, mailDailyLimit: 300,
  crmUrl: 'https://liwan.example.com', crmKey: `liwan_sk_${'a'.repeat(43)}`, crmQuoteKey: `liwan_sk_${'b'.repeat(43)}`,
}
export const keys = demoKeys(settings.secret)
export const service = { issuer: 'demo-web-test', key: 'synthetic-demo-web-key-'.repeat(2) }
export const domainSuffix = 'demo.example.com'

/** Everything the demo's surface writes; `demo_requests CASCADE` takes the sessions, handoffs, claims and quotes with it. */
export async function resetDemo(pool: Pool): Promise<void> {
  await pool.query('TRUNCATE demo_requests, demo_codes, demo_deliveries CASCADE')
  await pool.query("DELETE FROM commercial_outbox WHERE kind LIKE 'demo.%' OR (kind='vendor.alert' AND aggregate_id='demo')")
  await seedDemoCrmReady(pool)
}

/** Test worker verification; no production path accepts synthetic evidence. */
export async function seedDemoCrmReady(pool: Pool, configured: DemoSettings = settings): Promise<void> {
  const readiness = createDemoCrmReadiness({ pool, settings: configured, crm: {
    async readiness(key) { return { company_id: 1, intake_id: key === configured.crmKey ? 1 : 2, submission_purpose: key === configured.crmKey ? 'registration' : 'quote' } },
  } })
  if (!await readiness.verify(new AbortController().signal)) throw new Error('synthetic pair refused')
}

/** A mail adapter that records into `calls`; with `failing` set it refuses as a mail server would, quoting the recipient. */
export function fakeMail(calls: string[] = []) {
  const mail = {
    sent: [] as MailMessage[], failing: false,
    adapter: {
      async send(message: MailMessage) {
        calls.push('mail')
        if (mail.failing) throw new Error(`550 ${message.to} refused`)
        mail.sent.push(message)
        return { accepted: true, provider_message_id: message.message_id }
      },
    } satisfies MailAdapter,
    /** The code of the newest mail: the subject starts with it. */
    code: () => mail.sent.at(-1)!.subject.slice(0, 6),
  }
  return mail
}

/** A CRM that records into `calls`; set `failure` to make every call fail with it. The same email is the same lead. */
export function fakeCrm(calls: string[] = [], configured: Pick<DemoSettings, 'crmKey'> = settings) {
  const byEmail = new Map<string, number>()
  const crm = {
    leads: [] as { key: string; form: LeadForm }[], references: [] as { key: string; leadId: number; reference: unknown }[],
    failure: undefined as CrmError | undefined,
    readinessFailure: undefined as CrmError | undefined,
    client: {
      async readiness(key: string) {
        if (crm.readinessFailure) throw crm.readinessFailure
        return { company_id: 1, intake_id: key === configured.crmKey ? 1 : 2, submission_purpose: key === configured.crmKey ? 'registration' as const : 'quote' as const }
      },
      async submitLead(key: string, form: LeadForm): Promise<number> {
        calls.push('crm.lead')
        if (crm.failure) throw crm.failure
        crm.leads.push({ key, form })
        if (!byEmail.has(form.email)) byEmail.set(form.email, byEmail.size + 1)
        return byEmail.get(form.email)!
      },
      // Trap any accidental reintroduction of external lifecycle delivery.
      async putReference(key: string, leadId: number, reference: unknown): Promise<boolean> {
        calls.push('crm.reference')
        if (crm.failure) throw crm.failure
        crm.references.push({ key, leadId, reference })
        return true
      },
    } satisfies CrmClient & { putReference(key: string, leadId: number, reference: unknown): Promise<boolean> },
  }
  return crm
}

/** The headers and body of one request as the web server signs it. */
export function signed(action: DemoAction, body: unknown, options: { ip?: string; tenant?: string; issuer?: string; signedAs?: DemoAction } = {}): { raw: string; headers: IncomingHttpHeaders } {
  const raw = typeof body === 'string' ? body : JSON.stringify(body)
  const ip = options.ip ?? '203.0.113.10'
  const headers = signServiceRequest({
    method: 'POST', path: `/v1/customer/demo/${options.signedAs ?? action}`, body: demoSignedBody(options.signedAs ?? action, ip, options.tenant ?? '', raw),
    actor: 'anonymous', anonymous: true, key: service.key, issuer: options.issuer ?? service.issuer,
  })
  return { raw, headers: { ...headers, 'x-liwan-client-ip': ip, ...(options.tenant ? { 'x-liwan-tenant': options.tenant } : {}) } }
}

/** A form the intake has accepted, as `start` leaves it. */
export async function receivedRequest(pool: Pool, email: string, leadId = 1): Promise<{ id: string; emailKey: Buffer }> {
  const id = randomUUID(), key = emailKey(keys, email)
  await pool.query(`INSERT INTO demo_requests(id,email_key,name,company,email,mobile,lang,intake_state,lead_id)
    VALUES($1,$2,'Sara','Example Co',$3,'+966500000001','ar','received',$4)`, [id, key, email, leadId])
  return { id, emailKey: key }
}

/** An active, published demo made from `requestId`. */
export async function activeSession(client: Pick<PoolClient, 'query'>, request: { id: string; emailKey: Buffer }): Promise<{ id: string; slug: string; tenantId: string }> {
  const id = randomUUID(), hex = id.replace(/-/g, '').slice(0, 12), slug = `demo-${hex}`
  await client.query(`INSERT INTO demo_sessions(id,request_id,email_key,slug,host,state,registry_published,database_verified_at,expires_at,applied_expires_at)
    VALUES($1,$2,$3,$4,$5,'active',true,now(),date_trunc('second', now()) + interval '24 hours',date_trunc('second', now()) + interval '24 hours')`,
    [id, request.id, request.emailKey, slug, `${slug}.${domainSuffix}`])
  await client.query("INSERT INTO demo_claims(session_id,email_key,cooldown_until) VALUES($1,$2,now() + interval '30 days')", [id, request.emailKey])
  return { id, slug, tenantId: `demo_${hex}` }
}
