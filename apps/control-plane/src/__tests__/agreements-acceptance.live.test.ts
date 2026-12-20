/** Spec 3.6 acceptance: what a customer buys flips keys and limits in a real workspace. Runs only against a scratch control
 * database and the one scratch Odoo tenant named by LIWAN_AGREEMENTS_ACCEPTANCE_DB, through the real
 * compiler, agreements, orders, usage collector and the real Python effect. The terms are fixtures. */
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { spawnSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { Pool } from 'pg'
import { fileURLToPath } from 'node:url'
import type { AgreementTerms } from '@liwan/commercial-contracts'
import { collectUsage } from '../commercial/usage-collector.js'
import { deriveSharedPolicy } from '../shared/job-store.js'
import { ALL, client, settleAgreement, url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'

const DB = process.env.LIWAN_AGREEMENTS_ACCEPTANCE_DB
const ODOO = process.env.LIWAN_AGREEMENTS_ACCEPTANCE_URL
const ready = Boolean(url && DB && ODOO && process.env.LIWAN_SCRATCH_ODOO_SHELL && /^liwan_scratch_[a-f0-9]{32}$/.test(DB ?? ''))
if (!ready) {
  throw new Error('agreements acceptance needs CONTROL_TEST_DATABASE_URL, LIWAN_AGREEMENTS_ACCEPTANCE_DB (liwan_scratch_<32 hex>), LIWAN_AGREEMENTS_ACCEPTANCE_URL and LIWAN_SCRATCH_ODOO_SHELL')
}
const repo = fileURLToPath(new URL('../../../..', import.meta.url))
const HOST = 'accept.agreements.test'

function effect(request: Record<string, unknown>) {
  const done = spawnSync('python3', ['-B', '-m', 'tools.shared_saas_lifecycle.scratch_effect'], {
    cwd: repo, input: JSON.stringify(request), encoding: 'utf8', timeout: 1_800_000,
    env: { ...process.env, LIWAN_SCRATCH_JOURNAL: process.env.LIWAN_SCRATCH_JOURNAL ?? '/private/tmp/liwan-agreements/journal' },
  })
  const line = done.stdout.trim().split('\n').at(-1) ?? '{}'
  return JSON.parse(line) as { result?: any; error_code?: string }
}
function odooShell(script: string) {
  return spawnSync(process.env.LIWAN_SCRATCH_ODOO_SHELL!, [DB!], { input: script, encoding: 'utf8', timeout: 900_000 }).stdout
}
/** The administrator step of shared provisioning (odoo_effect.py): the install seeds admin as vendor support, which no role opens
 * applications for; the customer's first administrator leaves that group and holds the roles the first policy opens. */
function becomeCustomerAdmin() {
  const done = odooShell(`
admin = env.ref('base.user_admin')
root = env['liwan.tenant.profile'].search([]).root_company_id
for key in env['liwan.entitlement.service']._liwan_entitled_admin_roles():
    role = env['liwan.access.role'].search([('key', '=', key)], limit=1)
    env['liwan.access.assignment'].create({'user_id': admin.id, 'role_id': role.id, 'company_id': root.id})
admin._liwan_access_write({'group_ids': [(3, env.ref('liwan_core.group_vendor_support').id, 0)]}, 'access.users.assign_roles')
admin._liwan_sync_capability_groups()
env.cr.commit()
env.registry.signal_changes()
print('ACCEPT_ADMIN', not admin.has_group('liwan_core.group_vendor_support'))
`)
  expect(done).toContain('ACCEPT_ADMIN True')
}
async function session() {
  const seeded = odooShell(`
admin = env.ref('base.user_admin')
if not admin.liwan_mobile_verified_at:
    admin.write({'liwan_mobile': admin.liwan_mobile or '+966500000000', 'liwan_mobile_verified_at': env.cr.now()})
_, token = env['liwan.login.device']._liwan_issue(admin, 'Agreements acceptance')
env.cr.commit()
print('ACCEPT_DEVICE', token)
`)
  const token = seeded.match(/ACCEPT_DEVICE (\S+)/)?.[1]
  if (!token) throw new Error('Could not seed the scratch admin remembered device')
  const pending = await fetch(`${ODOO}/web/session/authenticate`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { db: DB, login: 'admin', password: 'admin' }, id: 1 }) })
  const sessionCookie = (response: Response) => response.headers.getSetCookie().find(cookie => cookie.startsWith('session_id='))?.split(';')[0]
  const pendingCookie = sessionCookie(pending)
  expect(pendingCookie).toMatch(/^session_id=/)
  const authenticated = await fetch(`${ODOO}/api/v1/auth/device`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Cookie: `${pendingCookie}; liwan_device=${token}` }, body: '{}',
  })
  expect(authenticated.status).toBe(200)
  const cookie = sessionCookie(authenticated)
  if (!cookie) throw new Error('Remembered-device login returned no session cookie')
  return cookie
}
async function odooApi(cookie: string, method: string, path: string, body?: unknown) {
  const r = await fetch(`${ODOO}${path}`, { method, headers: { 'Content-Type': 'application/json', Cookie: cookie }, body: body === undefined ? undefined : JSON.stringify(body) })
  return { status: r.status, body: await r.json().catch(() => null) as any }
}

