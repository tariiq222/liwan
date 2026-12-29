import { beforeEach, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import type { Config } from '../../config.js'
import type { SharedFencedAdapter } from '../../shared/job-worker.js'
import { processFoundingClosures } from '../founding-closure.js'
const binding = { subscription_id: 41, source_revision: 3, job_id: '11111111-1111-4111-8111-111111111111', request_id: '22222222-2222-4222-8222-222222222222',
  control_tenant_id: '22222222-2222-4222-8222-222222222222', attempt_id: '33333333-3333-4333-8333-333333333333', fence: 2,
  payload_digest: 'a'.repeat(64), founding_digest: 'b'.repeat(64), database: 'tenant_a', filestore: 'tenant_a', host: 'a.example.test' }
const grant = { execution_id: '44444444-4444-4444-8444-444444444444', generation: 1, deadline_at: '2099-01-01T00:00:00Z' }

const state = vi.hoisted(() => ({ trace: [] as string[], badReceipt: false, failDisable: false, claim: true, failIntent: false, confirmed: false }))
vi.mock('../founding-execution.js', async original => ({
  ...await original<typeof import('../founding-execution.js')>(),
  pendingFoundingExecutionClosures: async () => [{ binding, grant, state: 'closing' }],
  claimFoundingExecutionClosure: async () => { state.trace.push('claim'); return state.claim },
  markFoundingExecutionClosing: async () => { state.trace.push('intent'); if (state.failIntent) throw Error('intent_failed') },
  reconcileFoundingConfirmationHeld: async () => { state.trace.push('source-status'); return state.confirmed },
  recoverFoundingExecutionForClosure: async () => { state.trace.push('recover'); return { binding, grant } },
  closeFoundingExecution: async () => { state.trace.push('source-close') },
}))
vi.mock('../../shared/registry-store.js', () => ({
  withFoundingExecutionDisabledRoute: async (_pool: unknown, _path: unknown, _proof: unknown, action: () => Promise<void>) => {
    state.trace.push('route-disabled-readback')
    if (state.failDisable) throw Error('registry_file_unreadable')
    return action()
  },
}))
beforeEach(() => { state.trace = []; state.badReceipt = false; state.failDisable = false; state.claim = true; state.failIntent = false; state.confirmed = false })
const adapter = { foundingExecution: async () => { throw Error('unused') }, closeFounding: async () => {
  state.trace.push('host-close')
  return { closed: true, receipt_id: '50000000-0000-4000-8000-000000000005', foundingExecution: { binding: state.badReceipt ? { ...binding, host: 'other.invalid' } : binding, grant } }
} } as unknown as SharedFencedAdapter
const config = { tenantRegistryPath: '/unused/registry.json' } as Config
it('releases source closure only after durable intent, disabled file and exact host receipt', async () => {
  await processFoundingClosures({} as Pool, config, adapter)
  expect(state.trace).toEqual(['claim', 'intent', 'route-disabled-readback', 'source-status', 'recover', 'host-close', 'route-disabled-readback', 'source-close'])
})
it('keeps source held when the host receipt names another execution', async () => {
  state.badReceipt = true
  await processFoundingClosures({} as Pool, config, adapter)
  expect(state.trace).toEqual(['claim', 'intent', 'route-disabled-readback', 'source-status', 'recover', 'host-close'])
})
it('does not ask the host or source to close while route denial is unproven', async () => {
  state.failDisable = true
  await processFoundingClosures({} as Pool, config, adapter)
  expect(state.trace).toEqual(['claim', 'intent', 'route-disabled-readback'])
})
it('skips a candidate whose renewed lease or concurrent confirmation prevents the closure claim', async () => {
  state.claim = false
  await processFoundingClosures({} as Pool, config, adapter)
  expect(state.trace).toEqual(['claim'])
})
it('claims its persisted queue turn before a local intent failure', async () => {
  state.failIntent = true
  await processFoundingClosures({} as Pool, config, adapter)
  expect(state.trace).toEqual(['claim', 'intent'])
})

it('ends a positively source-confirmed fenced attempt without aborting or closing the successful host', async () => {
  state.confirmed = true
  await processFoundingClosures({} as Pool, config, adapter)
  expect(state.trace).toEqual(['claim', 'intent', 'route-disabled-readback', 'source-status'])
})
