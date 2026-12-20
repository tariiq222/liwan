import { afterAll, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { createApp } from '../http.js'
import { PUBLIC_CONTACT_PATH, PUBLIC_HUMAN_CHECK_PATH } from '../public-site/http.js'
import { FIND_WORKSPACE_PATH } from '../commercial/workspace-lookup-http.js'

const service = { issuer: 'contact-wiring-web', key: 'contact-wiring-service-key-'.repeat(2) }
const config = { installationId: 'contact-wiring-cp', key: 'contact-wiring-installation-key-'.repeat(2), customerCommercialIssuer: service.issuer, customerCommercialServiceKey: service.key,
  contactNotifyEmail: 'owner@liwanos.com', inventoryPath: '/unused', stateDir: '/unused', repositoryRoot: '/unused', python: 'python3', tenantRegistryPath: '/unused/registry.json' }
const client = { release() {}, async query(sql: string) { return sql.startsWith('INSERT INTO service_nonces') ? { rows: [{ nonce: 'fresh' }], rowCount: 1 } : { rows: [], rowCount: 0 } } }
const pool = { connect: async () => client } as unknown as Pool
const address = '192.0.2.10'
const body = JSON.stringify({ name: 'Sara', email: 'sara@acme.com.sa', company: 'Acme', mobile: '+966555000111', message: 'We want a demo', lang: 'ar', consent: true })
const contact = (origin: string) => fetch(origin + PUBLIC_CONTACT_PATH, { method: 'POST', body, headers: { 'content-type': 'application/json', 'x-liwan-client-ip': address,
  ...signServiceRequest({ method: 'POST', path: PUBLIC_CONTACT_PATH, body: `liwan-public-contact:${address}\n${body}`, actor: 'anonymous', anonymous: true, ...service }) } })

async function withApp(run: (origin: string) => Promise<void>) {
  const server = createApp(pool, config)
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const bound = server.address(); if (!bound || typeof bound === 'string') throw Error('missing address')
  try { await run(`http://127.0.0.1:${bound.port}`) } finally { await new Promise<void>(resolve => server.close(() => resolve())) }
}

afterAll(() => { vi.unstubAllEnvs() })

it('opens the contact form with the Turnstile keys', async () => {
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', 'site-key-12345678')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', 'secret-key-12345678')
  await withApp(async origin => {
    const answer = await contact(origin)
    expect(answer.status).toBe(422)
    expect((await answer.json()).code).toBe('turnstile_required')
  })
})
it('fails closed with 503 when the Turnstile keys are missing', async () => {
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', '')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', '')
  await withApp(async origin => { expect((await contact(origin)).status).toBe(503) })
})

it('keeps a host that sets only the retired sign-up names closed, and says at start which settings to set', async () => {
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', '')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', '')
  vi.stubEnv('LIWAN_SIGNUP_TURNSTILE_SITE_KEY', 'site-key-12345678')
  vi.stubEnv('LIWAN_SIGNUP_TURNSTILE_SECRET_KEY', 'secret-key-12345678')
  const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
  try {
    await withApp(async origin => { expect((await contact(origin)).status).toBe(503) })
    const lines = logged.mock.calls.map(call => call.map(String).join(' ')).join('\n')
    expect(lines).toContain('LIWAN_PUBLIC_TURNSTILE_SITE_KEY and LIWAN_PUBLIC_TURNSTILE_SECRET_KEY')
    // The values never reach the log.
    expect(lines).not.toContain('secret-key-12345678')
  } finally { logged.mockRestore() }
})

const post = (origin: string, path: string, headers: Record<string, string> = {}, raw = '{}') => fetch(origin + path, { method: 'POST', body: raw, headers: { 'content-type': 'application/json', ...headers } })
const signedAnonymous = (path: string, body: string, headers: Record<string, string> = {}) => ({ ...headers,
  ...signServiceRequest({ method: 'POST', path, body, actor: 'anonymous', anonymous: true, ...service }) })

it('leaves every retired sign-up and public pricing route unknown, even signed: it answers as a path that never existed', async () => {
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', 'site-key-12345678')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', 'secret-key-12345678')
  const retired = ['terms', 'offer', 'check-slug', 'check-email', 'start', 'resend', 'verify', 'complete', 'status', 'setup-draft'].map(action => `/v1/customer/signup/${action}`)
  await withApp(async origin => {
    // No public handler claims the path, so it falls through to the vendor routes, which refuse a caller without a vendor session.
    const unknown = await post(origin, '/v1/customer/never-existed', signedAnonymous('/v1/customer/never-existed', 'liwan-signup:192.0.2.10\n{}'))
    expect(unknown.status).toBe(401)
    for (const path of [...retired, '/v1/customer/public/pricing']) {
      const answer = await post(origin, path, signedAnonymous(path, 'liwan-signup:192.0.2.10\n{}', { 'x-liwan-signup-client': address }))
      expect(answer.status, path).toBe(unknown.status)
      expect(await answer.json(), path).not.toHaveProperty('ok')
    }
  })
})
it('serves the human-check widget settings to a signed request and fails closed without the keys', async () => {
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', 'site-key-12345678')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', 'secret-key-12345678')
  await withApp(async origin => {
    const answer = await post(origin, PUBLIC_HUMAN_CHECK_PATH, signedAnonymous(PUBLIC_HUMAN_CHECK_PATH, 'liwan-public-human-check:\n{}'))
    expect(answer.status).toBe(200)
    expect(await answer.json()).toEqual({ site_key: 'site-key-12345678', script_url: 'https://challenges.cloudflare.com/turnstile/v0/api.js' })
    expect((await post(origin, PUBLIC_HUMAN_CHECK_PATH)).status).toBe(403)
  })
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', '')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', '')
  await withApp(async origin => {
    expect((await post(origin, PUBLIC_HUMAN_CHECK_PATH, signedAnonymous(PUBLIC_HUMAN_CHECK_PATH, 'liwan-public-human-check:\n{}'))).status).toBe(503)
  })
})
it('keeps the workspace lookup open with the human check alone, and closed without it', async () => {
  const raw = JSON.stringify({ email: 'owner@acme.com.sa', human_token: 'tok' })
  const lookup = (origin: string) => post(origin, FIND_WORKSPACE_PATH, { 'x-liwan-client-ip': address,
    ...signServiceRequest({ method: 'POST', path: FIND_WORKSPACE_PATH, body: `liwan-find-workspace:${address}\n${raw}`, actor: 'anonymous', anonymous: true, ...service }) }, raw)
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', 'site-key-12345678')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', 'secret-key-12345678')
  const server = createApp(pool, config, { humanCheck: async () => false })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const bound = server.address(); if (!bound || typeof bound === 'string') throw Error('missing address')
  try { expect((await lookup(`http://127.0.0.1:${bound.port}`)).status).toBe(422) } finally { await new Promise<void>(resolve => server.close(() => resolve())) }
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SITE_KEY', '')
  vi.stubEnv('LIWAN_PUBLIC_TURNSTILE_SECRET_KEY', '')
  await withApp(async origin => { expect((await lookup(origin)).status).toBe(503) })
})