describe('spec 3.6 acceptance: agreements flip keys and limits on a tenant with every app installed', { timeout: 600_000 }, () => {
  const pool = new Pool({ connectionString: url, max: 5 })
  const api = client(pool, ALL)
  let desk: DealDesk
  const reason = 'Phase 3 acceptance'
  const solution = JSON.parse(readFileSync(join(repo, 'deploy/catalog/solutions/platform_v5.json'), 'utf8'))
  // A tier must list modules (the effect refuses none). liwan_directory is a real release module (already in the
  // install closure of core/projects), so the effect accepts it and installs nothing extra.
  solution.tiers.push({ id: 'probe', name: 'Probe', description: 'Registry probe (acceptance only).', sellable: true, modules: ['liwan_directory'], features: ['boolean:probe.enabled'] })
  const state: Record<string, any> = {}

  /** Real collector pass over the real Odoo observation (fewer users than before need a fresh sample). */
  async function collect() {
    return collectUsage(pool, { runner: async ({ database }) => {
      const out = effect({ action: 'observe', tenant: { database, host: HOST } })
      if (out.error_code) throw Error(out.error_code)
      return { database: out.result.database, observed_at: out.result.observed_at, usage: out.result.usage, limit_gates: out.result.limit_gates }
    } })
  }
  /** Sells these terms inside the trial, where any change starts at once and owes nothing. */
  const sell = (over: Partial<AgreementTerms>) => desk.sell(state.customer, { catalog_release_id: state.release.id, users: 10, trial_days: 14, ...over })
  async function order(over: Partial<AgreementTerms>) {
    const { order: o } = await sell(over)
    const snapshot = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [o.target_revision_id])).rows[0].snapshot
    return { order: o, snapshot }
  }
  async function apply(o: { order: any; snapshot: any }) {
    const e = o.snapshot.entitlement
    const out = effect({ action: 'reconfigure', tenant: { database: DB, host: HOST }, order_id: o.order.id, operation_id: randomUUID(),
      previous_revision_id: state.applied ?? null, target_revision_id: o.order.target_revision_id,
      entitlement: { modules: e.modules, features: e.features, digest: e.digest, compiler_version: e.compiler_version }, branches: { apply: [], archive: [] },
      admin_login: 'admin' })
    expect(out.error_code, JSON.stringify(out)).toBeUndefined()
    // Fulfilment is outside this proof: the control plane hears by hand that it was applied.
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [o.order.id])
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1', [o.order.subscription_id])
    await settleAgreement(pool, o.order.subscription_id)
    state.applied = o.order.target_revision_id
    return out.result
  }
  function observed() {
    const out = effect({ action: 'observe', tenant: { database: DB, host: HOST } })
    expect(out.error_code, JSON.stringify(out)).toBeUndefined()
    return out.result
  }

  beforeAll(async () => {
    desk = await dealDesk(pool)
    const raw = Buffer.from(JSON.stringify(solution))
    state.version = `acceptance-${randomUUID()}`
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)", [randomUUID(), state.version, solution, createHash('sha256').update(raw).digest('hex')])
  })
  afterAll(async () => pool.end())

  it('4 (API level): registered keys + a catalog tier appear in the release (module path and UI not proven)', async () => {
    const releaseRes = await api('POST', '/catalog/releases', { catalog_version: state.version, reason })
    expect(releaseRes.status, JSON.stringify(releaseRes.body)).toBe(201)
    const release = releaseRes.body
    const probe = release.applications.find((a: any) => a.id === 'probe')
    expect(probe).toMatchObject({ name_en: 'Probe', selectable: true, sellable: true })
    expect(probe.features.map((f: any) => f.key)).toEqual(['probe.enabled'])
    state.release = release
    console.log('ACCEPT_4 (keys + catalog tier, API level)', JSON.stringify({ app: probe.id, features: probe.features.map((f: any) => f.key) }))
  })

  it('1: an agreement for two or more apps is applied to the tenant and the applied keys match the compiled ones', async () => {
    const policy = deriveSharedPolicy(solution, 'core')
    // The tenant has the test-only probe addon installed; provisioning compares installed addons with the policy closure.
    // Reconfigure refuses test-only addons in an entitlement, so the probe tier lists a real release module instead.
    policy.modules.push('liwan_registry_probe')
    const provisioned = effect({ action: 'provision', tenant: { database: DB, host: HOST }, policy })
    expect(provisioned.error_code, JSON.stringify(provisioned)).toBeUndefined()
    expect(provisioned.result.policy_revision).toBe(1)
    becomeCustomerAdmin()
    state.tenant = randomUUID(); state.customer = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Acceptance','saas','shared_managed',$2,true)", [state.tenant, `inv-${state.tenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [state.customer, 'Acceptance', state.tenant, 'Manager', 'manager@agreements.test'])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [state.tenant, 'tacceptance', HOST, DB])
    const full = await order({ apps: ['projects', 'people', 'probe'] })
    const receipt = await apply(full)
    expect(receipt.modules_installed).toEqual([])
    const seen = observed()
    const mismatched = Object.entries(full.snapshot.entitlement.features).filter(([k, v]) => seen.features[k] !== v)
    expect(mismatched).toEqual([])
    expect(Object.keys(seen.features).sort()).toEqual(Object.keys(full.snapshot.entitlement.features).sort())
    const cookie = await session()
    const project = await odooApi(cookie, 'POST', '/api/v1/projects', { name: 'Acceptance project', date_end: '2030-12-31' })
    expect(project.status).toBe(201)
    expect(project.body.id).toEqual(expect.any(Number))
    console.log('ACCEPT_1', JSON.stringify({ apps: ['projects', 'people', 'probe'], keys: Object.keys(seen.features).length, mismatched: mismatched.length }))
  })

  it('2: dropping the projects application closes its routes with 403 and keeps its data', async () => {
    const before = observed().usage['projects.max_projects']
    expect(before).toBeGreaterThanOrEqual(1)
    expect((await collect()).recorded).toBeGreaterThanOrEqual(1)
    const receipt = await apply(await order({ apps: ['people', 'probe'] }))
    expect(receipt.modules_installed).toEqual([])
    const cookie = await session()
    expect((await odooApi(cookie, 'GET', '/api/v1/projects?minimal=1')).status).toBe(200)
    const blocked = await odooApi(cookie, 'POST', '/api/v1/projects', { name: 'Blocked', date_end: '2030-12-31' })
    expect([blocked.status, blocked.body?.code]).toEqual([403, 'feature_not_included'])
    const after = observed()
    expect(after.usage['projects.max_projects']).toBe(before)
    expect(after.features['pmo.enabled']).toBe(false)
    console.log('ACCEPT_2', JSON.stringify({ status: blocked.status, code: blocked.body?.code, projects_before: before, projects_after: after.usage['projects.max_projects'] }))
  })

  it('3: taking it again restores access at once with no install job', async () => {
    expect((await collect()).recorded).toBeGreaterThanOrEqual(1)
    const receipt = await apply(await order({ apps: ['projects', 'people', 'probe'] }))
    expect(receipt.modules_installed).toEqual([])
    const cookie = await session()
    expect((await odooApi(cookie, 'POST', '/api/v1/projects', { name: 'Open again', date_end: '2030-12-31' })).status).toBe(201)
    console.log('ACCEPT_3', JSON.stringify({ modules_installed: receipt.modules_installed }))
  })

  it('5: fewer users than the real collected usage is refused with nothing changed, and as many as it are applied', async () => {
    const one = { apps: ['people', 'probe'], users: 1 }
    const readSubscription = () => desk.row('SELECT revision,applied_revision_id,target_revision_id FROM subscriptions WHERE customer_id=$1', state.customer)
    const before = await readSubscription()
    // Earlier steps collected samples; without a fresh sample the downgrade is refused as unavailable.
    await pool.query("UPDATE usage_snapshots SET freshness='stale' WHERE tenant_id=$1", [state.tenant])
    await expect(sell(one)).rejects.toMatchObject({ status: 409, code: 'usage_unavailable', field: 'users.limit' })
    const created = odooShell("for n in ('one', 'two'):\n    env['res.users'].create({'name': 'Accept ' + n, 'login': 'accept-' + n + '@agreements.test', 'group_ids': [(4, env.ref('liwan_core.group_employee').id)]})\nenv.cr.commit()\nprint('ACCEPT_USERS', env['liwan.entitlement.service']._liwan_count_users())\n")
    expect(created).toMatch(/ACCEPT_USERS [2-9]/)
    const collected = await collect()
    expect(collected.recorded).toBeGreaterThanOrEqual(1)
    const sample = (await pool.query('SELECT metrics FROM usage_snapshots WHERE tenant_id=$1 ORDER BY observed_at DESC,id DESC LIMIT 1', [state.tenant])).rows[0].metrics
    expect(sample['users.limit']).toBeGreaterThanOrEqual(2)
    await expect(sell(one)).rejects.toMatchObject({ status: 422, code: 'downgrade_below_usage', field: 'users.limit' })
    expect(await readSubscription()).toEqual(before)
    const accepted = await order({ ...one, users: sample['users.limit'] })
    await apply(accepted)
    expect(observed()).toMatchObject({ commercial_revision_id: accepted.order.target_revision_id, features: { 'users.limit': sample['users.limit'] } })
    console.log('ACCEPT_5', JSON.stringify({ users: sample['users.limit'], limit: 1, refused: 'downgrade_below_usage' }))
  })
})
