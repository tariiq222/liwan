import { identityOf, issuer, key, subjectOf, config as platformConfig } from '../platform/__tests__/helpers.js'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool, type QueryResult } from 'pg'
import { PLATFORM_CAPABILITIES } from '@liwan/commercial-contracts/platform'
import { migrate } from '../db.js'
import type { Config } from '../config.js'
import { actorGrant } from '../admin-cli/actor-grant.js'
import { actorRevoke } from '../admin-cli/actor-revoke.js'
import { deletionWithdraw } from '../admin-cli/deletion-withdraw.js'
import type { CliCommand } from '../admin-cli/args.js'
import { grantPlatformActor, revokePlatformActor } from '../platform/actors.js'
import { withdrawDeletion } from '../commercial/tenant-deletion.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
let runtimeUrl = ''
const actorFlags = (user: string) => ['--issuer', issuer, '--subject', subjectOf(/^[1-9][0-9]{0,15}$/.test(user) ? Number(user) : 42)]
const runCli = (args: string[]) => runAdminCli(args[0] === 'actor-grant' || args[0] === 'actor-revoke' ? [...args, ...actorFlags(args[1]!)] : args, { databaseUrl: runtimeUrl, installationId: 'cli-platform-test', env: { PLATFORM_SERVICE_ISSUER: issuer, PLATFORM_SERVICE_KEY: key } })
const reason = 'Operator checked on the host'

