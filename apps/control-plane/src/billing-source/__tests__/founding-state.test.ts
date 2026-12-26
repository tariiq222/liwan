import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { subscriptionSnapshotSchema } from '../../events/catalogue.js'
import { fixture } from '../../events/__tests__/fixtures.js'
import { maskSnapshot, mayBeFounded, mayBeReserved, type FoundingMode } from '../founding-state.js'
import { snapshotOf } from './support.js'

const redacted = (type: string) => JSON.parse(readFileSync(new URL(`../../../../../packages/contracts/fixtures/events/redacted/${type}.json`, import.meta.url), 'utf8'))

describe('the erased snapshot', () => {
  it.each(['subscription.created', 'subscription.updated', 'subscription.ended'])('of %s equals what Liwan makes of it', type => {
    const { data } = redacted(type).event ?? redacted(type)
    expect(maskSnapshot(subscriptionSnapshotSchema.parse(fixture(type).event.data))).toEqual(data)
  })
  it('loses the chosen address, gains no key and is still a snapshot; a second mask changes nothing', () => {
    const erased = maskSnapshot(snapshotOf({ workspace_slug: 'rowad' }))
    expect(erased.workspace_slug).toBeNull()
    expect(maskSnapshot(snapshotOf({}))).not.toHaveProperty('workspace_slug')
    expect(subscriptionSnapshotSchema.parse(erased)).toEqual(erased)
    expect(maskSnapshot(erased)).toEqual(erased)
  })
})

describe('which rows may be founded', () => {
  const row = (founding_mode: FoundingMode, status: 'founding' | 'active' | 'suspended' | 'ended', seen: number | null = 2) => ({ founding_mode, revision: 2, pull_seen_revision: seen, snapshot: snapshotOf({ status }) })
  it.each<[FoundingMode, 'founding' | 'active' | 'suspended' | 'ended', boolean]>([
    ['auto', 'founding', true], ['auto', 'active', true], ['confirmed', 'active', true], ['auto', 'suspended', false], ['auto', 'ended', false],
    ['confirmed', 'suspended', false], ['confirmed', 'ended', false], ['by_hand', 'founding', false], ['by_hand', 'active', false],
  ])('mode %s with status %s: %s', (mode, status, expected) => {
    expect(mayBeFounded(row(mode, status))).toBe(expected)
    expect(mayBeReserved(row(mode, status))).toBe(expected)
  })
  it('reserves only what a pull saw at its revision', () => {
    expect([null, 1, 2, 3].map(seen => mayBeReserved(row('auto', 'active', seen)))).toEqual([false, false, true, true])
  })
})
