import { Pool } from 'pg'
import { randomUUID, createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import type { Charge } from '@liwan/commercial-contracts'
import { loadMigrations, migrate, transaction } from '../db.js'
import { activateAgreement } from '../commercial/agreement-records.js'
import { commercialHttp } from '../commercial/http.js'
import { CommercialHttpError } from '../commercial/http-error.js'
import { paymentTokenKeyring } from '../config.js'
import { sealPaymentToken } from '../commercial/payment-token.js'

export const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) { const p = new URL(url); if (!['127.0.0.1', 'localhost', '::1'].includes(p.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(p.pathname.slice(1))) throw Error('scratch control DB required') }
export const ALL = ['vendor.read', 'vendor.catalog.manage', 'vendor.pricing.manage'] as any[]
/**
 * The engine's own fixture catalog: every application sellable, so a test can sell any of them.
 *
 * It is deliberately NOT a release file. Release composition (what release 1 actually sells) changes with an owner
 * decision, and an engine test that depended on it would fail every time the release changed for reasons that have
 * nothing to do with the engine. The release's own behaviour is covered by the `commercial-release1-*` suites.
 */
function engineSolution() {
  const tiers = [
    // The base modules carry the platform; a core tier with no modules of its own is what the enrollment path expects.
    { id: 'core', name: 'Core', modules: [],
      features: ['limit:users.limit', 'limit:storage.limit_mb', 'limit:branches.extra_limit:0', 'boolean:tasks.enabled', 'boolean:chat.enabled',
        'boolean:meetings.enabled', 'boolean:ai.enabled', 'boolean:ai.knowledge',
        'limit:ai.balance.granted:0', 'limit:ai.allowance.trial:0', 'limit:ai.allowance.monthly:0'] },
    { id: 'projects', name: 'Projects', sellable: true, modules: ['liwan_pmo'], features: ['boolean:pmo.enabled', 'boolean:pmo.change_control', 'boolean:pmo.baselines', 'boolean:pmo.evm', 'limit:projects.max_projects'] },
    { id: 'people', name: 'People', sellable: true, modules: ['liwan_hr'], features: ['boolean:hr.enabled', 'boolean:hr.recruitment', 'boolean:hr.shifts', 'boolean:hr.onboarding', 'boolean:hr.offboarding', 'boolean:hr.assets', 'boolean:hr.warnings', 'boolean:hr.insurance', 'boolean:hr.payroll', 'boolean:hr.expenses', 'boolean:hr.custody'] },
    { id: 'finance', name: 'Finance', sellable: true, modules: ['liwan_finance', 'liwan_purchase'], features: ['boolean:finance.enabled', 'boolean:purchase.enabled'] },
    { id: 'integrations', name: 'Saudi integrations', sellable: true, modules: ['liwan_integrations_sa'], features: ['boolean:integrations.enabled'] },
    { id: 'payments', name: 'Online payments', sellable: true, modules: ['liwan_payments'], features: ['boolean:payments.enabled'] },
    { id: 'crm', name: 'CRM', sellable: true, modules: ['liwan_crm'], features: ['boolean:crm.enabled', 'boolean:crm.import', 'boolean:crm.export'] },
    { id: 'appointments', name: 'Appointments', sellable: true, modules: ['liwan_appointments'], features: ['boolean:appointments.enabled'] },
    { id: 'inbox', name: 'Customer Inbox', sellable: true, modules: ['liwan_inbox'],
      features: ['boolean:inbox.enabled', 'boolean:inbox.whatsapp', 'boolean:inbox.templates', 'boolean:inbox.automation', 'boolean:inbox.flows', 'boolean:inbox.reports', 'boolean:inbox.catalog', 'boolean:inbox.campaigns', 'limit:inbox.channels', 'limit:inbox.messages_out', 'limit:inbox.campaign_recipients'] },
  ]
  return { schema_version: 3, descriptor_grammar: 'limit:key | limit:key:<int> | boolean:key', id: 'engine_fixture', name: 'Engine fixture', industry: 'none',
    base_modules: ['liwan_core', 'liwan_platform', 'liwan_api', 'liwan_documents', 'liwan_operations'], tiers }
}
/** How unpaid invoices and saved cards are treated, for the whole database; whatever `rules` leaves out is as a new installation has it. */
export async function setBillingRules(pool: Pool, rules: { grace_days?: number; auto_suspend?: boolean; auto_renew_allowed?: boolean } = {}) {
  await pool.query('UPDATE billing_settings SET grace_days=$1,auto_suspend=$2,auto_renew_allowed=$3 WHERE singleton', [rules.grace_days ?? 7, rules.auto_suspend ?? true, rules.auto_renew_allowed ?? true])
}
/** A charge that asks for nothing, for an order or a subscription revision a test writes by hand; `id` keeps one it already has. */
export async function seedCharge(db: Pick<Pool, 'query'>, subscriptionId: string, id: string = randomUUID()): Promise<string> {
  const digest = '0'.repeat(64), day = '2026-01-01'
  const charge = { id, subscription_id: subscriptionId, expected_subscription_revision: 0, currency: 'SAR', exponent: 2, lines: [], subtotal_minor: 0, tax_minor: 0, total_minor: 0, effective_date: day, period: { start: day, end: day }, recurring_total_minor: 0, digest }
  await db.query("INSERT INTO charges(id,customer_id,payload,digest) SELECT $1,customer_id,$3::jsonb||jsonb_build_object('customer_id',customer_id),$4 FROM subscriptions WHERE id=$2 ON CONFLICT(id) DO NOTHING", [id, subscriptionId, JSON.stringify(charge), digest])
  return id
}
/** A charge of one month that asks for these lines, for an invoice a test issues by hand. `total` is their sum unless it is named. */
export function chargeOfLines(source: string, lines: { kind: Charge['lines'][number]['kind']; minor: number; quantity?: number }[], total?: number): Charge {
  const start = '2026-01-01', end = '2026-02-01'
  const sum = (tax: boolean) => lines.reduce((all, l) => (l.kind === 'tax') === tax ? all + l.minor : all, 0)
  return { id: randomUUID(), customer_id: randomUUID(), subscription_id: null, expected_subscription_revision: 0, currency: 'SAR', exponent: 2,
    lines: lines.map(l => ({ key: l.kind, kind: l.kind, description: l.kind, quantity: l.quantity ?? 1, amount_minor: l.minor, period_start: start, period_end: end, source_id: source })),
    subtotal_minor: sum(false), tax_minor: sum(true), total_minor: total ?? sum(false) + sum(true), effective_date: start, period: { start, end }, recurring_total_minor: sum(false) + sum(true), digest: '0'.repeat(64) }
}
/** The release every agreement and entitlement a test writes by hand names; the newest one, made when the database has none. */
export async function seedRelease(db: Pick<Pool, 'query'>): Promise<string> {
  const found = (await db.query('SELECT id FROM catalog_releases ORDER BY created_at DESC,id LIMIT 1')).rows[0]
  if (found) return found.id
  const entry = randomUUID(), id = randomUUID(), digest = 'c'.repeat(64)
  await db.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published','{}',$3)", [entry, `seed-${entry}`, digest])
  await db.query("INSERT INTO catalog_releases(id,catalog_version,source_digest,artifact_digest,applications,created_at) VALUES($1,$2,$3,$3,'[]','2020-01-01')", [id, `seed-${entry}`, digest])
  return id
}
/** The agreement in force of a subscription whose revisions a test writes by hand: one for all of them, or one of its own in another `status`. */
export async function seedAgreement(db: Pick<Pool, 'query'>, subscriptionId: string, { status = 'active', recurring_minor = 0 }: { status?: 'active' | 'issued'; recurring_minor?: number } = {}): Promise<string> {
  const customer = (await db.query('SELECT customer_id FROM subscriptions WHERE id=$1', [subscriptionId])).rows[0].customer_id
  const found = (await db.query('SELECT id FROM agreements WHERE customer_id=$1 AND status=$2', [customer, status])).rows[0]
  if (found) return found.id
  const id = randomUUID()
  await db.query(`INSERT INTO agreements(id,customer_id,version,origin,digest,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,term_months,recurring_minor,setup_fee_minor,currency,exponent,starts,status,issued_at)
    VALUES($1,$2,(SELECT COALESCE(max(version),0)+1 FROM agreements WHERE customer_id=$2),'conversion',$3,$4,3,10240,0,0,'month',1,12,$5,0,'SAR',2,'now',$6,now())`, [id, customer, '0'.repeat(64), await seedRelease(db), recurring_minor, status])
  return id
}
/** Puts the agreement of what a subscription runs in force, for a test that writes the delivery by hand. `id` is the subscription's or its customer's. */
export async function settleAgreement(db: Pick<Pool, 'query'>, id: string): Promise<void> {
  await activateAgreement(db, (await db.query('SELECT r.agreement_id FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE $1 IN (s.id,s.customer_id)', [id])).rows[0].agreement_id, 'payment_received')
}
/** Extra branches of a subscription, 'Branch 1' to `count`, the first `free` of them free: running, or waiting for the delivery of `order`. */
export async function seedBranches(db: Pick<Pool, 'query'>, subscriptionId: string, { tenant = null, count, free, order = null }: { tenant?: string | null; count: number; free: number; order?: string | null }): Promise<void> {
  await db.query(`INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id,order_id)
    SELECT gen_random_uuid(),$1,$2,'Branch '||n,'extra',CASE WHEN n<=$4 THEN 'free_extra' ELSE 'paid' END,CASE WHEN $5::uuid IS NULL THEN 'active' ELSE 'pending' END,CASE WHEN $5::uuid IS NULL THEN 10+n END,$5 FROM generate_series(1,$3::int) n`, [subscriptionId, tenant, count, free, order])
}
/** Brings a database that holds no card up to the schema of release `last` and no further, for what a later file changes. */
export async function migrateThrough(pool: Pool, last: number) {
  await transaction(pool, async client => {
    await client.query('CREATE TABLE IF NOT EXISTS schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
    await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
    const applied = new Set((await client.query('SELECT version FROM schema_migrations')).rows.map(r => r.version))
    for (const [version, body] of await loadMigrations()) {
      if (version > last || applied.has(version)) continue
      await client.query(body)
      await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
    }
  })
}
export async function setup(pool: Pool, rules: Parameters<typeof setBillingRules>[1] = {}) {
  await migrate(pool)
  await setBillingRules(pool, rules)
  const solution = engineSolution()
  const version = `commercial-${randomUUID()}`
  await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)", [randomUUID(), version, solution, createHash('sha256').update(JSON.stringify(solution)).digest('hex')])
  return { version, solution }
}
export function client(pool: Pool, caps: any[] = ALL, issuer = 'commercial-test') {
  return async (method: string, path: string, body?: unknown) => {
    const [pathname, search] = path.split('?')
    try {
      const r = await commercialHttp(pool, { method, pathname: `/v1/commercial${pathname}`, search: search ? `?${search}` : '', raw: body === undefined ? '' : JSON.stringify(body), issuer, actor: 7, capabilities: caps, stepUpFresh: true })
      return { status: r!.status, body: r!.data as any }
    } catch (e) {
      if (e instanceof CommercialHttpError) return { status: e.status, body: { code: e.code, field: e.field } as any }
      throw e
    }
  }
}
export const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
export const monthly = { unit: 'month' as const, count: 1 }

/** A saved card for a customer, the way the renewal path reads it: the default active row. Display facts are fixed; only the token and status vary. */
export async function seedPaymentMethod(pool: Pool, customerId: string, token: string, over: { id?: string; status?: 'active' | 'inactive' | 'removed'; is_default?: boolean; provider?: string; mode?: string; brand?: string; last_four?: string } = {}) {
  const id = over.id ?? randomUUID()
  const { box, fingerprint } = sealPaymentToken(paymentTokenKeyring(process.env), id, token)
  await pool.query(
    `INSERT INTO payment_methods(id,customer_id,provider,mode,provider_token,token_fingerprint,brand,last_four,exp_month,exp_year,status,is_default,consent_at,consent_text_version,created_by,removed_at,removed_by)
     VALUES($1,$2,$3,$4,$5,$6,$7,$8,12,2030,$9,$10,now(),'test-v1','test',CASE WHEN $9='removed' THEN now() END,CASE WHEN $9='removed' THEN 'test' END)`,
    [id, customerId, over.provider ?? 'simulator', over.mode ?? 'simulator', box, fingerprint, over.brand ?? 'visa', over.last_four ?? '4242', over.status ?? 'active', over.is_default ?? true])
  return id
}
