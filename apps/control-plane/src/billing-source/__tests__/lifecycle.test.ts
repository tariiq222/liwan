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
  it('needs a pull that returned the row at its stored revision or a later one', () => {
    expect(restrictiveConfirmed({ revision: 3, pull_seen_revision: null })).toBe(false)
    expect(restrictiveConfirmed({ revision: 3, pull_seen_revision: 2 })).toBe(false)
    expect(restrictiveConfirmed({ revision: 3, pull_seen_revision: 3 })).toBe(true)
    expect(restrictiveConfirmed({ revision: 3, pull_seen_revision: 4 })).toBe(true)
  })
})

describe('activationLapsed', () => {
  const row = { stored_at: at('2026-12-10T12:00:00Z'), revision: 3, pull_seen_revision: 3 }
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
    const late = { ...row, stored_at: at('2026-12-21T05:30:00Z') }
    expect(activationLapsed('2026-12-20', late, at('2026-12-21T05:00:00Z'), at('2026-12-21T06:00:00Z'))).toBe(false)
    expect(activationLapsed('2026-12-20', late, at('2026-12-21T05:45:00Z'), at('2026-12-21T06:00:00Z'))).toBe(true)
  })
  it('needs the row itself confirmed by a pull', () => {
    expect(activationLapsed('2026-12-20', { ...row, pull_seen_revision: 2 }, at('2026-12-21T05:00:00Z'), at('2026-12-21T06:00:00Z'))).toBe(false)
  })
})
