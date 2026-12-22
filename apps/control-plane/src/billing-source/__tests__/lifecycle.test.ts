import { describe, expect, it } from 'vitest'
import { activationLapsed, restrictiveConfirmed, wantedLifecycle } from '../lifecycle.js'

const at = (iso: string) => new Date(iso)

describe('wantedLifecycle', () => {
  it.each([
    ['founding', false, 'active'], ['active', false, 'active'], ['active', true, 'active'],
    ['suspended', false, 'suspended'], ['suspended', true, 'active'],
    ['ended', false, 'ended'], ['ended', true, 'ended'],
  ] as const)('status %s with a live manual activation %s wants %s', (status, manual, wanted) => {
    expect(wantedLifecycle({ status }, manual)).toBe(wanted)
  })
})

describe('restrictiveConfirmed', () => {
  const row = { stored_at: at('2026-12-10T12:00:00Z') }
  it('needs a successful pull that started after the snapshot was stored', () => {
    expect(restrictiveConfirmed(row, null)).toBe(false)
    expect(restrictiveConfirmed(row, at('2026-12-10T11:59:59Z'))).toBe(false)
    expect(restrictiveConfirmed(row, at('2026-12-10T12:00:00Z'))).toBe(false)
    expect(restrictiveConfirmed(row, at('2026-12-10T12:00:01Z'))).toBe(true)
  })
})

describe('activationLapsed', () => {
  const row = { stored_at: at('2026-12-10T12:00:00Z') }
  it('does not lapse during its last day', () => {
    expect(activationLapsed('2026-12-20', row, at('2026-12-21T05:00:00Z'), at('2026-12-20T23:59:59Z'))).toBe(false)
  })
  it('lapses only when a pull that started after its last day succeeded', () => {
    const now = at('2026-12-21T06:00:00Z')
    expect(activationLapsed('2026-12-20', row, null, now)).toBe(false)
    expect(activationLapsed('2026-12-20', row, at('2026-12-20T23:00:00Z'), now)).toBe(false)
    expect(activationLapsed('2026-12-20', row, at('2026-12-21T05:00:00Z'), now)).toBe(true)
  })
  it('also needs the pull to start after the snapshot was stored, when that is later', () => {
    const late = { stored_at: at('2026-12-21T05:30:00Z') }
    expect(activationLapsed('2026-12-20', late, at('2026-12-21T05:00:00Z'), at('2026-12-21T06:00:00Z'))).toBe(false)
    expect(activationLapsed('2026-12-20', late, at('2026-12-21T05:45:00Z'), at('2026-12-21T06:00:00Z'))).toBe(true)
  })
})
