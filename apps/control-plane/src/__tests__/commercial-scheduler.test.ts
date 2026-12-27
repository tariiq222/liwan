import { describe, expect, it, vi } from 'vitest';
import { createCommercialScheduler } from '../commercial/scheduler.js';

describe('commercial scheduler', () => {
  it('exports the shared-worker scheduler factory', () => {
    expect(createCommercialScheduler).toBeTypeOf('function');
  });

  it('starts usage collection in the background, once at a time, without holding the tick', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {})
    const row = { tenant_id: 't', database_name: 'd', registry_revision: '1' }
    const pool = {
      connect: async () => ({ query: async () => ({ rows: [{ ok: true }] }), release() {} }),
      query: async (sql: string) => ((String(sql).includes('usage_collection_attempts') && String(sql).includes('SELECT x.tenant_id')) || String(sql).startsWith('SELECT 1 FROM shared_registry_bindings') ? { rows: [row], rowCount: 1 } : { rows: [], rowCount: 0 }),
    }
    let calls = 0
    let now = 0
    const scheduler = createCommercialScheduler({
      pool: pool as never, config: {} as never, env: {}, clock: () => now, log: () => {},
      usageRunner: () => { calls++; return new Promise(() => {}) },
    })
    await scheduler.tick()
    await new Promise(r => setTimeout(r, 20))
    expect(calls).toBe(1)
    now += 10 * 60 * 1000
    await scheduler.tick()
    await new Promise(r => setTimeout(r, 20))
    expect(calls).toBe(1)  // single flight: the first run is still in progress
  });

  it('uses a wall-clock interval (default 300 s, capped at 500 s), not a tick count', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {})
    const run = async (env: Record<string, string>, stepMs: number, ticks: number) => {
      let calls = 0, now = 1_000_000
      const pool = {
        connect: async () => ({ query: async () => ({ rows: [{ ok: true }] }), release() {} }),
        query: async (sql: string) => (String(sql).includes('SELECT x.tenant_id') || String(sql).startsWith('SELECT 1 FROM shared_registry_bindings') ? { rows: [{ tenant_id: 't', database_name: 'd', registry_revision: '1' }], rowCount: 1 } : { rows: [], rowCount: 0 }),
      }
      const scheduler = createCommercialScheduler({ pool: pool as never, config: {} as never, env, clock: () => now, log: () => {}, usageRunner: async () => { calls++; return null } })
      for (let i = 0; i < ticks; i++) { await scheduler.tick(); await scheduler.usageIdle(); now += stepMs }
      return calls
    }
    expect(await run({}, 1000, 20)).toBe(1)                       // 20 s of ticks: one run
    expect(await run({}, 100_000, 7)).toBe(3)                     // 600 s: runs at 0, 300, 600 s
    expect(await run({ LIWAN_COMMERCIAL_USAGE_INTERVAL_SEC: '999999' }, 100_000, 7)).toBe(2)  // capped at 500 s: runs at 0 and 500 s
    expect(await run({ LIWAN_COMMERCIAL_USAGE_INTERVAL_SEC: 'junk' }, 100_000, 7)).toBe(3)    // invalid: default
  });

  it('retries a lock-skipped usage run after 30 s, logs it once, and then waits a full interval after a real run', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {})
    let locked = true, now = 1_000_000, calls = 0
    const logs: string[] = []
    const pool = {
      connect: async () => ({ query: async (sql: string) => { if (sql.includes('pg_try_advisory_lock')) calls++; return { rows: [{ ok: sql.includes('unlock') ? true : !locked }] } }, release() {} }),
      query: async () => ({ rows: [], rowCount: 0 }),
    }
    const scheduler = createCommercialScheduler({ pool: pool as never, config: {} as never, env: {}, clock: () => now, log: m => { logs.push(m) }, usageRunner: async () => null })
    const step = async (ms: number) => { now += ms; await scheduler.tick(); await scheduler.usageIdle() }
    await scheduler.tick(); await scheduler.usageIdle()
    await step(10_000); await step(10_000)           // within 30 s: no new attempt
    await step(15_000); await step(31_000)           // retried twice, still locked
    expect(logs.filter(m => m.startsWith('usage skipped'))).toHaveLength(1)
    locked = false
    await step(31_000)                               // runs for real
    const after = logs.length
    await step(100_000); await step(100_000)         // under the 300 s interval: nothing
    expect(logs).toHaveLength(after)
    await step(120_000)
    expect(calls).toBe(5)  // 0 s, 35 s, 66 s (locked) retries, 97 s real, then 317 s
  });

  it('does not start a usage run once the worker is stopping', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {})
    const stop = new AbortController(); stop.abort()
    let calls = 0
    const pool = { connect: async () => ({ query: async () => ({ rows: [{ ok: true }] }), release() {} }), query: async () => ({ rows: [], rowCount: 0 }) }
    const scheduler = createCommercialScheduler({ pool: pool as never, config: {} as never, env: {}, log: () => {}, signal: stop.signal, usageRunner: async () => { calls++; return null } })
    await scheduler.tick(); await scheduler.usageIdle()
    expect(calls).toBe(0)
  });
  it.each([[0, 'UPDATE commercial_outbox SET attempts = attempts + 1'], [4, "UPDATE commercial_outbox SET status='failed'"]])(
    'an invitation.issue failure at %i earlier attempts is %s', async (attempts, expected) => {
      vi.spyOn(console, 'debug').mockImplementation(() => {})
      const writes: string[] = []
      const pool = {
        query: async (sql: string, params: unknown[] = []) => {
          const text = String(sql)
          if (text.includes('FOR UPDATE SKIP LOCKED') && (params[0] as string[]).includes('invitation.issue')) {
            return { rows: [{ id: 'row-1', created_at: new Date(1000), payload: { subscription_id: 'sub-1' }, attempts }], rowCount: 1 }
          }
          if (text.includes('FROM subscriptions s JOIN customers c')) throw new Error('database_hiccup')
          // The deletion-code sweep is its own job and is not an invitation write.
          if (text.startsWith('UPDATE commercial_outbox') && !text.includes('tenant_deletion_requests')) writes.push(text.replace(/\s+/g, ' ').trim())
          return { rows: [], rowCount: 0 }
        },
      }
      const log = vi.fn()
      await createCommercialScheduler({ pool: pool as never, config: {} as never, env: {}, log }).tick()
      expect(writes).toHaveLength(1)
      expect(writes[0]!.startsWith(expected)).toBe(true)
      expect(log).toHaveBeenCalledWith(`invitation.issue row-1 failed (attempt ${attempts + 1})`, expect.objectContaining({ message: 'database_hiccup' }))
    });
  // The tick is the proof the worker ran, not the proof an invitation exists: a subscription that cannot yet name its
  // manager writes nothing, so the row must be refused and retried, never closed as done with no invitation behind it.
  it.each([0, 4])('keeps an invitation.issue row open when the subscription named no manager (%i earlier attempts)', async attempts => {
    vi.spyOn(console, 'debug').mockImplementation(() => {})
    const writes: Array<{ text: string; params: unknown[] }> = []
    const pool = {
      query: async (sql: string, params: unknown[] = []) => {
        const text = String(sql)
        if (text.includes('FOR UPDATE SKIP LOCKED') && (params[0] as string[]).includes('invitation.issue')) {
          return { rows: [{ id: 'row-1', created_at: new Date(1000), payload: { subscription_id: 'sub-1' }, attempts }], rowCount: 1 }
        }
        if (text.includes('FROM subscriptions s JOIN customers c')) {
          return { rows: [{ customer_id: 'c-1', tenant_id: 't-1', applied_revision_id: 'r-1', admin_login: null }], rowCount: 1 }
        }
        if (text.startsWith('UPDATE commercial_outbox') && !text.includes('tenant_deletion_requests')) writes.push({ text: text.replace(/\s+/g, ' ').trim(), params })
        return { rows: [], rowCount: 0 }
      },
    }
    const log = vi.fn()
    await createCommercialScheduler({ pool: pool as never, config: {} as never, env: {}, log }).tick()
    expect(writes.some(w => w.text.startsWith("UPDATE commercial_outbox SET status='done'"))).toBe(false)
    expect(writes).toHaveLength(1)
    expect(writes[0]!.text.startsWith(attempts + 1 >= 5 ? "UPDATE commercial_outbox SET status='failed'" : 'UPDATE commercial_outbox SET attempts = attempts + 1')).toBe(true)
    expect(writes[0]!.params[1]).toBe('not_ready')
    expect(log).toHaveBeenCalledWith(`invitation.issue row-1 failed (attempt ${attempts + 1})`, expect.objectContaining({ message: 'not_ready' }))
  })

  it('pushes tenant status before a workspace deletion can hold the tick', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {})
    const seen: string[] = []
    const pool = { query: async (sql: string) => {
      if (sql.includes('ORDER BY (st.suspension_reason')) seen.push('tenant-status')
      if (sql.includes('deletion_enabled_since')) seen.push('tenant-deletion-run')
      return { rows: [], rowCount: 0 }
    } }
    const scheduler = createCommercialScheduler({ pool: pool as never, config: { tenantRegistryPath: '/unused' } as never, env: {}, log: () => {},
      tenantStatusRunner: async () => {}, tenantDeletionEffects: {} as never })
    await scheduler.tick()
    expect(seen.slice(0, 2)).toEqual(['tenant-status', 'tenant-deletion-run'])
  });
});
