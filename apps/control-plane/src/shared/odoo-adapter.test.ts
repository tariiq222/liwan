import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import type { CaptureJob } from './job-worker.js'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openEffectChannel } from './effect-channel.js'
import { createOdooAdapter } from './odoo-adapter.js'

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
afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs(); rmSync(root, { recursive: true }) })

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

describe('an on-demand backup', () => {
  const requestId = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
  const job: CaptureJob = { schemaVersion: 1, operation: 'capture', requestId, binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 } }
  const permit = () => join(root, 'permit')
  beforeEach(() => {
    writeFileSync(permit(), JSON.stringify({ commit: 'a'.repeat(40), state: 'committed', at: '2026-12-23T09:00:00Z' }))
    vi.stubEnv('LIWAN_LOCAL_WORKER_PERMIT', permit())
    vi.spyOn(console, 'info').mockImplementation(() => {})
  })
  afterEach(() => { vi.restoreAllMocks() })

  /** A running backup whose gate is the mocked channel; `ended` is its answer or the message of what stopped it. */
  async function capturing(assertOwned = vi.fn(async () => {}), signal = new AbortController().signal, backupSocket: string | undefined = '/run/backup.sock') {
    vi.mocked(openEffectChannel).mockClear()
    const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json'), backupSocket } as Parameters<typeof createOdooAdapter>[1]
    const ended = createOdooAdapter({} as Pool, config, signal).capture!({ job, assertOwned }).catch((error: Error) => error.message)
    await vi.advanceTimersByTimeAsync(0)
    return { ended, assertOwned }
  }

  it('asks the backup instance for the tenant and the request alone, proves its lease every 15 seconds and may run for hours', async () => {
    const { ended, assertOwned } = await capturing()
    expect(channel).toMatchObject({ effect: 'tenant_backup_effect', scope: 'backup', request: { schemaVersion: 1, tenantId: 'a', requestId } })
    expect(JSON.stringify(channel.request)).not.toContain('db_a')
    for (let spent = 0; spent < 180; spent += 20) {
      await vi.advanceTimersByTimeAsync(20 * MINUTE)
      channel.onLine('{"progress":true}')
    }
    expect(assertOwned).toHaveBeenCalledTimes(1 + 9 * 20 * 4)
    channel.onLine('{"result":{"state":"captured","capturedAt":"2026-12-23T12:30:00+03:00"}}')
    channel.onClose(0)
    expect(await ended).toEqual({ capturedAt: '2026-12-23T09:30:00.000Z' })
    await vi.advanceTimersByTimeAsync(MINUTE)
    expect(assertOwned).toHaveBeenCalledTimes(1 + 9 * 20 * 4)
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

  it('stops within seconds of a release taking the worker permit away, and does not start without one', async () => {
    const { ended } = await capturing()
    rmSync(permit())
    await vi.advanceTimersByTimeAsync(2_000)
    expect(await ended).toBe('release_in_progress')
    expect(await (await capturing()).ended).toBe('release_in_progress')
    expect(openEffectChannel).not.toHaveBeenCalled()
  })

  it('stops with the worker, and opens nothing without a socket or once the lease is gone', async () => {
    const controller = new AbortController()
    const { ended } = await capturing(undefined, controller.signal)
    controller.abort()
    expect(await ended).toBe('shared_worker_stopping')
    expect(await (await capturing(undefined, undefined, '')).ended).toBe('backup_unavailable')
    expect(await (await capturing(vi.fn(async (): Promise<void> => { throw new Error('shared_lease_lost') }))).ended).toBe('shared_lease_lost')
    expect(openEffectChannel).not.toHaveBeenCalled()
  })
})
