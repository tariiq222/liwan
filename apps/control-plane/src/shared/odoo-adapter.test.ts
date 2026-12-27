import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import type { CaptureJob } from './job-worker.js'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openEffectChannel } from './effect-channel.js'
import { foundingDigest, type FoundingPayload } from './founding-payload.js'
import { createOdooAdapter } from './odoo-adapter.js'
import { bindJob, businessKey, payloadDigest } from './provisioning.js'

vi.mock('./effect-channel.js', () => ({ openEffectChannel: vi.fn() }))

const MINUTE = 60_000
let root: string
let channel: Parameters<typeof openEffectChannel>[0]
beforeEach(() => {
  root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-odoo-adapter-')))
  for (const name of ['compose.yml', 'runtime.env']) writeFileSync(join(root, name), '')
  writeFileSync(join(root, 'config.json'), JSON.stringify({ schemaVersion: 1, projectName: 'liwan-saas-adapter', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'local.test' }))
  vi.mocked(openEffectChannel).mockImplementation(input => { channel = input; return { send: vi.fn(), stop: () => input.onClose(null) } })
  vi.useFakeTimers()
})
afterEach(() => { vi.useRealTimers(); rmSync(root, { recursive: true }) })

/** An observation of one backup whose effect is the mocked channel. */
async function observing() {
  const id = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
  const job = { schemaVersion: 1, requestId: id, binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 }, operation: 'backup' } as SharedJob
  const pool = { query: async (sql: string) => sql.includes('FROM shared_jobs') ? { rowCount: 1, rows: [{ id, control_tenant_id: id, issuer: 'vendor', actor_uid: 7 }] } : { rowCount: 0, rows: [] } } as unknown as Pool
  const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json') } as Parameters<typeof createOdooAdapter>[1]
  const failed = vi.fn()
  const result = createOdooAdapter(pool, config, new AbortController().signal).observe(job, failed)
  await vi.advanceTimersByTimeAsync(0)
  return { result, failed }
}

it('lets an effect that reports progress run past any total time', async () => {
  const { result, failed } = await observing()
  for (let spent = 0; spent < 180; spent += 20) {
    await vi.advanceTimersByTimeAsync(20 * MINUTE)
    channel.onLine('{"progress":true}')
  }
  channel.onLine('{"result":{"state":"absent"}}')
  channel.onClose(0)
  expect(await result).toEqual({ state: 'absent' })
  expect(failed).not.toHaveBeenCalled()
})

it('stops an effect that says nothing for half an hour, under its own code', async () => {
  const { result, failed } = await observing()
  await vi.advanceTimersByTimeAsync(31 * MINUTE)
  expect(await result).toEqual({ state: 'unknown' })
  expect(failed).toHaveBeenCalledWith(Error('shared_effect_timeout'))
})

