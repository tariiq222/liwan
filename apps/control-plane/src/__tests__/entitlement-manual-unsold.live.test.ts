import { createHash, randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { grantPermanentEntitlement, type ManualGrantInput } from '../entitlements/manual.js'
import { client, setup, url } from './commercial-helpers.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'

const SOLD = ['appointments', 'crm', 'finance', 'inbox', 'integrations', 'payments', 'people', 'projects']
const WITH_UNSOLD = [...SOLD, 'subscriptions'].sort()
const suite = url ? describe : describe.skip

suite('a manual grant of an application the release installs without selling (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const reason = 'opened by hand'

  beforeAll(async () => {
    const { solution } = await setup(pool)
    const version = `unsold-${randomUUID()}`
    const unsold = { ...solution, tiers: [...solution.tiers, { id: 'subscriptions', name: 'Subscriptions', sellable: false, modules: ['liwan_subscriptions'], features: ['boolean:subscriptions.enabled'] }] }
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)",
      [randomUUID(), version, unsold, createHash('sha256').update(JSON.stringify(unsold)).digest('hex')])
    const published = await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Unsold tier tests' })
    expect(published.status, JSON.stringify(published.body)).toBe(201)
  })
  afterAll(async () => { await pool.end() })

  const grant = (tenantId: string, apps: ManualGrantInput['apps']) => grantPermanentEntitlement(pool, { tenantId, apps, replaces: undefined, actor: 'cli:alice', reason, dryRun: false })
  const release = async (tenantId: string) => (await pool.query("SELECT entitlement FROM entitlement_releases WHERE control_tenant_id=$1 AND source='manual'", [tenantId])).rows
  const features = async (tenantId: string) => (await release(tenantId))[0].entitlement.features

  it('opens it by name, alone', async () => {
    const tenant = await seedTenant(pool, 'manual')
    expect(await grant(tenant, ['subscriptions'])).toMatchObject({ outcome: 'granted', apps: ['subscriptions'] })
    expect(await features(tenant)).toMatchObject({ 'subscriptions.enabled': true, 'crm.enabled': false })
  })

  it('leaves it out of `all`, whose modules are still installed', async () => {
    const tenant = await seedTenant(pool, 'manual')
    expect(await grant(tenant, 'all')).toMatchObject({ outcome: 'granted', apps: SOLD })
    expect(await features(tenant)).toMatchObject({ 'subscriptions.enabled': false, 'crm.enabled': true })
    expect((await release(tenant))[0].entitlement.modules).toContain('liwan_subscriptions')
  })

  it('takes `all` beside a name: the sold ones and the named one', async () => {
    const tenant = await seedTenant(pool, 'manual')
    expect(await grant(tenant, ['all', 'subscriptions', 'crm'])).toMatchObject({ outcome: 'granted', apps: WITH_UNSOLD })
    expect(await features(tenant)).toMatchObject({ 'subscriptions.enabled': true, 'crm.enabled': true })
  })

  it('refuses an unknown id and the core tier, listing every id it accepts, and writes nothing', async () => {
    const tenant = await seedTenant(pool, 'manual')
    for (const id of ['nonsense', 'core']) await expect(grant(tenant, ['all', id])).rejects.toThrow(`unknown application id ${id}; valid ids: ${WITH_UNSOLD.join(', ')}`)
    expect(await release(tenant)).toEqual([])
  })

  it('accepts the list from the host CLI, and its dry run names the applications', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const databaseUrl = await roleUrl(url!, RUNTIME_ROLE)
    const cli = (...rest: string[]) => runAdminCli(['entitlement-grant', tenant, '--permanent', '--apps', 'all,subscriptions', '--reason', reason, '--operator', 'alice', ...rest], { databaseUrl, installationId: 'cli-grant-unsold-test' })
    const dry = await cli('--dry-run')
    expect(dry.stderr).toBe(''); expect(dry.code).toBe(0)
    expect(dry.stdout.trimEnd().split('\n').slice(1)).toEqual([`dry run: applications: ${WITH_UNSOLD.join(', ')}`])
    expect(await release(tenant)).toEqual([])
    const real = await cli()
    expect(real.stderr).toBe(''); expect(real.code).toBe(0)
    expect(await features(tenant)).toMatchObject({ 'subscriptions.enabled': true })
  }, 60_000)
})
