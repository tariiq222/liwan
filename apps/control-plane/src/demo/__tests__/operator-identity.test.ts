import { describe, expect, it } from 'vitest'
import type { Pool } from 'pg'
import { DEMO_ACTION_ROUTES } from '../../platform/demo-actions.js'
import type { PlatformAuthority } from '../../platform/actors.js'
import { dropDemo, extendDemo } from '../operator.js'

const slug = 'demo-012345abcdef'
const expiresAt = new Date('2026-12-29T12:00:00.000Z')
const reason = 'Operator verified the request'
const actor: PlatformAuthority = { issuer: 'staff-original', subject: '00000000-0000-4000-8000-000000000007', user_id: 7,
  grant_id: '00000000-0000-4000-8000-000000000001', capability: 'operations.manage' }

/** A transaction-capable database boundary; the real route, authority lookup, mutation and audit code all run. */
function database(grants: PlatformAuthority[], account: { active: boolean; roles: string[] } = { active: false, roles: [] }) {
  const state = { extended: 0, dropped: false, audits: [] as unknown[][], lockedGrant: false, lockedAccount: false, platformLookups: 0, accountLookups: 0 }
  let before = structuredClone(state)
  const client = {
    release() {},
    async query(sql: string, values: unknown[] = []) {
      const rows = (items: unknown[]) => ({ rows: items, rowCount: items.length })
      if (sql === 'BEGIN') { before = structuredClone(state); return rows([]) }
      if (sql === 'COMMIT') return rows([])
      if (sql === 'ROLLBACK') { Object.assign(state, structuredClone(before)); return rows([]) }
      if (sql.includes('FROM platform_actors')) {
        state.platformLookups++
        state.lockedGrant = sql.endsWith(' FOR SHARE')
        return rows(grants.filter(grant => grant.grant_id === values[0] && grant.user_id === values[1] && grant.capability === values[2]).map(() => ({ '?column?': 1 })))
      }
      if (sql.startsWith('SELECT 1 FROM vendor_accounts')) {
        state.accountLookups++
        state.lockedAccount = sql.endsWith(' FOR SHARE')
        return rows(account.active && values[0] === 7 ? [{}] : [])
      }
      if (sql.startsWith('SELECT role FROM vendor_account_roles')) return rows(account.roles.map(role => ({ role })))
      if (sql.startsWith('SELECT id,expires_at FROM demo_sessions')) return rows([{ id: 'session', expires_at: expiresAt }])
      if (sql.includes('SET expires_at=expires_at+')) { state.extended++; return rows([{ expires_at: new Date(expiresAt.getTime() + Number(values[1]) * 3_600_000) }]) }
      if (sql.includes("SET state='dropping'")) { state.dropped = true; return rows([{}]) }
      if (sql.startsWith('UPDATE demo_handoffs')) return rows([])
      if (sql.startsWith('INSERT INTO audit_events')) { state.audits.push(values); return rows([]) }
      throw new Error(`Unexpected database operation: ${sql}`)
    },
  }
  return { state, pool: { connect: async () => client } as unknown as Pool }
}

const actions = ['extend', 'drop'] as const
function platformAction(pool: Pool, action: typeof actions[number], authority = actor) {
  const route = DEMO_ACTION_ROUTES.find(route => route.name === `demos.${action}`)!
  const path = `/v1/platform/demos/${slug}/${action}`
  return route.handler({ pool, actor: authority, match: route.pattern.exec(path)!, input: action === 'extend'
    ? { hours: 2, expected_expires_at: expiresAt.toISOString(), reason }
    : { confirm_slug: slug, clear_cooldown: false, reason } })
}

describe.each(actions)('demo %s original platform grant', action => {
  it('allows the active grant and records its immutable label', async () => {
    const { pool, state } = database([actor])
    expect(await platformAction(pool, action)).toMatchObject({ status: 200, data: { outcome: action === 'extend' ? 'extended' : 'dropped' } })
    expect(state.lockedGrant).toBe(true)
    expect(state.accountLookups).toBe(0)
    expect(state.audits).toHaveLength(1)
    expect(state.audits[0]!.slice(1, 5)).toEqual(['platform:00000000-0000-4000-8000-000000000001', `demo.${action === 'extend' ? 'extended' : 'dropped'}`, slug, reason])
  })

  it.each([
    ['revoked', []],
    ['revoked then regranted', [{ ...actor, grant_id: '00000000-0000-4000-8000-000000000002' }]],
    ['replacement issuer', [{ ...actor, issuer: 'staff-replacement', grant_id: '00000000-0000-4000-8000-000000000003' }]],
    ['reused numeric user', [{ ...actor, subject: '00000000-0000-4000-8000-000000000008', grant_id: '00000000-0000-4000-8000-000000000004' }]],
    ['different capability', [{ ...actor, capability: 'workspaces.read' as const }]],
  ])('refuses a stale actor after %s without a mutation or action audit', async (_fault, grants) => {
    const { pool, state } = database(grants)
    await expect(platformAction(pool, action)).rejects.toMatchObject({ code: 'forbidden', status: 403 })
    expect(state).toMatchObject({ extended: 0, dropped: false, audits: [] })
  })

  it.each([false, true])('preserves CLI mutation and audit behavior with dryRun=%s', async dryRun => {
    const { pool, state } = database([])
    const who = { operator: 'cli:alice', reason, dryRun }
    const answer = action === 'extend' ? await extendDemo(pool, who, { slug, hours: 2 }) : await dropDemo(pool, who, { slug, clearCooldown: false })
    expect(answer.outcome).toBe(action === 'extend' ? 'extended' : 'dropped')
    expect(state.extended).toBe(!dryRun && action === 'extend' ? 1 : 0)
    expect(state.dropped).toBe(!dryRun && action === 'drop')
    expect(state.audits.map(row => row[1])).toEqual(dryRun ? [] : ['cli:alice'])
  })
})


describe('demo console account authority remains separate from platform grants', () => {
  it('pins the active console account grant and audits the numeric console label', async () => {
    const { pool, state } = database([], { active: true, roles: ['operations'] })
    expect(await dropDemo(pool, { operator: 'account:7', accountId: 7, reason }, { slug, clearCooldown: false })).toMatchObject({ outcome: 'dropped' })
    expect(state.lockedAccount).toBe(true)
    expect(state.platformLookups).toBe(0)
    expect(state.audits).toHaveLength(1)
    expect(state.audits[0]!.slice(1, 5)).toEqual(['account:7', 'demo.dropped', slug, reason])
  })

  it.each([
    ['disabled account', { active: false, roles: ['operations'] }],
    ['removed operations role', { active: true, roles: ['support'] }],
  ])('refuses %s even when a platform grant has the same numeric metadata', async (_fault, account) => {
    const { pool, state } = database([actor], account)
    await expect(dropDemo(pool, { operator: 'account:7', accountId: 7, reason }, { slug, clearCooldown: false })).rejects.toMatchObject({ code: 'forbidden', status: 403 })
    expect(state).toMatchObject({ extended: 0, dropped: false, audits: [] })
  })

  it('refuses a stale platform grant even when a console operations role has the same numeric metadata', async () => {
    const { pool, state } = database([], { active: true, roles: ['operations'] })
    await expect(platformAction(pool, 'drop')).rejects.toMatchObject({ code: 'forbidden', status: 403 })
    expect(state).toMatchObject({ extended: 0, dropped: false, audits: [] })
  })
})
