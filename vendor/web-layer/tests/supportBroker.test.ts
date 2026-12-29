import { describe, expect, it, vi } from 'vitest'
import { SupportBroker } from '../server/utils/supportBroker/broker'

const workspace = '11111111-1111-4111-8111-111111111111'
const entry = '22222222-2222-4222-8222-222222222222'
const grant = '33333333-3333-4333-8333-333333333333'
const subject = '44444444-4444-4444-8444-444444444444'
const principal = { actor_user_id: 42, actor_subject: subject, employee_name: 'Sara', staff_grant: 'a'.repeat(64) }
const pin = { entry_id: entry, workspace_id: workspace, host: 'customer.example.test', database: 'customer_db', grant_id: grant }
function setup(options: { maxEntries?: number; now?: () => number } = {}) {
  let staff: unknown = { ...principal }
  let cp: unknown = { ...pin }
  const calls: { path: string; actor: unknown; input: unknown }[] = []
  const broker = new SupportBroker({ issuer: 'vendor', maxEntries: options.maxEntries ?? 10, now: options.now ?? (() => 1_800_000_000_000),
    principal: async (session) => { expect(session).toBe('secret-session'); return staff },
    control: async (path, actor, input) => { calls.push({ path, actor, input }); return path.endsWith('/issue') ? { ...pin, token: 'signed-ticket', expires_at: 1_800_000_060 } : cp },
  })
  return { broker, calls, setStaff: (v: unknown) => { staff = v }, setCp: (v: unknown) => { cp = v } }
}
const request = { entry_id: entry, workspace_id: workspace, database: 'customer_db' }
const issue = { workspace_id: workspace, reason: 'Investigate outage' }