const suite = url ? describe : describe.skip
suite('admin CLI actor-grant, actor-revoke and deletion-withdraw (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool); runtimeUrl = await roleUrl(url!, RUNTIME_ROLE) })
  beforeEach(async () => { await pool.query('TRUNCATE customers, platform_actors, audit_events CASCADE') })
  afterAll(async () => { await pool.end() })

  const grants = async (userId: number) => (await pool.query('SELECT capability,granted_by,grant_reason,revoked_at,revoked_by,revoke_reason FROM platform_actors WHERE user_id=$1 ORDER BY granted_at', [userId])).rows
  const audits = async (subject: string) => subject.startsWith('platform-user:') ? (await pool.query("SELECT actor,action,reason,metadata FROM audit_events WHERE metadata->>'user_id'=$1 AND action LIKE 'platform_actor.%' ORDER BY created_at", [subject.slice(14)])).rows : (await pool.query('SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1 ORDER BY created_at', [subject])).rows
  const totalAudits = async () => (await pool.query('SELECT count(*)::int AS count FROM audit_events')).rows[0].count as number

  describe('actor-grant and actor-revoke', () => {
    const grant = (user: string, capability: string, ...rest: string[]) => runCli(['actor-grant', user, '--capability', capability, '--reason', reason, '--operator', 'alice', ...rest])
    const revoke = (user: string, capability: string, ...rest: string[]) => runCli(['actor-revoke', user, '--capability', capability, '--reason', reason, '--operator', 'bob', ...rest])

    it('dispatches confirmed global revocation through the real admin entry, with a read-only dry run', async () => {
      await grantPlatformActor(pool, { ...identityOf(42), capability: 'audit.read', by: 'cli:bob', reason })
      const flags = ['actor-revoke-all', '--operator', 'alice', '--reason', reason]
      const refused = await runCli(flags)
      expect(refused.code).toBe(1)
      expect(refused.stderr).toContain('--confirm revoke-all-platform-grants required')
      const dry = await runCli([...flags, '--confirm', 'revoke-all-platform-grants', '--dry-run'])
      expect(dry.code).toBe(0)
      expect(dry.stdout).toBe('dry run: would revoke 1 platform grant(s)\n')
      expect((await grants(42))[0].revoked_at).toBeNull()
      const ended = await runCli([...flags, '--confirm', 'revoke-all-platform-grants'])
      expect(ended.code).toBe(0)
      expect(ended.stdout).toBe('revoked 1 platform grant(s); rematch verified identities before granting again\n')
      expect((await grants(42))[0].revoked_by).toBe('cli:alice')
      expect((await pool.query("SELECT actor,metadata FROM audit_events WHERE action='platform_actor.all_revoked'")).rows).toEqual([{ actor: 'cli:alice', metadata: { count: 1 } }])
      const again = await runCli([...flags, '--confirm', 'revoke-all-platform-grants'])
      expect(again.code).toBe(0)
      expect(again.stdout).toBe('revoked 0 platform grant(s); rematch verified identities before granting again\n')
      expect((await pool.query("SELECT metadata FROM audit_events WHERE action='platform_actor.all_revoked' ORDER BY created_at")).rows).toEqual([{ metadata: { count: 1 } }, { metadata: { count: 0 } }])
      expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='platform_actor.revoked'")).rows[0].n).toBe(1)
    }, 60_000)

    it('grants once under the named operator and says already granted the second time', async () => {
      const first = await grant('42', 'workspaces.read')
      expect(first.stderr).toBe(''); expect(first.code).toBe(0)
      expect(first.stdout).toBe(`granted workspaces.read for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      expect(await grants(42)).toMatchObject([{ capability: 'workspaces.read', granted_by: 'cli:alice', grant_reason: reason, revoked_at: null }])
      const written = await audits('platform-user:42')
      expect(written).toHaveLength(1)
      expect(written[0]).toMatchObject({ actor: 'cli:alice', action: 'platform_actor.granted', reason, metadata: { capability: 'workspaces.read' } })

      const again = await grant('42', 'workspaces.read')
      expect(again.code).toBe(0); expect(again.stdout).toBe(`already granted: workspaces.read for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      expect(await grants(42)).toHaveLength(1)
      expect(await audits('platform-user:42')).toHaveLength(1)
    }, 60_000)

    it('refuses an invalid capability or user id before any write', async () => {
      const before = await totalAudits()
      const badCapability = await grant('42', 'workspaces.delete')
      expect(badCapability.code).toBe(1); expect(badCapability.stderr).toBe(`--capability required, one of: ${PLATFORM_CAPABILITIES.join(', ')}\n`)
      const noCapability = await runCli(['actor-grant', '42', '--reason', reason, '--operator', 'alice'])
      expect(noCapability.code).toBe(1); expect(noCapability.stderr).toMatch(/--capability required/)
      for (const user of ['0', '-3', '4.5', 'abc', '01', '9'.repeat(30)]) {
        const result = await grant(user, 'workspaces.read')
        expect(result.code).toBe(1); expect(result.stderr).toBe('Liwan user id (a positive integer) required\n')
      }
      expect((await pool.query('SELECT count(*)::int AS count FROM platform_actors')).rows[0].count).toBe(0)
      expect(await totalAudits()).toBe(before)
    }, 120_000)

    it('--dry-run writes nothing for a grant and for a revoke', async () => {
      const dry = await grant('42', 'audit.read', '--dry-run')
      expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: would grant audit.read for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      expect(await grants(42)).toHaveLength(0)
      await grant('42', 'audit.read')
      const before = await totalAudits()
      const dryRevoke = await revoke('42', 'audit.read', '--dry-run')
      expect(dryRevoke.code).toBe(0); expect(dryRevoke.stdout).toBe(`dry run: would revoke audit.read for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      expect(await grants(42)).toMatchObject([{ revoked_at: null }])
      expect(await totalAudits()).toBe(before)
    }, 120_000)

    it('revokes an active grant once, keeps the row, and a second revoke is already revoked', async () => {
      await grant('42', 'operations.manage')
      const first = await revoke('42', 'operations.manage')
      expect(first.stderr).toBe(''); expect(first.code).toBe(0); expect(first.stdout).toBe(`revoked operations.manage for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      const rows = await grants(42)
      expect(rows).toHaveLength(1)
      expect(rows[0]).toMatchObject({ revoked_by: 'cli:bob', revoke_reason: reason }); expect(rows[0].revoked_at).not.toBeNull()
      const written = await audits('platform-user:42')
      expect(written.map(row => row.action)).toEqual(['platform_actor.granted', 'platform_actor.revoked'])
      expect(written[1]).toMatchObject({ actor: 'cli:bob', reason, metadata: { capability: 'operations.manage' } })

      const again = await revoke('42', 'operations.manage')
      expect(again.code).toBe(0); expect(again.stdout).toBe(`already revoked: operations.manage for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      expect(await audits('platform-user:42')).toHaveLength(2)
      const dryAgain = await revoke('42', 'operations.manage', '--dry-run')
      expect(dryAgain.code).toBe(0); expect(dryAgain.stdout).toBe(`already revoked: operations.manage for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
    }, 120_000)

    it('fails to revoke a capability the user never had and writes nothing', async () => {
      await grant('42', 'workspaces.read')
      const before = await totalAudits()
      for (const [user, capability] of [['43', 'workspaces.read'], ['42', 'health.read']] as const) {
        const result = await revoke(user, capability)
        expect(result.code).toBe(1); expect(result.stderr).toBe(`no grant of ${capability} for user ${user}\n`); expect(result.stdout).toBe('')
      }
      expect((await revoke('42', 'health.read', '--dry-run')).code).toBe(1)
      expect(await grants(42)).toMatchObject([{ capability: 'workspaces.read', revoked_at: null }])
      expect(await totalAudits()).toBe(before)
    }, 120_000)

    it('grants again after a revoke as a new row', async () => {
      await grant('42', 'backups.read')
      await revoke('42', 'backups.read')
      const regrant = await grant('42', 'backups.read')
      expect(regrant.code).toBe(0); expect(regrant.stdout).toBe(`granted backups.read for ${issuer}/${subjectOf(42)} (Liwan user 42)\n`)
      expect((await grants(42)).map(row => row.revoked_at === null)).toEqual([false, true])
    }, 120_000)
  })

  describe('deletion-withdraw', () => {
    const withdraw = (customer: string, ...rest: string[]) => runCli(['deletion-withdraw', customer, '--reason', reason, '--operator', 'alice', ...rest])

    async function customerWith(state: 'confirmed' | 'deleting' | 'committed' | 'deleted' | null) {
      const customer = randomUUID(), request = randomUUID()
      await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, 'Cli deletion customer'])
      if (state) {
        const running = state === 'deleting' || state === 'committed' || state === 'deleted'
        await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,committed_at,deleted_at,plan,plan_digest,renewal_outcome,renewal_refusal)
          VALUES($1,$2,$3,now(),'t',now(),'t',now(),$4,now(),$5,$6,$7,$8,$9,'not_cancellable','no_subscription')`,
        [request, customer, state === 'committed' ? 'deleting' : state, running ? new Date() : null, running ? new Date() : null, state === 'committed' || state === 'deleted' ? new Date() : null,
          state === 'deleted' ? new Date() : null, running ? '{}' : null, running ? 'a'.repeat(64) : null])
      }
      return { customer, request }
    }
    const requestRow = async (id: string) => (await pool.query('SELECT state,withdrawn_by,withdrawn_actor,withdraw_reason FROM tenant_deletion_requests WHERE id=$1', [id])).rows[0]

    it('withdraws an open request under the named operator, audits once, and is safe to repeat', async () => {
      const t = await customerWith('confirmed')
      const first = await withdraw(t.customer)
      expect(first.stderr).toBe(''); expect(first.code).toBe(0)
      expect(first.stdout).toBe(`withdrew deletion request ${t.request} of customer ${t.customer} (was confirmed)\n`)
      expect(await requestRow(t.request)).toEqual({ state: 'withdrawn', withdrawn_by: 'vendor', withdrawn_actor: 'cli:alice', withdraw_reason: reason })
      const written = await audits(t.customer)
      expect(written).toHaveLength(1)
      expect(written[0]).toMatchObject({ actor: 'cli:alice', action: 'tenant_deletion.withdrawn', reason, metadata: { request_id: t.request, by: 'vendor', was: 'confirmed' } })

      const again = await withdraw(t.customer)
      expect(again.code).toBe(0); expect(again.stdout).toBe(`already withdrawn: deletion request ${t.request} of customer ${t.customer}\n`)
      expect(await audits(t.customer)).toHaveLength(1)
    }, 60_000)

    it('withdraws a deleting request that has not passed the point of no return', async () => {
      const t = await customerWith('deleting')
      const result = await withdraw(t.customer)
      expect(result.code).toBe(0); expect(result.stdout).toBe(`withdrew deletion request ${t.request} of customer ${t.customer} (was deleting)\n`)
      expect(await requestRow(t.request)).toMatchObject({ state: 'withdrawn' })
    }, 60_000)

    it('refuses a deletion past the point of no return or finished, and writes nothing', async () => {
      for (const state of ['committed', 'deleted'] as const) {
        const t = await customerWith(state)
        const before = await totalAudits()
        for (const flags of [[], ['--dry-run']]) {
          const result = await withdraw(t.customer, ...flags)
          expect(result.code).toBe(1); expect(result.stderr).toBe('deletion_in_progress\n'); expect(result.stdout).toBe('')
        }
        expect(await requestRow(t.request)).toMatchObject({ state: state === 'committed' ? 'deleting' : 'deleted', withdrawn_by: null })
        expect(await totalAudits()).toBe(before)
      }
    }, 120_000)

    it('--dry-run prints the effect and writes nothing', async () => {
      const t = await customerWith('confirmed')
      const before = await totalAudits()
      const dry = await withdraw(t.customer, '--dry-run')
      expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: would withdraw deletion request ${t.request} of customer ${t.customer} (now confirmed)\n`)
      expect(await requestRow(t.request)).toMatchObject({ state: 'confirmed' })
      expect(await totalAudits()).toBe(before)
    }, 60_000)

    it('says so, and writes nothing, for a customer that never asked', async () => {
      const t = await customerWith(null)
      const result = await withdraw(t.customer)
      expect(result.code).toBe(0); expect(result.stdout).toBe(`no deletion request: customer ${t.customer}\n`)
      expect(await totalAudits()).toBe(0)
    }, 60_000)

    it('fails on an unknown customer or a malformed id and writes nothing', async () => {
      const t = await customerWith('confirmed')
      const before = await totalAudits()
      const unknown = await withdraw(randomUUID())
      expect(unknown.code).toBe(1); expect(unknown.stderr).toBe('customer not found\n')
      const malformed = await withdraw('not-a-uuid')
      expect(malformed.code).toBe(1); expect(malformed.stderr).toBe('UUID required\n')
      const noReason = await runCli(['deletion-withdraw', t.customer, '--operator', 'alice'])
      expect(noReason.code).toBe(1); expect(noReason.stderr).toBe('reason of 3-1000 characters required\n')
      const noOperator = await runCli(['deletion-withdraw', t.customer, '--reason', reason])
      expect(noOperator.code).toBe(1); expect(noOperator.stderr).toBe('--operator <name> required\n')
      const reserved = await runCli(['deletion-withdraw', t.customer, '--reason', reason, '--operator', 'system'])
      expect(reserved.code).toBe(1); expect(reserved.stderr).toMatch(/reserved/)
      expect(await requestRow(t.request)).toMatchObject({ state: 'confirmed' })
      expect(await totalAudits()).toBe(before)
    }, 120_000)
  })

  describe('a concurrent winner between the command read and its write', () => {
    /** Runs a command in this process on a pool whose first query matching `match` answers `stale`: the picture the command read before the other operator wrote. */
    async function runStale(command: CliCommand, args: string[], match: RegExp, stale: Pick<QueryResult, 'rows' | 'rowCount'>): Promise<string[]> {
      let served = false
      const stalePool = new Proxy(pool, {
        get(target, property) {
          if (property === 'query') return (text: string, values?: unknown[]) => {
            if (!served && match.test(text)) { served = true; return Promise.resolve(stale) }
            return target.query(text, values)
          }
          const value = Reflect.get(target, property)
          return typeof value === 'function' ? value.bind(target) : value
        },
      })
      const lines: string[] = []
      await command({ pool: stalePool, config: { platform: platformConfig } as Config, out: line => lines.push(line) }, command === actorGrant || command === actorRevoke ? [...args, ...actorFlags(args[0]!)] : args)
      expect(served).toBe(true)
      return lines
    }
    const who = ['--reason', reason, '--operator', 'alice']

    it('actor-grant: the other operator granted first, so it reports already granted and writes nothing', async () => {
      await grantPlatformActor(pool, { ...identityOf(42), capability: 'workspaces.read', by: 'cli:bob', reason })
      const lines = await runStale(actorGrant, ['42', '--capability', 'workspaces.read', ...who], /^SELECT id,issuer,subject,user_id,capability FROM platform_actors/, { rows: [], rowCount: 0 })
      expect(lines).toEqual([`already granted: workspaces.read for ${issuer}/${subjectOf(42)} (Liwan user 42)`])
      expect(await grants(42)).toMatchObject([{ granted_by: 'cli:bob' }])
      expect(await audits('platform-user:42')).toHaveLength(1)
    }, 60_000)

    it('actor-revoke: the other operator revoked first, so it reports already revoked and writes nothing more', async () => {
      await grantPlatformActor(pool, { ...identityOf(42), capability: 'audit.read', by: 'cli:bob', reason })
      const active = (await pool.query('SELECT * FROM platform_actors WHERE user_id=42')).rows
      await revokePlatformActor(pool, { ...identityOf(42), capability: 'audit.read', by: 'cli:bob', reason })
      const lines = await runStale(actorRevoke, ['42', '--capability', 'audit.read', ...who], /^SELECT \* FROM platform_actors/, { rows: active, rowCount: active.length })
      expect(lines).toEqual([`already revoked: audit.read for ${issuer}/${subjectOf(42)} (Liwan user 42)`])
      expect(await grants(42)).toMatchObject([{ revoked_by: 'cli:bob' }])
      expect(await audits('platform-user:42')).toHaveLength(2)
    }, 60_000)

    it('deletion-withdraw: the other operator withdrew first, so it reports already withdrawn and writes nothing', async () => {
      const customer = randomUUID(), request = randomUUID()
      await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, 'Cli deletion customer'])
      await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'confirmed',now(),'t',now(),'t',now(),'not_cancellable','no_subscription')`, [request, customer])
      const open = (await pool.query('SELECT * FROM tenant_deletion_requests WHERE id=$1', [request])).rows
      await withdrawDeletion(pool, { customer_id: customer, by: 'vendor', actor: 'cli:bob', client_address: null, reason })
      const lines = await runStale(deletionWithdraw, [customer, ...who], /^SELECT \* FROM tenant_deletion_requests WHERE customer_id/, { rows: open, rowCount: open.length })
      expect(lines).toEqual([`already withdrawn: deletion request ${request} of customer ${customer}`])
      expect((await pool.query('SELECT withdrawn_actor FROM tenant_deletion_requests WHERE id=$1', [request])).rows[0].withdrawn_actor).toBe('cli:bob')
      expect(await audits(customer)).toHaveLength(1)
    }, 60_000)
  })
})
