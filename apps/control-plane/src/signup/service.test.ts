import { describe, expect, it } from 'vitest'
import type { Pool } from 'pg'
import { SIGNUP_HITS_MAX_ENTRIES, SignupService } from './service.js'

const fakePool = {
  query: async () => ({ rowCount: 0, rows: [] }),
} as unknown as Pool

function makeService(options: { now: () => Date; maxHitEntries?: number }) {
  return new SignupService(fakePool, {
    secret: 'a'.repeat(32),
    planId: '00000000-0000-4000-8000-000000000001',
    dailyLimit: 100,
    legal: { baseUrl: 'https://liwanos.com', termsVersion: '2026-11-01' },
    humanCheck: { siteKey: 'site-key', scriptUrl: 'https://widget.example.test/api.js', verify: async () => true },
    sms: async () => {},
    email: async () => {},
    now: options.now,
    maxHitEntries: options.maxHitEntries,
  })
}

describe('SignupService bounded in-memory rate-limit hits map', () => {
  it('sweeps expired keys after their sliding windows elapse so idle IPs and signup IDs do not accumulate', async () => {
    let clockMs = Date.parse('2026-12-09T00:00:00Z')
    const service = makeService({ now: () => new Date(clockMs) })

    // 50 distinct IPs check slugs -> 100 keys (slug:0:* 1m window + slug:1:* 24h window).
    for (let i = 0; i < 50; i++) {
      await expect(service.checkSlug(`slug${i}x`, `198.51.100.${i}`)).resolves.toBe('available')
    }
    // 25 distinct signup IDs hit status -> 25 keys (status:* 1m window).
    for (let i = 0; i < 25; i++) {
      await expect(service.status(`signup-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
    }
    expect(service.hitEntryCount).toBe(125)

    // Advance 61 seconds: all 50 1-minute slug keys and all 25 1-minute status keys expire on the next call.
    clockMs += 61_000
    await expect(service.status('fresh-signup', undefined)).rejects.toMatchObject({ status: 404 })
    // Remaining: 50 24-hour slug keys + 1 fresh status key.
    expect(service.hitEntryCount).toBe(51)

    // Advance 24 hours + 1 second: all 24-hour slug keys and the previous status key expire on the next call.
    clockMs += 86_401_000
    await expect(service.status('newest-signup', undefined)).rejects.toMatchObject({ status: 404 })
    expect(service.hitEntryCount).toBe(1)
  })

  it('bounds map size under heavy distinct-key flood by evicting the oldest entries while enforcing active limits', async () => {
    let clockMs = Date.parse('2026-12-09T00:00:00Z')
    const cap = 100
    const service = makeService({ now: () => new Date(clockMs), maxHitEntries: cap })

    // Flood 500 distinct signup IDs within the same second (well above cap).
    for (let i = 0; i < 500; i++) {
      await expect(service.status(`flood-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
      expect(service.hitEntryCount).toBeLessThanOrEqual(cap)
    }
    expect(service.hitEntryCount).toBe(cap)

    // An actively rate-limited key still hits 429 and refreshes its recency while other traffic flows.
    for (let i = 0; i < 30; i++) {
      await expect(service.status('abuser-id', undefined)).rejects.toMatchObject({ status: 404 })
    }
    await expect(service.status('abuser-id', undefined)).rejects.toMatchObject({ code: 'rate_limited', status: 429 })
    expect(service.hitEntryCount).toBeLessThanOrEqual(cap)

    // Default ceiling holds under large distinct-key scanning load (> SIGNUP_HITS_MAX_ENTRIES).
    const defaultService = makeService({ now: () => new Date(clockMs) })
    const totalKeys = SIGNUP_HITS_MAX_ENTRIES + 500
    for (let i = 0; i < totalKeys; i++) {
      await expect(defaultService.status(`scan-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
    }
    expect(defaultService.hitEntryCountFor('status')).toBe(SIGNUP_HITS_MAX_ENTRIES)
  })

  it('isolates limiter families so flooding status with distinct UUIDs never evicts IP-based slug limits', async () => {
    const clockMs = Date.parse('2026-12-09T00:00:00Z')
    const cap = 50
    const service = makeService({ now: () => new Date(clockMs), maxHitEntries: cap })

    // Exhaust the 20/min slug limit for an IP.
    for (let i = 0; i < 20; i++) {
      await expect(service.checkSlug(`check${i}x`, '203.0.113.42')).resolves.toBe('available')
    }
    await expect(service.checkSlug('blocked-now', '203.0.113.42')).rejects.toMatchObject({ code: 'rate_limited', status: 429 })

    // Flood `status` with 5x the per-family cap of distinct UUIDs.
    for (let i = 0; i < cap * 5; i++) {
      await expect(service.status(`uuid-flood-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
    }
    expect(service.hitEntryCountFor('status')).toBe(cap)
    expect(service.hitEntryCountFor('slug:0')).toBe(1)
    expect(service.hitEntryCountFor('slug:1')).toBe(1)

    // The IP's slug limit MUST remain enforced despite the status flood.
    await expect(service.checkSlug('still-blocked', '203.0.113.42')).rejects.toMatchObject({ code: 'rate_limited', status: 429 })
  })

  it('sweeps expired entries in a bucket before evicting live entries when hitting the cap', async () => {
    let clockMs = Date.parse('2026-12-09T00:00:00Z')
    const cap = 10
    const service = makeService({ now: () => new Date(clockMs), maxHitEntries: cap })

    // At t = 0s: fill 9 slots with short-lived status keys (expire at t = 60s).
    for (let i = 0; i < 9; i++) {
      await expect(service.status(`old-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
    }
    // At t = 40s: one active key hits its 30/min limit (expires at t = 100s), filling the 10th slot.
    clockMs += 40_000
    for (let i = 0; i < 30; i++) {
      await expect(service.status('live-throttled', undefined)).rejects.toMatchObject({ status: 404 })
    }
    await expect(service.status('live-throttled', undefined)).rejects.toMatchObject({ code: 'rate_limited', status: 429 })
    expect(service.hitEntryCountFor('status')).toBe(10)

    // At t = 65s: nextSweepAt is still t = 60s (or even if swept at t = 40s? Wait: first call was at t = 0s -> nextSweepAt = 60s).
    // Advance to t = 55s -> trigger nothing; instead reset scenario where sweep happened at t = 50s (nextSweepAt = 110s)!
    let clock2 = Date.parse('2026-12-09T01:00:00Z')
    const svc2 = makeService({ now: () => new Date(clock2), maxHitEntries: cap })
    // t = 0s: 1 key triggers initial sweep (nextSweepAt = 60s), plus 8 more keys expiring at t = 60s.
    for (let i = 0; i < 9; i++) {
      await expect(svc2.status(`batch1-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
    }
    // t = 30s: live-key hits 30/min (expires at t = 90s), filling slot 10.
    clock2 += 30_000
    for (let i = 0; i < 30; i++) {
      await expect(svc2.status('live-key', undefined)).rejects.toMatchObject({ status: 404 })
    }
    // t = 61s: one call triggers periodic sweep (nextSweepAt = 121s), removing batch1-* (9 keys) and keeping live-key.
    clock2 += 31_000
    await expect(svc2.status('trigger-sweep', undefined)).rejects.toMatchObject({ status: 404 })
    expect(svc2.hitEntryCountFor('status')).toBe(2)

    // Now fill the remaining 8 slots at t = 61s (expiring at t = 121s), while live-key expires at t = 90s:
    // Instead, put 8 keys at t = 61s (expire at t = 121s), then advance to t = 95s (BEFORE nextSweepAt = 121s!)
    // so live-key (expired at t = 90s) is expired while nextSweepAt is still in the future, and insert a new key at cap!
    for (let i = 0; i < 8; i++) {
      await expect(svc2.status(`keep-${i}`, undefined)).rejects.toMatchObject({ status: 404 })
    }
    expect(svc2.hitEntryCountFor('status')).toBe(10)
    // t = 95s (< nextSweepAt 121s): live-key expired at 90s, trigger-sweep & keep-0..7 are still live (expire at 121s).
    clock2 += 34_000
    await expect(svc2.status('new-at-cap', undefined)).rejects.toMatchObject({ status: 404 })
    // Expired `live-key` was swept BEFORE evicting any live key; all 9 live keys + new-at-cap = 10 entries!
    expect(svc2.hitEntryCountFor('status')).toBe(10)
    // Confirm `trigger-sweep` (the oldest LIVE key) was NOT evicted!
    for (let i = 0; i < 29; i++) {
      await expect(svc2.status('trigger-sweep', undefined)).rejects.toMatchObject({ status: 404 })
    }
    await expect(svc2.status('trigger-sweep', undefined)).rejects.toMatchObject({ code: 'rate_limited', status: 429 })
  })
})