describe('server-only support reference', () => {
  it('issues only the browser ticket and pins exact live identities for every later check', async () => {
    const s = setup()
    expect(await s.broker.issue('secret-session', issue)).toEqual({ token: 'signed-ticket', host: 'customer.example.test' })
    const expected = { entry_id: entry, workspace_id: workspace, issuer: 'vendor', subject, grant_id: grant, employee_id: 42, employee_name: 'Sara', reason: 'Investigate outage' }
    expect(await s.broker.check(request)).toEqual(expected)
    expect(await s.broker.check(request)).toEqual(expected)
    expect(s.calls).toEqual([
      { path: `/v1/platform/workspaces/${workspace}/support/issue`, actor: principal, input: { employee_name: 'Sara', reason: 'Investigate outage', staff_grant: 'a'.repeat(64) } },
      ...Array.from({ length: 2 }, () => ({ path: `/v1/platform/workspaces/${workspace}/support/check`, actor: principal, input: { entry_id: entry, grant_id: grant, staff_grant: 'a'.repeat(64) } })),
    ])
  })
  it.each([
    { ...principal, staff_grant: 'b'.repeat(64) }, { ...principal, actor_subject: '55555555-5555-4555-8555-555555555555' },
    { ...principal, actor_user_id: 9 }, { ...principal, employee_name: 'Changed' }, null,
  ])('terminates a reference when the original staff authority changes: %j', async (replacement) => {
    const s = setup(); await s.broker.issue('secret-session', issue); s.setStaff(replacement)
    await expect(s.broker.check(request)).rejects.toThrow('support_denied')
    s.setStaff(principal); await expect(s.broker.check(request)).rejects.toThrow('support_denied')
  })
  it.each([
    { ...pin, grant_id: '55555555-5555-4555-8555-555555555555' }, { ...pin, database: 'foreign_db' },
    { ...pin, host: 'foreign.example.test' }, { ...pin, workspace_id: entry }, { ...pin, entry_id: workspace }, null,
  ])('terminates a reference on stale or foreign CP authority: %j', async (replacement) => {
    const s = setup(); await s.broker.issue('secret-session', issue); s.setCp(replacement)
    await expect(s.broker.check(request)).rejects.toThrow('support_denied')
    s.setCp(pin); await expect(s.broker.check(request)).rejects.toThrow('support_denied')
  })
  it('rejects client identity injection and foreign database without damaging the pinned workspace', async () => {
    const s = setup()
    await expect(s.broker.issue('secret-session', { ...issue, actor_user_id: 1 })).rejects.toThrow('support_denied')
    await s.broker.issue('secret-session', issue)
    await expect(s.broker.check({ ...request, database: 'other' })).rejects.toThrow('support_denied')
    expect(await s.broker.check(request)).toHaveProperty('entry_id', entry)
    await expect(s.broker.check({ ...request, workspace_id: entry })).rejects.toThrow('support_denied')
    expect(await s.broker.check(request)).toHaveProperty('entry_id', entry)
    await expect(setup().broker.check(request)).rejects.toThrow('support_denied')
  })
  it('expires at thirty minutes and bounds references without replacement', async () => {
    let now = 1_800_000_000_000
    const s = setup({ maxEntries: 1, now: () => now }); await s.broker.issue('secret-session', issue)
    await expect(s.broker.issue('secret-session', issue)).rejects.toThrow('support_denied')
    now += 30 * 60 * 1000
    await expect(s.broker.check(request)).rejects.toThrow('support_denied')
  })
  it('allows sixty-second CP tickets when upstream work crosses the next second', async () => {
    let now = 1_800_000_000_900
    const b = new SupportBroker({ issuer: 'vendor', now: () => now, principal: async () => { now += 200; return principal },
      control: async () => ({ ...pin, token: 'ticket', expires_at: 1_800_000_061 }),
    })
    expect(await b.issue('secret-session', issue)).toEqual({ token: 'ticket', host: 'customer.example.test' }); b.close()
  })
  it('releases idle expired session references without waiting for the next request', async () => {
    vi.useFakeTimers()
    try {
      vi.setSystemTime(1_800_000_000_000)
      const b = new SupportBroker({ issuer: 'vendor', now: Date.now, principal: async () => principal,
        control: async path => path.endsWith('/issue') ? { ...pin, token: 'ticket', expires_at: 1_800_000_060 } : pin,
      })
      await b.issue('secret-session', issue)
      await vi.advanceTimersByTimeAsync(30 * 60 * 1000)
      vi.setSystemTime(1_800_000_000_000)
      await expect(b.check(request)).rejects.toThrow('support_denied'); b.close()
    } finally { vi.useRealTimers() }
  })
  it.each(['line\nbreak', 'reason\u0085next'])('rejects control characters in reasons: %j', async reason => {
    await expect(setup().broker.issue('secret-session', { ...issue, reason })).rejects.toThrow('support_denied')
  })
  it('accepts registered DNS names with consecutive hyphens but rejects URL-shaped hosts', async () => {
    for (const host of ['xn--example.customer.test', 'https://customer.test/path']) {
      const b = new SupportBroker({ issuer: 'vendor', now: () => 1_800_000_000_000, principal: async () => principal,
        control: async () => ({ ...pin, host, token: 'ticket', expires_at: 1_800_000_060 }),
      })
      if (host.startsWith('xn--')) expect(await b.issue('secret-session', issue)).toEqual({ token: 'ticket', host })
      else await expect(b.issue('secret-session', issue)).rejects.toThrow('support_denied')
      b.close()
    }
  })
  it('cannot publish an older successful check after another concurrent check revokes it', async () => {
    let count = 0
    let release!: (v: unknown) => void
    const broker = new SupportBroker({ issuer: 'vendor', now: () => 1_800_000_000_000,
      principal: async () => principal,
      control: async (path) => {
        if (path.endsWith('/issue')) return { ...pin, token: 'ticket', expires_at: 1_800_000_060 }
        if (++count === 1) return new Promise(resolve => { release = resolve })
        throw new Error('upstream error with secrets')
      },
    })
    await broker.issue('secret-session', issue)
    const first = broker.check(request)
    await Promise.resolve(); await Promise.resolve()
    await expect(broker.check(request)).rejects.toThrow('support_denied')
    release(pin)
    await expect(first).rejects.toThrow('support_denied')
  })
})
