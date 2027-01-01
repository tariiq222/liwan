import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import type { SharedJob, SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import type { CaptureJob } from './job-worker.js'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openEffectChannel } from './effect-channel.js'
import { foundingDigest, type FoundingPayload } from './founding-payload.js'
import { createOdooAdapter } from './odoo-adapter.js'
import { bindJob, businessKey, payloadDigest } from './provisioning.js'

vi.mock('./effect-channel.js', async original => ({ ...await original<typeof import('./effect-channel.js')>(), openEffectChannel: vi.fn() }))
vi.mock('./subscription-reconfigure.js', () => ({ assertReconfigureAuthority: async () => {} }))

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
async function observing(signal = new AbortController().signal) {
  const id = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
  const job = { schemaVersion: 1, requestId: id, binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 }, operation: 'backup' } as SharedJob
  const pool = { query: async (sql: string) => sql.includes('FROM shared_jobs') ? { rowCount: 1, rows: [{ id, control_tenant_id: id, issuer: 'vendor', actor_uid: 7 }] } : { rowCount: 0, rows: [] } } as unknown as Pool
  const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json') } as Parameters<typeof createOdooAdapter>[1]
  const failed = vi.fn()
  const result = createOdooAdapter(pool, config, signal).observe(job, failed)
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

it('names a worker that stops as the reason an observation under way could not be made', async () => {
  const halt = new AbortController()
  const { result, failed } = await observing(halt.signal)
  halt.abort()
  expect(await result).toEqual({ state: 'unknown' })
  expect(failed).toHaveBeenCalledWith(Error('shared_worker_stopping'))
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

  it('observes a founding payload without admission but refuses physical apply with stripped execution proof', async () => {
    const { requests, errors } = await sent(jobOf(foundingDigest(founding)), founding)
    expect(requests).toMatchObject([{ action: 'observe', founding }])
    expect(errors.at(-1)).toEqual(Error('founding_execution_unconfirmed'))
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

  it.each(['valid','wrong-grant','missing-receipt','nonzero-exit'])('requires an exact stopped receipt over the original private channel: %s', async outcome => {
    const job=jobOf(foundingDigest(founding))
    const binding={subscription_id:41,source_revision:3,job_id:id,request_id:id,control_tenant_id:id,attempt_id:id,fence:2,payload_digest:payloadDigest(job),founding_digest:foundingDigest(founding),database:'db_a',filestore:'db_a',host:'a.local.test'}
    const grant={execution_id:'44444444-4444-4444-8444-444444444444',generation:1,deadline_at:'2020-01-01T00:00:00Z'}
    const proof={binding,grant}
    const stored={...binding,database_name:binding.database,execution_id:grant.execution_id,generation:grant.generation,deadline_at:new Date(grant.deadline_at),state:'closing'}
    const row={id,control_tenant_id:id,payload:job,payload_digest:payloadDigest(job),business_key:businessKey(job),attempt_id:id,fence:2,host:binding.host}
    const pool={query:async(sql:string)=>({rowCount:1,rows:[sql.includes('billing_source_founding_executions')?stored:row]})} as unknown as Pool
    const adapter=createOdooAdapter(pool,{sharedRuntimeConfigPath:join(root,'config.json'),tenantRegistryPath:join(root,'registry.json')} as Parameters<typeof createOdooAdapter>[1],new AbortController().signal)
    const closed=adapter.closeFounding!(proof).catch((error:Error)=>error.message)
    await vi.advanceTimersByTimeAsync(0)
    expect(channel.request).toEqual({action:'close_founding',job,businessKey:businessKey(job),payloadDigest:payloadDigest(job),controlTenantId:id,host:'a.local.test',attemptId:id,fence:2,foundingExecution:proof})
    const receipt={closed:true,receipt_id:'55555555-5555-4555-8555-555555555555',foundingExecution:outcome==='wrong-grant'?{binding,grant:{...grant,generation:2}}:proof}
    channel.onLine(JSON.stringify({result:outcome==='missing-receipt'?{closed:true,foundingExecution:proof}:receipt}))
    channel.onClose(outcome==='nonzero-exit'?1:0)
    expect(await closed).toEqual(outcome==='valid'?receipt:'founding_execution_close_unverified')
  })
})

describe('a delivery', () => {
  const job = { binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 }, host: 'a.local.test', controlTenantId: 'a', authority: {} } as SharedReconfigureJob

  /** A running delivery whose effect is the mocked channel; `ended` is the message of what stopped it. */
  async function delivering() {
    const client = { query: async () => ({ rowCount: 0, rows: [] }), release: () => {} }
    const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json') } as Parameters<typeof createOdooAdapter>[1]
    const assertOwned = vi.fn(async () => {}), onMutationPermit = vi.fn()
    const ended = createOdooAdapter({ ...client, connect: async () => client } as unknown as Pool, config, new AbortController().signal)
      .subscriptionRunner!({ job, action: 'reconfigure', attemptId: 'a', fence: 1, assertOwned, onMutationPermit }).catch((error: Error) => error.message)
    await vi.advanceTimersByTimeAsync(0)
    return { ended, assertOwned, onMutationPermit }
  }

  it('says that the tenant may write at each permit it grants, and not at a heartbeat', async () => {
    const { ended, assertOwned, onMutationPermit } = await delivering()
    await vi.advanceTimersByTimeAsync(15_000)
    expect(assertOwned).toHaveBeenCalledTimes(2)
    expect(onMutationPermit).not.toHaveBeenCalled()
    channel.onLine('{"permit":"apply"}')
    await vi.advanceTimersByTimeAsync(0)
    expect(onMutationPermit).toHaveBeenCalledTimes(1)
    assertOwned.mockRejectedValue(new Error('order_not_released'))
    await vi.advanceTimersByTimeAsync(15_000)
    expect(await ended).toBe('order_not_released')
  })

  it('says nothing of the kind when it refuses the permit', async () => {
    const { ended, assertOwned, onMutationPermit } = await delivering()
    assertOwned.mockRejectedValue(new Error('order_not_released'))
    channel.onLine('{"permit":"apply"}')
    expect(await ended).toBe('order_not_released')
    expect(onMutationPermit).not.toHaveBeenCalled()
  })
})

describe('a subscription observation', () => {
  it('refuses a permit, so an effect that would write is stopped without an answer', async () => {
    const binding = { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, host: 'a.local.test' }
    const send = vi.fn()
    vi.mocked(openEffectChannel).mockImplementation(input => { channel = input; return { send, stop: () => input.onClose(null) } })
    const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json') } as Parameters<typeof createOdooAdapter>[1]
    const ended = createOdooAdapter({ query: async () => ({ rowCount: 1, rows: [binding] }) } as unknown as Pool, config, new AbortController().signal)
      .observeSubscription!({ tenant_id: 'a', database: 'db_a', quiet: true }).catch((error: Error) => error.message)
    await vi.advanceTimersByTimeAsync(0)
    expect(channel.request).toMatchObject({ action: 'observe', quiet: true })
    channel.onLine('{"permit":"apply"}')
    expect(await ended).toBe('shared_protocol_invalid')
    expect(send).not.toHaveBeenCalled()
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
