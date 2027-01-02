import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Pool } from 'pg'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { openEffectChannel } from './effect-channel.js'
import type { ProvisionJob } from './job-worker.js'
import { createOdooAdapter } from './odoo-adapter.js'
import { bindJob, businessKey, payloadDigest } from './provisioning.js'

vi.mock('./effect-channel.js', async original => ({ ...await original<typeof import('./effect-channel.js')>(), openEffectChannel: vi.fn() }))

const repository = fileURLToPath(new URL('../../../..', import.meta.url))
const id = 'ad03d956-efef-4f80-baf3-9c23ea46e945', attemptId = randomUUID(), host = 'a.local.test'
let root: string, channel: Parameters<typeof openEffectChannel>[0]
const send = vi.fn()
beforeEach(() => {
  root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-provision-cleanup-')))
  for (const name of ['compose.yml', 'runtime.env']) writeFileSync(join(root, name), '')
  writeFileSync(join(root, 'config.json'), JSON.stringify({ schemaVersion: 1, projectName: 'liwan-saas-cleanup', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'local.test' }))
  send.mockReset()
  vi.mocked(openEffectChannel).mockReset().mockImplementation(input => { channel = input; return { send, stop: () => input.onClose(null) } })
})
afterEach(() => { rmSync(root, { recursive: true }) })

const jobOf = (foundingSha256?: string) => {
  const database = `liwan_scratch_${id.replaceAll('-', '')}`
  return bindJob({ schemaVersion: 1, requestId: id, binding: { tenantId: `t${id.replaceAll('-', '')}`, database, filestore: database, registryRevision: 1 }, operation: 'provision',
    catalog: { version: 'v1', tier: 'core', sourceSha256: 'a'.repeat(64) }, policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': 1, 'storage.limit_mb': 1 } },
    ...(foundingSha256 ? { foundingSha256 } : {}) }) as ProvisionJob
}
const DONE = { dryRun: false, database: { state: 'dropped', sessionsTerminated: 0 }, filestore: { state: 'removed', files: 3, directories: 1, bytes: 9, exportFiles: 0 }, credential: { state: 'removed' },
  classification: { state: 'removed' }, pending: { state: 'absent' }, reservation: { state: 'removed' }, gate: { state: 'released' } }

/** A clean-up whose effect is the mocked channel; `ended` is 'done' or the code it rejected with. */
function cleaning(input: { foundingSha256?: string; assertOwned?: () => Promise<void>; signal?: AbortSignal } = {}) {
  const job = jobOf(input.foundingSha256), fence = 2
  const foundingExecution = input.foundingSha256 ? { binding: { subscription_id: 41, source_revision: 3, job_id: randomUUID(), request_id: id, control_tenant_id: id, attempt_id: attemptId, fence,
    payload_digest: payloadDigest(job), founding_digest: input.foundingSha256, database: job.binding.database, filestore: job.binding.filestore, host },
  grant: { execution_id: randomUUID(), generation: 1, deadline_at: null } } : undefined
  const adapter = createOdooAdapter({} as Pool, { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json') } as Parameters<typeof createOdooAdapter>[1],
    input.signal ?? new AbortController().signal)
  const assertOwned = input.assertOwned ?? vi.fn(async () => {})
  const ended = adapter.cleanUpProvision!({ job, attemptId, fence, controlTenantId: id, host, ...(foundingExecution ? { foundingExecution } : {}), assertOwned })
    .then(() => 'done', (error: Error) => error.message)
  return { job, foundingExecution, assertOwned, ended }
}
const settle = () => new Promise(resolve => setImmediate(resolve))

it.each([undefined, 'b'.repeat(64)])('sends a request the gate\'s own schema accepts, and nothing beside the identity of the job (founding %s)', async foundingSha256 => {
  const { job, foundingExecution, ended } = cleaning({ foundingSha256 })
  expect(channel.effect).toBe('provision_cleanup_effect')
  expect(channel.scope).toBeUndefined()
  expect(channel.request).toEqual({ action: 'clean_up', job, businessKey: businessKey(job), payloadDigest: payloadDigest(job), attemptId, fence: 2, controlTenantId: id, host, ...(foundingExecution ? { foundingExecution } : {}) })
  execFileSync('python3', ['-B', '-c', 'import json, sys\nfrom tools.shared_saas_lifecycle.effect_schema import validate\nvalidate("provision_cleanup_effect", json.load(sys.stdin))'],
    { cwd: repository, input: JSON.stringify(channel.request) })
  channel.onLine(JSON.stringify({ result: DONE })); channel.onClose(0)
  expect(await ended).toBe('done')
})
it.each([undefined, 'b'.repeat(64)])('answers the one permit with a plain proceed, after the authority passed again (founding %s)', async foundingSha256 => {
  const { assertOwned, ended } = cleaning({ foundingSha256 })
  expect(assertOwned).not.toHaveBeenCalled()
  channel.onLine('{"permit":"clean-up"}')
  await settle()
  expect(assertOwned).toHaveBeenCalledTimes(1)
  expect(send.mock.calls).toEqual([[{ proceed: true }]])
  channel.onLine(JSON.stringify({ result: DONE })); channel.onClose(0)
  expect(await ended).toBe('done')
})
it('stops the effect without an answer when the authority refuses', async () => {
  const { ended } = cleaning({ assertOwned: async () => { throw new Error('cleanup_route_enabled') } })
  channel.onLine('{"permit":"clean-up"}')
  expect(await ended).toBe('cleanup_route_enabled')
  expect(send).not.toHaveBeenCalled()
})
it.each(['install', 'apply', 'release'])('never answers the permit %s of another effect', async stage => {
  const { ended } = cleaning()
  channel.onLine(JSON.stringify({ permit: stage }))
  expect(await ended).toBe('shared_protocol_invalid')
  expect(send).not.toHaveBeenCalled()
})
it('reports the refusal the effect names', async () => {
  const { ended } = cleaning()
  channel.onLine('{"error_code":"provision_completed"}'); channel.onClose(1)
  expect(await ended).toBe('provision_completed')
})
it.each([
  ['a dry run', { ...DONE, dryRun: true }], ['a step that was only planned', { ...DONE, database: { state: 'would_drop' } }], ['a missing step', { ...DONE, gate: undefined }], ['an unknown step', { ...DONE, other: { state: 'absent' } }],
])('does not take %s for a clean-up', async (_title, result) => {
  const { ended } = cleaning()
  channel.onLine(JSON.stringify({ result })); channel.onClose(0)
  expect(await ended).toBe('shared_protocol_invalid')
})
it('reports a stopping worker as such, before the effect, during it and while a permit is decided', async () => {
  const early = new AbortController(); early.abort()
  expect(await cleaning({ signal: early.signal }).ended).toBe('shared_worker_stopping')
  expect(openEffectChannel).not.toHaveBeenCalled()
  const during = new AbortController(), running = cleaning({ signal: during.signal })
  during.abort()
  expect(await running.ended).toBe('shared_worker_stopping')
  const asking = new AbortController(), permitted = cleaning({ signal: asking.signal, assertOwned: async () => { asking.abort() } })
  channel.onLine('{"permit":"clean-up"}')
  expect(await permitted.ended).toBe('shared_worker_stopping')
  expect(send).not.toHaveBeenCalled()
})
