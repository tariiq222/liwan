import { describe, expect, it } from 'vitest'
import { platformHealthDetailSchema, platformHealthInputSchema, platformHealthSchema } from '../platform/read/health.js'

const at = '2026-12-22T10:00:00Z'
const component = { component: 'commercial_scheduler', state: 'ok', since: at, last_beat_at: at, detail: { ticks: 4, last_billing_at: null, failed_jobs: ['billing'] } }
const health = { components: [component], counters: { workspaces: 3, active_workspaces: 2, pending_operations: 1, failed_operations: 0, last_health_at: null } }

describe('platform read contracts: health', () => {
  it('accepts the answer and refuses an extra key at every level', () => {
    expect(platformHealthSchema.safeParse(health).success).toBe(true)
    expect(platformHealthSchema.safeParse({ ...health, extra: 1 }).success).toBe(false)
    expect(platformHealthSchema.safeParse({ ...health, counters: { ...health.counters, extra: 1 } }).success).toBe(false)
    expect(platformHealthSchema.safeParse({ ...health, components: [{ ...component, down: true }] }).success).toBe(false)
  })
  it('accepts a component without detail and refuses an unknown component or state', () => {
    expect(platformHealthSchema.safeParse({ ...health, components: [{ ...component, detail: null }] }).success).toBe(true)
    expect(platformHealthSchema.safeParse({ ...health, components: [{ ...component, component: 'database' }] }).success).toBe(false)
    expect(platformHealthSchema.safeParse({ ...health, components: [{ ...component, state: 'broken' }] }).success).toBe(false)
  })
  it('keeps the detail to its fixed keys', () => {
    expect(platformHealthDetailSchema.safeParse({ available: false, code: 'ECONNREFUSED' }).success).toBe(true)
    expect(platformHealthDetailSchema.safeParse({ available: true, secret: 'x' }).success).toBe(false)
    expect(platformHealthDetailSchema.safeParse({ ticks: -1 }).success).toBe(false)
    expect(platformHealthDetailSchema.safeParse({ code: 'x'.repeat(41) }).success).toBe(false)
  })
  it('takes no input', () => {
    expect(platformHealthInputSchema.safeParse({}).success).toBe(true)
    expect(platformHealthInputSchema.safeParse({ extra: 1 }).success).toBe(false)
  })
})
