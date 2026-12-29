import { describe, expect, it, vi } from 'vitest'
import { createSourceClient } from '../client.js'

const executionBinding = {
  subscription_id: 41, source_revision: 3, job_id: '11111111-1111-4111-8111-111111111111',
  request_id: '22222222-2222-4222-8222-222222222222', control_tenant_id: '22222222-2222-4222-8222-222222222222',
  attempt_id: '33333333-3333-4333-8333-333333333333', fence: 2, payload_digest: 'a'.repeat(64), founding_digest: 'b'.repeat(64),
  database: 'tenant_a', filestore: 'tenant_a', host: 'a.example.test',
}
const grant = { execution_id: '44444444-4444-4444-8444-444444444444', generation: 1, deadline_at: '2099-01-01T00:00:00Z' }
const success = (state: string) => ({ ok: true, binding: executionBinding, grant, state })
const client = (reply: unknown) => {
  const send = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(reply), { headers: { 'content-type': 'application/json' } }))
  return { source: createSourceClient({ sourceUrl: 'https://source.example.test', key: 'synthetic', fetch: send as typeof fetch }), send }
}

describe('founding execution wire', () => {
  it('posts a strict snake-case request bound to the subscription', async () => {
    const { source, send } = client(success('issued'))
    expect(typeof source.foundingExecution).toBe('function')
    expect(await source.foundingExecution({ action: 'issue', binding: executionBinding })).toEqual(success('issued'))
    expect(send.mock.calls[0]?.[0]).toBe('https://source.example.test/api/v1/integration/subscriptions/41/founding-execution')
    expect(send.mock.calls[0]?.[1]).toMatchObject({ method: 'POST', body: JSON.stringify({ action: 'issue', binding: executionBinding }) })
  })

  it('accepts operation-specific states and masked refusals only', async () => {
    for (const [action, state] of [['consume','consumed'], ['confirm','confirmed'], ['publish','publishing'], ['deliver','delivered'], ['abort','closing'], ['close','closed'], ['status','closed']] as const) {
      const { source } = client(success(state))
      expect(typeof source.foundingExecution).toBe('function')
      const request = { action, binding: executionBinding, grant, ...(action === 'deliver' ? { workspace_url: 'https://a.example.test' } : {}),
        ...(action === 'close' ? { closure: { host_closed: true, route_disabled: true, receipt_id: grant.execution_id } } : {}) }
      expect(await source.foundingExecution(request as Parameters<typeof source.foundingExecution>[0])).toEqual(success(state))
    }
    const { source } = client({ ok: false, reason: 'expired' })
    expect(await source.foundingExecution({ action: 'consume', binding: executionBinding, grant })).toEqual({ ok: false, reason: 'expired' })
  })

  it('refuses foreign binding, generation, deadline, unknown state, extras and incorrect transition replies', async () => {
    for (const reply of [
      success('issued'), success('delivered'), { ...success('consumed'), state: 'active' }, { ...success('consumed'), extra: 1 },
      { ...success('consumed'), binding: { ...executionBinding, fence: 3 } },
      { ...success('consumed'), grant: { ...grant, generation: 2 } },
      { ...success('consumed'), grant: { ...grant, deadline_at: '2099-01-01T00:00:00.000Z' } },
      { ...success('consumed'), grant: { ...grant, execution_id: grant.execution_id.toUpperCase().replace('4444', 'ABCD') } },
      { ok: false, reason: 'unknown' },
    ]) {
      const { source } = client(reply)
      expect(typeof source.foundingExecution).toBe('function')
      await expect(source.foundingExecution({ action: 'consume', binding: executionBinding, grant })).rejects.toThrow('invalid_body')
    }
  })

  it('refuses malformed requests and host URL mismatches before sending', async () => {
    const { source, send } = client(success('issued'))
    expect(typeof source.foundingExecution).toBe('function')
    for (const binding of [{ ...executionBinding, subscription_id: Number.MAX_SAFE_INTEGER + 1 }, { ...executionBinding, job_id: 'ABCDEFAB-1111-4111-8111-111111111111' }, { ...executionBinding, host: 'A.example.test' }, { ...executionBinding, extra: 1 }]) {
      await expect(source.foundingExecution({ action: 'issue', binding } as Parameters<typeof source.foundingExecution>[0])).rejects.toThrow('invalid_body')
    }
    await expect(source.foundingExecution({ action: 'deliver', binding: executionBinding, grant, workspace_url: 'https://a.example.test/' })).rejects.toThrow('invalid_body')
    expect(send).not.toHaveBeenCalled()
  })
})
