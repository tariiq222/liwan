import { appendResponseHeader, type H3Event } from 'h3'
import { demoRedeemSchema } from '@liwan/commercial-contracts'
import { demoTenant, redeemDemoHandoff } from '../../../utils/customer-commercial'
import { authCookiesAreSecure, forwardAuthCookies } from '../../../utils/authCookies'
import { authUpstreamHeaders } from '../../../utils/authUpstreamHeaders'
import { boundedTenantBody, tenantTransport, withTenantBody } from '../../../utils/tenantTransport'
import { uiLocaleHeaders } from '../../../utils/uiLocale'

// The one-time link into a demo workspace: its token is exchanged for the demo's sign-in, which is finished here on the server.
// The browser receives the session and device cookies only; no login, password or token is answered or logged.

// `{token}` with a 43-character token.
const MAX_ENTER_BODY = 1024
const DEVICE_COOKIE = 'liwan_device'

type Credentials = { login: string; password: string; device_token: string }
type SignIn = { cookie: string } | { code: 'demo_expired' | 'unavailable' }

/** Only the read of the browser's body takes a `public` credit: that small pool is every tenant's sign-in pool, so the
 * calls that follow, which carry bodies built here, never hold it while they wait. */
async function entryToken(event: H3Event): Promise<string> {
  const raw = (await withTenantBody(event, 'public', () => boundedTenantBody(event, MAX_ENTER_BODY)))?.toString('utf8') ?? ''
  let body: unknown
  try { body = JSON.parse(raw) } catch { body = null }
  const parsed = demoRedeemSchema.safeParse(body)
  if (!parsed.success) throw createError({ statusCode: 400, data: { code: 'invalid_handoff' } })
  return parsed.data.token
}

const sessionCookie = (headers: Headers) => headers.getSetCookie().find(cookie => cookie.startsWith('session_id='))

/** The two hops of the login route: the password step, then the demo's device cookie in place of a mailed code.
 * Neither hop carries any cookie of the browser's. */
async function signIn(event: H3Event, database: string, identity: Record<string, string>, credentials: Credentials): Promise<SignIn> {
  const { odooUrl } = useRuntimeConfig(event)
  const hop = (path: string, cookie: string, body: unknown) => tenantTransport(event, odooUrl, path, {
    method: 'POST', headers: { 'content-type': 'application/json', ...uiLocaleHeaders(event), ...identity, cookie }, body: JSON.stringify(body),
  })
  const passwordStep = await hop('/web/session/authenticate', '', { jsonrpc: '2.0', method: 'call', params: { db: database, login: credentials.login, password: credentials.password } })
  const answer = await passwordStep.json() as { result?: { uid?: unknown }; error?: { data?: { name?: unknown } } } | null
  if (String(answer?.error?.data?.name).endsWith('.LiwanDemoExpired')) return { code: 'demo_expired' }
  const pending = sessionCookie(passwordStep.headers)
  // A `null` uid is the pending second step, the one state the device route finishes.
  if (!passwordStep.ok || answer?.result?.uid !== null || !pending) return { code: 'unavailable' }
  const deviceStep = await hop('/api/v1/auth/device', `${pending.split(';', 1)[0]}; ${DEVICE_COOKIE}=${credentials.device_token}`, {})
  if (!deviceStep.ok) return { code: (await deviceStep.json() as { code?: unknown } | null)?.code === 'demo_expired' ? 'demo_expired' : 'unavailable' }
  const finished = sessionCookie(deviceStep.headers)
  return finished ? { cookie: finished } : { code: 'unavailable' }
}

export default defineEventHandler(async (event) => {
  const tenant = demoTenant(event)
  setResponseHeader(event, 'referrer-policy', 'no-referrer')
  setResponseHeader(event, 'cache-control', 'no-store')
  assertSameSiteJson(event)
  const credentials = await redeemDemoHandoff(event, tenant.tenantId, await entryToken(event))
  const identity = authUpstreamHeaders(event, useRuntimeConfig(event).authProxyClientIpHeader)
  // A transport failure or an answer that is not JSON is as unavailable as a refused hop.
  const signed = await signIn(event, tenant.database, identity, credentials).catch((): SignIn => ({ code: 'unavailable' }))
  if ('code' in signed) throw createError({ statusCode: signed.code === 'demo_expired' ? 403 : 503, data: { code: signed.code } })
  forwardAuthCookies(event, new Headers({ 'set-cookie': signed.cookie }), authCookiesAreSecure(event, identity))
  // Odoo's device route sets no device cookie; the edge gives this one its host prefix and lifetime.
  appendResponseHeader(event, 'set-cookie', `${DEVICE_COOKIE}=${credentials.device_token}; Path=/; HttpOnly; Secure; SameSite=Lax`)
  return { ok: true as const }
})
