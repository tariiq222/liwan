import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { client, setup } from './commercial-helpers.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const reason = 'Liwan runs on its own workspace'

const suite = url ? describe : describe.skip
suite('admin CLI entitlement-grant (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  let runtimeUrl = ''
  const runCli = (args: string[]) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'cli-grant-test' })
  const grant = (tenantId: string, ...rest: string[]) => runCli(['entitlement-grant', tenantId, '--permanent', '--reason', reason, '--operator', 'alice', ...rest])

  beforeAll(async () => {
    const { version } = await setup(pool)
    expect((await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Grant CLI tests' })).status).toBe(201)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
  })
  afterAll(async () => { await pool.end() })

  const count = async (tenantId: string) => (await pool.query(`SELECT
    (SELECT count(*)::int FROM entitlement_releases WHERE control_tenant_id=$1::uuid) AS releases,
    (SELECT count(*)::int FROM shared_jobs WHERE control_tenant_id=$1) AS jobs,
    (SELECT count(*)::int FROM audit_events WHERE subject=$1::text) AS audits,
    (SELECT count(*)::int FROM entitlement_source_switches WHERE control_tenant_id=$1) AS switches`, [tenantId])).rows[0]

  it('grants a manual tenant every application, audits it once as the named operator and is a no-op the second time', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const first = await grant(tenant, '--apps', 'all')
    expect(first.stderr).toBe(''); expect(first.code).toBe(0)
    expect(first.stdout).toMatch(new RegExp(`^granted tenant ${tenant} 8 applications, no end date \\(digest [0-9a-f]{12}\\)\\n$`))
    expect(await count(tenant)).toEqual({ releases: 1, jobs: 1, audits: 1, switches: 0 })
    const audit = (await pool.query("SELECT actor,action,reason FROM audit_events WHERE subject=$1::text", [tenant])).rows
    expect(audit).toEqual([{ actor: 'cli:alice', action: 'entitlement.manual_granted', reason }])

    const again = await grant(tenant, '--apps', 'all')
    expect(again.code).toBe(0); expect(again.stdout).toMatch(new RegExp(`^already granted, delivery is queued: tenant ${tenant} `))
    expect(await count(tenant)).toEqual({ releases: 1, jobs: 1, audits: 1, switches: 0 })
  }, 60_000)

  it('grants named applications and refuses an unknown one with the valid ids, before any write', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const bad = await grant(tenant, '--apps', 'crm,nonsense')
    expect(bad.code).toBe(1); expect(bad.stdout).toBe('')
    expect(bad.stderr).toBe('unknown application id nonsense; valid ids: appointments, crm, finance, inbox, integrations, payments, people, projects\n')
    expect(await count(tenant)).toEqual({ releases: 0, jobs: 0, audits: 0, switches: 0 })
    const ok = await grant(tenant, '--apps', 'crm,people')
    expect(ok.stdout).toMatch(/ 2 applications, no end date /)
  }, 60_000)

  it('requires --permanent, --apps, a tenant id, an operator and a reason, and writes nothing', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const cases: [string[], string][] = [
      [['entitlement-grant', tenant, '--apps', 'all', '--reason', reason, '--operator', 'alice'], '--permanent is required: a grant with no end is the only kind this command makes; a dated grant is not available here\n'],
      [['entitlement-grant', tenant, '--permanent', '--permanent', '--apps', 'all', '--reason', reason, '--operator', 'alice'], '--permanent given twice\n'],
      [['entitlement-grant', tenant, '--permanent', '--reason', reason, '--operator', 'alice'], '--apps all|<comma-separated application ids> required\n'],
      [['entitlement-grant', tenant, '--permanent', '--apps', 'a,,b', '--reason', reason, '--operator', 'alice'], '--apps takes all or application ids separated by commas\n'],
      [['entitlement-grant', 'not-a-uuid', '--permanent', '--apps', 'all', '--reason', reason, '--operator', 'alice'], 'UUID required\n'],
      [['entitlement-grant', tenant, '--permanent', '--apps', 'all', '--reason', reason], '--operator <name> required\n'],
      [['entitlement-grant', tenant, '--permanent', '--apps', 'all', '--operator', 'alice'], 'reason of 3-1000 characters required\n'],
      [['entitlement-grant', tenant, '--permanent', '--apps', 'all', '--reason', reason, '--operator', 'operator'], 'operator name operator is reserved\n'],
      [['entitlement-grant', tenant, '--permanent', '--apps', 'all', '--replaces', 'manual', '--reason', reason, '--operator', 'alice'], '--replaces takes billing or billing_source\n'],
    ]
    for (const [args, message] of cases) {
      const result = await runCli(args)
      expect(result.code, args.join(' ')).toBe(1); expect(result.stderr).toBe(message); expect(result.stdout).toBe('')
    }
    expect(await count(tenant)).toEqual({ releases: 0, jobs: 0, audits: 0, switches: 0 })
  }, 120_000)

  it('refuses an unknown tenant and a tenant another source feeds unless --replaces names it, then replaces it once', async () => {
    const unknown = await grant(randomUUID(), '--apps', 'all')
    expect(unknown.code).toBe(1); expect(unknown.stderr).toBe('tenant not found\n')
    const tenant = await seedTenant(pool, 'billing_source')
    const refused = await grant(tenant, '--apps', 'all')
    expect(refused.code).toBe(1); expect(refused.stderr).toBe('the tenant is fed by billing_source; pass --replaces billing_source to replace it\n')
    const wrong = await grant(tenant, '--apps', 'all', '--replaces', 'billing')
    expect(wrong.code).toBe(1); expect(wrong.stderr).toMatch(/\(got --replaces billing\)\n$/)
    expect(await count(tenant)).toEqual({ releases: 0, jobs: 0, audits: 0, switches: 0 })
    const replaced = await grant(tenant, '--apps', 'all', '--replaces', 'billing_source')
    expect(replaced.stderr).toBe(''); expect(replaced.code).toBe(0)
    expect(replaced.stdout).toMatch(/, replacing billing_source\n$/)
    expect(await count(tenant)).toEqual({ releases: 1, jobs: 1, audits: 1, switches: 1 })
    expect((await pool.query('SELECT actor FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenant])).rows).toEqual([{ actor: 'cli:alice' }])
    const second = await grant(tenant, '--apps', 'all')
    expect(second.code).toBe(0); expect(second.stdout).toMatch(/^already granted, delivery is queued/)
    expect(await count(tenant)).toEqual({ releases: 1, jobs: 1, audits: 1, switches: 1 })
  }, 120_000)

  it('--dry-run validates and reports, and writes nothing', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    const dry = await grant(tenant, '--apps', 'all', '--replaces', 'billing_source', '--dry-run')
    expect(dry.code).toBe(0)
    expect(dry.stdout).toMatch(new RegExp(`^dry run: would grant tenant ${tenant} 8 applications, no end date \\(digest [0-9a-f]{12}\\), replacing billing_source\\ndry run: applications: appointments, crm, finance, inbox, integrations, payments, people, projects\\n$`))
    expect(await count(tenant)).toEqual({ releases: 0, jobs: 0, audits: 0, switches: 0 })
    expect((await pool.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1', [tenant])).rows[0].source).toBe('billing_source')
    const missingWord = await grant(tenant, '--apps', 'all', '--dry-run')
    expect(missingWord.code).toBe(1); expect(missingWord.stderr).toMatch(/pass --replaces billing_source/)
  }, 120_000)
})
