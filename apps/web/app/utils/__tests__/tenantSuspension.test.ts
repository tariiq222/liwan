import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'

async function load() {
  vi.resetModules()
  return await import('../tenantSuspension')
}

describe('tenantSuspension', () => {
  afterEach(() => vi.unstubAllGlobals())

  it.each(['tenant_suspended', 'demo_expired'] as const)('notifies the listener of %s once per tab and stays latched until a new session clears it', async reason => {
    vi.stubGlobal('window', {})
    const latch = await load()
    const listener = vi.fn()
    latch.onSessionEnd(listener)
    latch.reportSessionEnd(reason)
    latch.reportSessionEnd('tenant_suspended')
    expect(listener).toHaveBeenCalledTimes(1)
    expect(listener).toHaveBeenCalledWith(reason)
    expect(latch.endedSessionReason()).toBe(reason)
    latch.clearSessionEnd()
    expect(latch.endedSessionReason()).toBeNull()
  })

  it('never latches on the server, where requests of different users share the module', async () => {
    const latch = await load()
    const listener = vi.fn()
    latch.onSessionEnd(listener)
    latch.reportSessionEnd('demo_expired')
    expect(listener).not.toHaveBeenCalled()
    expect(latch.endedSessionReason()).toBeNull()
  })

  it('drops toasts raised after the session ended, such as a late mutation refusal, and keeps them before it', async () => {
    vi.stubGlobal('window', {})
    const latch = await load()
    const toasts = ref<unknown[]>([])
    latch.dropToastsAfterSessionEnd(toasts)
    toasts.value = [{ id: 'before' }]
    await nextTick()
    expect(toasts.value).toHaveLength(1)
    latch.reportSessionEnd('tenant_suspended')
    toasts.value = [...toasts.value, { id: 'late-mutation' }]
    await nextTick()
    expect(toasts.value).toEqual([])
  })

  it('names a reason only for the two codes that end a session', async () => {
    const latch = await load()
    expect(latch.sessionEndReason('tenant_suspended')).toBe('tenant_suspended')
    expect(latch.sessionEndReason('demo_expired')).toBe('demo_expired')
    for (const other of ['forbidden', 'session_required', undefined, null]) expect(latch.sessionEndReason(other)).toBeNull()
  })

  it('leaves for the configured page only when a demo expired, else for the login page that explains why', async () => {
    const latch = await load()
    const site = 'https://site.example/demo-expired'
    expect(latch.sessionEndLocation('demo_expired', site)).toBe(site)
    expect(latch.sessionEndLocation('demo_expired', null)).toEqual({ path: '/login', query: { reason: 'demo_expired' } })
    expect(latch.sessionEndLocation('tenant_suspended', site)).toEqual({ path: '/login', query: { reason: 'tenant_suspended' } })
  })
})