describe('a provision', () => {
  const id = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
  const founding: FoundingPayload = { supportAccount: { name: 'فريق ليوان', login: 'team@liwan.test' }, profile: { city: 'الرياض' } }
  const jobOf = (foundingSha256?: string) => bindJob({ schemaVersion: 1, requestId: id, binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 }, operation: 'provision',
    catalog: { version: 'v1', tier: 'core', sourceSha256: 'a'.repeat(64) }, policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': 1, 'storage.limit_mb': 1 } }, ...(foundingSha256 ? { foundingSha256 } : {}) })
  /** The request each action sends for a job and the payload its row holds; the effect is stopped at once. */
  async function sent(job: SharedJob, stored: FoundingPayload | null) {
    vi.mocked(openEffectChannel).mockClear()
    const row = { admin_name: 'A', admin_login: 'a@example.test', host: 'a.local.test', issuer: 'vendor', actor_uid: 7, request_id: id, control_tenant_id: id, founding: stored, name: 'Company' }
    const pool = { query: async () => ({ rowCount: 1, rows: [row] }) } as unknown as Pool
    const adapter = createOdooAdapter(pool, { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json') } as Parameters<typeof createOdooAdapter>[1], new AbortController().signal)
    const errors: unknown[] = []
    const observed = adapter.observe(job, error => { errors.push(error) })
    await vi.advanceTimersByTimeAsync(0)
    if (vi.mocked(openEffectChannel).mock.calls.length) channel.onClose(null)
    expect(await observed).toEqual({ state: 'unknown' })
    const applied = adapter.applyFenced({ job, attemptId: id, fence: 1, assertOwned: async () => {} }).catch((error: unknown) => { errors.push(error) })
    await vi.advanceTimersByTimeAsync(0)
    if (vi.mocked(openEffectChannel).mock.calls.length) channel.onClose(null)
    await applied
    return { requests: vi.mocked(openEffectChannel).mock.calls.map(([input]) => input.request), errors }
  }

  it('sends the stored payload, the same one, with observe and apply', async () => {
    const { requests } = await sent(jobOf(foundingDigest(founding)), founding)
    expect(requests).toMatchObject([{ action: 'observe', founding }, { action: 'apply', founding }])
  })

  it('without a payload sends the bytes it sent before founding existed', async () => {
    const job = jobOf()
    const { requests } = await sent(job, null)
    const common = { job, businessKey: businessKey(job), payloadDigest: payloadDigest(job), admin: { name: 'A', login: 'a@example.test' }, companyName: 'Company', host: 'a.local.test', controlTenantId: id }
    expect(requests.map(request => JSON.stringify(request))).toEqual([JSON.stringify({ action: 'observe', ...common }), JSON.stringify({ action: 'apply', ...common, attemptId: id, fence: 1 })])
  })

  it.each<[string, string | undefined, FoundingPayload | null]>([['a digest and no stored payload', 'b'.repeat(64), null], ['the digest of another payload', 'b'.repeat(64), founding], ['no digest beside a stored payload', undefined, founding]])('with %s is refused before the gate is called', async (_name, digest, stored) => {
    const { requests, errors } = await sent(jobOf(digest), stored)
    expect(requests).toEqual([])
    expect(errors).toEqual([Error('shared_job_identity_corrupt'), Error('shared_job_identity_corrupt')])
  })
})

describe('an on-demand backup', () => {
  const requestId = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
  const job: CaptureJob = { schemaVersion: 1, operation: 'capture', requestId, binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 } }

  /** A running backup whose gate is the mocked channel; `ended` is its answer or the message of what stopped it. */
  async function capturing(assertOwned = vi.fn(async () => {}), stopping = new AbortController().signal, backupSocket = '/run/backup.sock') {
    vi.mocked(openEffectChannel).mockClear()
    const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json'), backupSocket } as Parameters<typeof createOdooAdapter>[1]
    const ended = createOdooAdapter({} as Pool, config, new AbortController().signal).capture!({ job, assertOwned, stopping }).catch((error: Error) => error.message)
    await vi.advanceTimersByTimeAsync(0)
    return { ended, assertOwned }
  }

  it('asks the backup instance for the tenant and the request alone, proves its lease every 15 seconds and may run for hours', async () => {
    const { ended, assertOwned } = await capturing()
    expect(channel).toMatchObject({ effect: 'tenant_backup_effect', scope: 'backup', request: { schemaVersion: 1, tenantId: 'a', requestId } })
    expect(JSON.stringify(channel.request)).not.toContain('db_a')
    for (let spent = 0; spent < 160; spent += 20) {
      await vi.advanceTimersByTimeAsync(20 * MINUTE)
      channel.onLine('{"progress":true}')
    }
    expect(assertOwned).toHaveBeenCalledTimes(1 + 8 * 20 * 4)
    channel.onLine('{"result":{"state":"captured","capturedAt":"2026-12-23T12:30:00+03:00"}}')
    channel.onClose(0)
    expect(await ended).toEqual({ capturedAt: '2026-12-23T09:30:00.000Z' })
    await vi.advanceTimersByTimeAsync(MINUTE)
    expect(assertOwned).toHaveBeenCalledTimes(1 + 8 * 20 * 4)
  })

  it('stops when it says nothing for half an hour', async () => {
    const { ended } = await capturing()
    await vi.advanceTimersByTimeAsync(31 * MINUTE)
    expect(await ended).toBe('shared_effect_timeout')
  })

  it.each(['shared_lease_lost', 'shared_job_forbidden', 'tenant_operations_unavailable'])('stops when its next proof fails with %s', async code => {
    const assertOwned = vi.fn(async () => {})
    const { ended } = await capturing(assertOwned)
    assertOwned.mockRejectedValue(new Error(code))
    await vi.advanceTimersByTimeAsync(15_000)
    expect(await ended).toBe(code)
  })

  const databaseAway = () => Object.assign(new Error('terminating connection due to administrator command'), { code: '57P01' })
  it('goes on after a database that was away for some proofs, and its lease counts from the last one', async () => {
    const assertOwned = vi.fn(async () => {})
    const { ended } = await capturing(assertOwned)
    for (let outage = 0; outage < 3; outage++) {
      for (let missed = 0; missed < 6; missed++) assertOwned.mockRejectedValueOnce(databaseAway())
      await vi.advanceTimersByTimeAsync(7 * 15_000)
    }
    expect(assertOwned).toHaveBeenCalledTimes(1 + 21)
    channel.onLine('{"result":{"state":"captured","capturedAt":"2026-12-23T09:30:00Z"}}')
    channel.onClose(0)
    expect(await ended).toEqual({ capturedAt: '2026-12-23T09:30:00.000Z' })
  })

  it.each<[string, () => Promise<void>]>([['stays away', async () => { throw databaseAway() }], ['never answers', () => new Promise<void>(() => {})]])('stops when the lease ends because the database %s', async (_name, proof) => {
    const assertOwned = vi.fn(async () => {})
    const settled = vi.fn()
    const { ended } = await capturing(assertOwned)
    void ended.then(settled)
    assertOwned.mockImplementation(proof)
    await vi.advanceTimersByTimeAsync(119_000)
    expect(settled).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(await ended).toBe('shared_lease_lost')
  })

  it('stops after 2 hours and 42 minutes in all, however much it still moves', async () => {
    const { ended } = await capturing()
    const settled = vi.fn()
    void ended.then(settled)
    for (let minute = 0; minute < 162; minute++) { await vi.advanceTimersByTimeAsync(MINUTE); channel.onLine('{"progress":true}') }
    expect(settled).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(MINUTE)
    expect(await ended).toBe('stage_ceiling')
  })

  it.each(['release_in_progress', 'shared_worker_stopping'])('stops at once with the reason %s, and does not start behind it', async code => {
    const halt = new AbortController()
    const { ended } = await capturing(undefined, halt.signal)
    halt.abort(new Error(code))
    expect(await ended).toBe(code)
    expect(await (await capturing(undefined, halt.signal)).ended).toBe(code)
    expect(openEffectChannel).not.toHaveBeenCalled()
  })

  it('keeps its place until the host has ended the stopped capture', async () => {
    const halt = new AbortController(), stop = vi.fn(), settled = vi.fn()
    vi.mocked(openEffectChannel).mockImplementation(input => { channel = input; return { send: vi.fn(), stop } })
    const { ended } = await capturing(undefined, halt.signal)
    void ended.then(settled)
    halt.abort(new Error('release_in_progress'))
    await vi.advanceTimersByTimeAsync(MINUTE)
    expect(stop).toHaveBeenCalledTimes(1)
    expect(settled).not.toHaveBeenCalled()
    channel.onClose(null)
    expect(await ended).toBe('release_in_progress')
  })

  it('opens nothing without a socket or once the lease is gone', async () => {
    expect(await (await capturing(undefined, undefined, '')).ended).toBe('backup_unavailable')
    expect(await (await capturing(vi.fn(async (): Promise<void> => { throw new Error('shared_lease_lost') }))).ended).toBe('shared_lease_lost')
    expect(openEffectChannel).not.toHaveBeenCalled()
  })
})
