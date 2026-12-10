import type { TelephonyAgent } from '@liwan/contracts'
import { describe, expect, it, vi } from 'vitest'
import { agentStatusOptions, agentStatusValue, agentStatusWrite, useAgentStatus } from '../../../composables/telephony/useAgentStatus'
import { ApiError } from '../../../composables/useApi'
import { canReachPath } from '../../../utils/accessPolicy'

const AGENT: TelephonyAgent = {
  extension: { id: 10, number: '1001', userName: 'أحمد' },
  user: { id: 7, name: 'أحمد' },
  status: 'available',
  breakReason: null,
  statusChangedAt: '2026-12-01T08:00:00Z',
  autoReason: null,
  deviceRegistered: true,
  queues: [],
}
const REASONS = { items: [{ id: 1, name: 'صلاة', active: true, sequence: 10 }, { id: 2, name: 'تدريب', active: false, sequence: 20 }], total: 2 }

function api(policy: 'agent' | 'supervisor' | 'both', put: () => unknown = () => ({ ...AGENT, status: 'break', breakReason: { id: 1, name: 'صلاة' } })) {
  return vi.fn(async (path: string, options?: { method?: string }) => {
    if (options?.method === 'PUT') return put()
    if (path.endsWith('/agent-status')) return AGENT
    if (path.endsWith('/break-reasons')) return REASONS
    return { agentStatusPolicy: policy }
  })
}
const own = ($api: ReturnType<typeof api>, enabled = true) => useAgentStatus({ $api: $api as never, t: key => key, enabled: () => enabled })

describe('the status select value', () => {
  it('carries the break reason, and writes a reason only with a break', () => {
    expect(agentStatusValue({ status: 'break', breakReason: { id: 3, name: 'غداء' } })).toBe('break:3')
    expect(agentStatusWrite('break:3')).toEqual({ status: 'break', breakReasonId: 3 })
    expect(agentStatusWrite('offline')).toEqual({ status: 'offline' })
    expect(agentStatusWrite('offline:3')).toBeNull()
  })

  it('offers the active reasons, and keeps an archived one the agent is on', () => {
    const values = (current?: TelephonyAgent['breakReason']) => agentStatusOptions(key => key, REASONS.items, current).map(item => item.value)
    expect(values()).toEqual(['available', 'break', 'break:1', 'offline'])
    expect(values({ id: 2, name: 'تدريب' })).toEqual(['available', 'break', 'break:1', 'break:2', 'offline'])
  })
})

describe('the agent\'s own status', () => {
  it('writes the chosen break reason', async () => {
    const $api = api('both')
    const status = own($api)
    await status.refresh()
    await status.set('break:1')
    expect($api).toHaveBeenCalledWith('/api/v1/telephony/agent-status', expect.objectContaining({ method: 'PUT', body: { status: 'break', breakReasonId: 1 } }))
    expect(status.control.value?.value).toBe('break:1')
  })

  it('is read-only when the supervisor sets it, and sends nothing', async () => {
    const $api = api('supervisor')
    const status = own($api)
    await status.refresh()
    await status.set('offline')
    expect(status.control.value).toMatchObject({ disabled: true, hint: 'telephony.agent.managedBySupervisor' })
    expect($api.mock.calls.some(([, options]) => options?.method === 'PUT')).toBe(false)
  })

  it('turns read-only when the server refuses the write with 403', async () => {
    const status = own(api('both', () => { throw new ApiError(403, 'forbidden', 'no') }))
    await status.refresh()
    await status.set('offline')
    expect(status.control.value).toMatchObject({ value: 'available', disabled: true })
  })

  it('shows no control without an extension or without the queues feature', async () => {
    const none = vi.fn(async () => null)
    const missing = useAgentStatus({ $api: none as never, t: key => key, enabled: () => true })
    await missing.refresh()
    expect(none).toHaveBeenCalledTimes(1)
    expect(missing.control.value).toBeNull()

    const $api = api('both')
    const off = own($api, false)
    await off.refresh()
    expect($api).not.toHaveBeenCalled()
    expect(off.control.value).toBeNull()
  })
})

describe('the agents page', () => {
  const identity = (capabilities: string[], features: string[]) => ({
    capabilities,
    platform: { readable_features: features, writable_features: features },
  })

  it('opens only to a supervisor of a tenant with queues', () => {
    const features = ['telephony.enabled', 'telephony.queues']
    expect(canReachPath(identity(['telephony.use', 'telephony.supervise'], features), '/calls/agents')).toBe(true)
    expect(canReachPath(identity(['telephony.use'], features), '/calls/agents')).toBe(false)
    expect(canReachPath(identity(['telephony.use', 'telephony.supervise'], ['telephony.enabled']), '/calls/agents')).toBe(false)
  })
})
