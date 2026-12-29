import { describe, expect, it } from 'vitest'
import type { ErrorEvent } from '@sentry/browser'
import { scrubEvent, scrubReportText } from '../errorReportScrub'

const CITIZEN_ID = '1000000008'
const context = { runtime: 'web-server', release: 'rel-1', environment: 'staging', tenant: 'acme' } as const

function eventWith(extra: Record<string, unknown>): ErrorEvent {
  return { type: undefined, event_id: 'a'.repeat(32), level: 'error', ...extra } as ErrorEvent
}

describe('error report scrub', () => {
  it('withholds identity numbers, IBANs, phones and emails from messages, exceptions and breadcrumbs', () => {
    const text = `هوية ${CITIZEN_ID} جوال 0551234567 بريد a.b@example.com آيبان SA0380000000608010167519`
    const scrubbed = scrubEvent(eventWith({
      message: text,
      exception: { values: [{ type: 'Error', value: text }] },
      breadcrumbs: [{ category: 'ui', message: text, data: { url: '/pay?access_token=secret' } }],
    }), context)
    const withheld = 'هوية [national_id withheld] جوال [phone withheld] بريد [email withheld] آيبان [iban withheld]'
    expect(scrubbed.message).toBe(withheld)
    expect(scrubbed.exception?.values?.[0]?.value).toBe(withheld)
    expect(scrubbed.breadcrumbs).toEqual([{ category: 'ui', message: withheld }])
  })

  it('withholds values only: a sentence with a sensitive term stays in the report', () => {
    const text = `الموظف مريض وهويته ${CITIZEN_ID}. the patient record failed to load`
    const kept = 'الموظف مريض وهويته [national_id withheld]. the patient record failed to load'
    const scrubbed = scrubEvent(eventWith({
      message: text,
      exception: { values: [{ type: 'Error', value: text }] },
      breadcrumbs: [{ category: 'ui', message: text }],
    }), context)
    expect(scrubReportText(text)).toBe(kept)
    expect([scrubbed.message, scrubbed.exception?.values?.[0]?.value, scrubbed.breadcrumbs?.[0]?.message]).toEqual([kept, kept, kept])
  })

  it('keeps only the method, the route and the user agent of a request, without query, cookies or body', () => {
    const scrubbed = scrubEvent(eventWith({
      request: {
        method: 'POST',
        url: 'https://acme.example.com/pay/ABCDEFGHIJKLMNOPQRSTUVWX1234/confirm?access_token=secret&phone=0551234567',
        headers: { Cookie: 'session_id=abc', Authorization: 'Bearer x', 'user-agent': 'UA/1' },
        cookies: { session_id: 'abc' },
        data: { password: 'p' },
        query_string: 'access_token=secret',
      },
    }), context)
    expect(scrubbed.request).toEqual({ method: 'POST', url: '/pay/:token/confirm', headers: { 'User-Agent': 'UA/1' } })
  })

  it('drops everything outside the allow-list and sets the user, tags, release and environment', () => {
    const scrubbed = scrubEvent(eventWith({
      server_name: 'host-1', extra: { body: 'x' }, contexts: { os: {} }, modules: { a: '1' }, transaction: '/pay/secret',
      user: { id: '9', email: 'a@b.com', ip_address: '1.2.3.4' },
      exception: { values: [{ type: 'Error', value: 'x', stacktrace: { frames: [{ filename: 'a.js', lineno: 3, vars: { token: 't' }, context_line: 'secret()' }] } }] },
    }), { ...context, userId: 42 })
    expect(scrubbed).not.toHaveProperty('server_name')
    expect(scrubbed).not.toHaveProperty('extra')
    expect(scrubbed).not.toHaveProperty('contexts')
    expect(scrubbed).not.toHaveProperty('modules')
    expect(scrubbed).not.toHaveProperty('transaction')
    expect(scrubbed.user).toEqual({ id: '42' })
    expect(scrubbed.tags).toEqual({ runtime: 'web-server', tenant: 'acme', release: 'rel-1' })
    expect(scrubbed.release).toBe('rel-1')
    expect(scrubbed.environment).toBe('staging')
    expect(scrubbed.exception?.values?.[0]?.stacktrace?.frames).toEqual([{ filename: 'a.js', lineno: 3 }].map(frame => expect.objectContaining(frame)))
    expect(scrubbed.exception?.values?.[0]?.stacktrace?.frames?.[0]).not.toHaveProperty('vars')
    expect(scrubbed.exception?.values?.[0]?.stacktrace?.frames?.[0]).not.toHaveProperty('context_line')
  })

  it('strips query, fragment and tokens from a frame location and keeps only the plain fields of sdk and mechanism', () => {
    const page = 'https://t.example/pay/ABCDEFGHIJKLMNOPQRSTUVWX1234?access_token=SECRETTOKEN#frag'
    const scrubbed = scrubEvent(eventWith({
      sdk: { name: 'sentry.javascript.browser', version: '11.0.0', integrations: ['Dedupe'], packages: [{ name: 'p', version: '1' }], settings: { a: 1 } },
      exception: { values: [{ type: 'Error', value: 'x', mechanism: { type: 'onerror', handled: false, data: { url: page }, meta: { a: 1 } }, stacktrace: { frames: [{ filename: page, abs_path: page, lineno: 1 }, { filename: 'app:///_nuxt/entry.js?v=SECRETTOKEN', lineno: 2 }] } }] },
    }), context)
    expect(scrubbed.sdk).toEqual({ name: 'sentry.javascript.browser', version: '11.0.0' })
    expect(scrubbed.exception?.values?.[0]?.mechanism).toEqual({ type: 'onerror', handled: false })
    const frames = scrubbed.exception?.values?.[0]?.stacktrace?.frames
    expect(frames?.[0]).toMatchObject({ filename: '/pay/:token', abs_path: '/pay/:token' })
    expect(frames?.[1]?.filename).toBe('/_nuxt/entry.js')
    expect(JSON.stringify(scrubbed)).not.toContain('SECRETTOKEN')
  })

  it('sends only the static template of a log entry, never its params, formatted text or message', () => {
    const scrubbed = scrubEvent(eventWith({
      message: 'failed for Ahmed Private',
      logentry: { message: 'failed for %s', formatted: 'failed for Ahmed Private', params: ['Ahmed Private', 'a.b@example.com'] },
    }), context)
    expect(scrubbed.logentry).toEqual({ message: 'failed for %s' })
    expect(scrubbed.message).toBeUndefined()
    expect(JSON.stringify(scrubbed)).not.toContain('Ahmed')
  })

  it('cuts texts at 300 characters and masks URL credentials and Bearer tokens', () => {
    expect(scrubReportText('x'.repeat(500))).toHaveLength(300)
    const masked = scrubReportText('GET https://user:hunter2@host.example/p with Authorization: Bearer abc.def-123')
    for (const secret of ['hunter2', 'user:', 'abc.def-123']) expect(masked).not.toContain(secret)
    expect(masked).toContain('https://[redacted]@host.example/p')
    const scrubbed = scrubEvent(eventWith({
      exception: { values: [{ type: 'Error', value: 'y'.repeat(500) }] },
      breadcrumbs: [{ category: 'ui', message: 'z'.repeat(500) }],
    }), context)
    expect(scrubbed.exception?.values?.[0]?.value).toHaveLength(300)
    expect(scrubbed.breadcrumbs?.[0]?.message).toHaveLength(300)
  })

  it('masks secret query values and token path segments in exception and breadcrumb texts', () => {
    const text = 'FetchError: [GET] "/api/v1/public/appointments/bookings/42?access_token=abcdEFGH-ijklMNOP-qrstUVWX": 404'
    const masked = scrubReportText(text)
    expect(masked).toContain('/api/v1/public/appointments/bookings/42?access_token=***')
    expect(masked).not.toContain('abcdEFGH')
    expect(scrubReportText('open /pay/ABCDEFGHIJKLMNOPQRSTUVWX1234/confirm?x=1&hub.verify_token=zzz&api_key=k1')).toBe('open /pay/:token/confirm?x=1&hub.verify_token=***&api_key=***')
    const scrubbed = scrubEvent(eventWith({
      exception: { values: [{ type: 'Error', value: text }] },
      breadcrumbs: [{ category: 'fetch', message: text }],
    }), context)
    expect(JSON.stringify(scrubbed)).not.toContain('abcdEFGH')
  })

  it('sets no user when the id is unknown', () => {
    expect(scrubEvent(eventWith({ user: { id: '9' } }), context).user).toBeUndefined()
  })
})

it('redacts buy landing tokens including short, encoded and malformed inputs in reports', () => {
  for (const token of ['short', 'a%2Fb', 'x.y', 'secret_token_12345678901234567890']) {
    const path = `/pay/buy/${token}`
    expect(scrubReportText(`GET ${path}?x=1`)).toBe('GET /pay/buy/:token?x=1')
    const event = scrubEvent(eventWith({ request: { url: `https://tenant.test${path}` } }), { runtime: 'web-browser' })
    expect(event.request?.url).toBe('/pay/buy/:token')
  }
})
