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
    expect(defaultService.hitEntryCount).toBe(SIGNUP_HITS_MAX_ENTRIES)
  })
})
