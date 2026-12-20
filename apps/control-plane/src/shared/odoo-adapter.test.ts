import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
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
