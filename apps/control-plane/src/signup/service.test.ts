import { describe, expect, it, vi } from 'vitest'
import { createHmac } from 'node:crypto'
import type { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { SIGNUP_HITS_MAX_ENTRIES, SignupService } from './service.js'
import { HANDOFF_HEADER, signupHttp } from './http.js'

const fakePool = {
  query: async () => ({ rowCount: 0, rows: [] }),
} as unknown as Pool

function makeService(options: { now: () => Date; maxHitEntries?: number; pool?: Pool }) {
  return new SignupService(options.pool ?? fakePool, {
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

describe('SignupService checkEmail and saveSetupDraft', () => {
  it('validates business emails without querying the database and rate limits by IP on its own family', async () => {
    const query = vi.fn(async () => ({ rowCount: 0, rows: [] }))
    const pool = { query } as unknown as Pool
    const clockMs = Date.parse('2026-12-09T00:00:00Z')
    const service = makeService({ now: () => new Date(clockMs), pool })

    expect(await service.checkEmail('Founder@Acme.sa', '198.51.100.1')).toBe('ok')
    expect(await service.checkEmail('user@gmail.com', '198.51.100.1')).toBe('business_email_required')
    expect(await service.checkEmail('user@github.io', '198.51.100.1')).toBe('business_email_required')
    expect(await service.checkEmail('user@com.sa', '198.51.100.1')).toBe('business_email_required')
    expect(await service.checkEmail('not-an-email', '198.51.100.1')).toBe('invalid')
    expect(await service.checkEmail(`${'a'.repeat(95)}@acme.sa`, '198.51.100.1')).toBe('invalid')
    expect(query).not.toHaveBeenCalled()

    // Exhaust the remaining 14/20 per-minute calls for this IP.
    for (let i = 0; i < 14; i++) {
      expect(await service.checkEmail(`u${i}@acme.sa`, '198.51.100.1')).toBe('ok')
    }
    await expect(service.checkEmail('over@acme.sa', '198.51.100.1')).rejects.toMatchObject({ code: 'rate_limited', status: 429 })
    // Isolated from slug checks on the same IP.
    expect(await service.checkSlug('acme-co', '198.51.100.1')).toBe('available')
    expect(service.hitEntryCountFor('email:0')).toBe(1)
    expect(service.hitEntryCountFor('email:1')).toBe(1)
  })

  it('authenticates saveSetupDraft with the handoff secret, enforces rate limits, and stores sanitized jsonb', async () => {
    const clockMs = Date.parse('2026-12-09T00:00:00Z')
    const secret = 'valid-handoff-secret'
    const digest = createHmac('sha256', 'a'.repeat(32)).update(JSON.stringify(['handoff', secret])).digest()
    const signupId = 'ba91699b-c25b-4a01-8c84-b2d39dc4b873'
    const updates: Array<{ sql: string; params: unknown[] }> = []
    let expiresAt = new Date(clockMs + 60_000)

    const pool = {
      query: vi.fn(async (sql: string, params: unknown[] = []) => {
        if (sql.startsWith('SELECT slug,handoff_digest,handoff_expires_at FROM public_signups')) {
          return params[0] === signupId
            ? { rowCount: 1, rows: [{ slug: 'acme-co', handoff_digest: digest, handoff_expires_at: expiresAt }] }
            : { rowCount: 0, rows: [] }
        }
        if (sql.startsWith('UPDATE public_signups SET setup_draft')) {
          updates.push({ sql, params })
          return { rowCount: 1, rows: [] }
        }
        return { rowCount: 0, rows: [] }
      }),
    } as unknown as Pool

    const service = makeService({ now: () => new Date(clockMs), pool })

    // Missing, wrong, unknown signup, or expired secret all refuse 404.
    await expect(service.saveSetupDraft(signupId, undefined, {})).rejects.toMatchObject({ code: 'not_found', status: 404 })
    await expect(service.saveSetupDraft(signupId, 'wrong-secret', {})).rejects.toMatchObject({ code: 'not_found', status: 404 })
    await expect(service.saveSetupDraft('00000000-0000-4000-8000-000000000099', secret, {})).rejects.toMatchObject({ code: 'not_found', status: 404 })
    expiresAt = new Date(clockMs - 1000)
    await expect(service.saveSetupDraft(signupId, secret, {})).rejects.toMatchObject({ code: 'not_found', status: 404 })

    // Valid secret stores sanitized draft.
    expiresAt = new Date(clockMs + 60_000)
    await expect(service.saveSetupDraft(signupId, secret, {
      company_registry: ' 1010123456 ',
      vat: ' 300000000000003 ',
      city: ' Riyadh ',
      website: ' https://acme.sa ',
      team_emails: [' Alice@Acme.sa '],
    })).resolves.toEqual({ ok: true })
    expect(updates).toHaveLength(1)
    expect(updates[0]?.params[0]).toBe(signupId)
    expect(JSON.parse(updates[0]?.params[1] as string)).toEqual({
      company_registry: '1010123456',
      vat: '300000000000003',
      city: 'Riyadh',
      website: 'https://acme.sa',
      team_emails: ['alice@acme.sa'],
    })

    // Clearing all fields (empty object or blank strings / empty array) writes SQL NULL instead of '{}'.
    await expect(service.saveSetupDraft(signupId, secret, {})).resolves.toEqual({ ok: true })
    expect(updates[1]?.params).toEqual([signupId, null])
    await expect(service.saveSetupDraft(signupId, secret, { city: '   ', vat: '', team_emails: [] })).resolves.toEqual({ ok: true })
    expect(updates[2]?.params).toEqual([signupId, null])

    // Rate limit enforces 30/min on the draft family (we used 6 calls on signupId above).
    for (let i = 0; i < 24; i++) {
      await expect(service.saveSetupDraft(signupId, secret, { city: 'Jeddah' })).resolves.toEqual({ ok: true })
    }
    await expect(service.saveSetupDraft(signupId, secret, { city: 'Dammam' })).rejects.toMatchObject({ code: 'rate_limited', status: 429 })
  })

  it('routes check-email and setup-draft through signed signupHttp', async () => {
    const client = {
      query: vi.fn(async (sql: string) => {
        if (sql.includes('INSERT INTO service_nonces')) return { rowCount: 1, rows: [{}] }
        return { rowCount: 0, rows: [] }
      }),
      release: vi.fn(),
    }
    const pool = { connect: vi.fn(async () => client) } as unknown as Pool
    const config = { issuer: 'signup-test', key: 'scratch-key'.repeat(5) }
    const ip = '192.0.2.4'
    const checkEmail = vi.fn(async () => 'business_email_required' as const)
    const saveSetupDraft = vi.fn(async () => ({ ok: true as const }))
    const service = { checkEmail, saveSetupDraft } as unknown as SignupService

    const sign = (path: string, raw: string, extraHeaders: Record<string, string> = {}) => ({
      method: 'POST',
      path,
      raw,
      headers: {
        ...signServiceRequest({ method: 'POST', path, body: `liwan-signup:${ip}\n${raw}`, actor: 'anonymous', anonymous: true, ...config }),
        'x-liwan-signup-client': ip,
        ...extraHeaders,
      },
    })

    const emailRes = await signupHttp(pool, config, sign('/v1/customer/signup/check-email', JSON.stringify({ email: 'a@gmail.com' })), service)
    expect(emailRes).toEqual({ status: 200, data: { result: 'business_email_required' } })
    expect(checkEmail).toHaveBeenCalledWith('a@gmail.com', ip)

    const signupId = 'ba91699b-c25b-4a01-8c84-b2d39dc4b873'
    const draftRes = await signupHttp(
      pool,
      config,
      sign('/v1/customer/signup/setup-draft', JSON.stringify({ signup_id: signupId, draft: { city: ' Riyadh ' } }), { [HANDOFF_HEADER]: 'sec-1' }),
      service,
    )
    expect(draftRes).toEqual({ status: 200, data: { ok: true } })
    expect(saveSetupDraft).toHaveBeenCalledWith(signupId, 'sec-1', { city: 'Riyadh' })
  })
})
