import { boundedTenantJson, tenantTransport, withTenantBody, withUpstreamSlot } from '../../utils/tenantTransport'
import { tenantRequest } from '../../utils/tenantRequest'
import { authCookiesAreSecure, forwardAuthCookies } from '../../utils/authCookies'
import { visitorUpstreamHeaders } from '../../utils/authUpstreamHeaders'
import { uiLocaleHeaders } from '../../utils/uiLocale'

// Credential JSON is small; 64KiB leaves generous room for long credentials and encoding.
const MAX_LOGIN_BODY = 64 * 1024
// The lifecycle refusals Odoo raises at sign-in, by the end of the exception's name.
const LIFECYCLE_REFUSALS = [['.LiwanTenantSuspended', 'tenant_suspended'], ['.LiwanDemoExpired', 'demo_expired']] as const

type LoginUpstreamBody = {
  result?: { uid?: number | null | false }
  code?: unknown
  retry_after?: unknown
  details?: { retry_after?: unknown; retry_after_seconds?: unknown }
  error?: {
    code?: unknown
    message?: unknown
    data?: {
      name?: unknown
      message?: unknown
      retry_after?: unknown
    }
  }
}

function parsePositiveSeconds(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) return Math.ceil(value)
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!trimmed) return undefined
    if (/^\d+(?:\.\d+)?$/.test(trimmed)) {
      const seconds = Number(trimmed)
      return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : undefined
    }
    const at = Date.parse(trimmed)
    if (Number.isFinite(at)) {
      const delta = Math.ceil((at - Date.now()) / 1000)
      return delta > 0 ? delta : undefined
    }
  }
  return undefined
}

function retryAfterSeconds(headers: Headers, body: LoginUpstreamBody | null): number | undefined {
  return parsePositiveSeconds(headers.get('retry-after'))
    ?? parsePositiveSeconds(body?.retry_after)
    ?? parsePositiveSeconds(body?.details?.retry_after)
    ?? parsePositiveSeconds(body?.details?.retry_after_seconds)
    ?? parsePositiveSeconds(body?.error?.data?.retry_after)
}

function isRateLimitError(status: number, body: LoginUpstreamBody | null, errorName: string): boolean {
  return status === 429
    || body?.code === 'rate_limited'
    || body?.error?.code === 429
    || errorName === 'TooManyRequests'
    || errorName.endsWith('.TooManyRequests')
    || errorName === 'RateLimitExceeded'
    || errorName.endsWith('.RateLimitExceeded')
}

function isAccessDeniedError(status: number, body: LoginUpstreamBody, errorName: string): boolean {
  if (errorName === 'AccessDenied' || errorName.endsWith('.AccessDenied')) return true
  if (!errorName && body.error && (body.error.message === 'Access Denied' || status === 401)) return true
  return false
}

export default defineEventHandler(async (event) => {
  assertSameSiteJson(event)
  return withTenantBody(event, 'public', async () => {
    const { login, password } = await boundedTenantJson<{ login?: string; password?: string }>(event, MAX_LOGIN_BODY)
    if (!login || !password) {
      throw createError({ statusCode: 400, data: { code: 'missing_credentials', message: 'Login and password are required.' } })
    }
    const { odooUrl, odooDb, authProxyClientIpHeader } = useRuntimeConfig(event)
    const tenant = tenantRequest(event)

    const send = tenant || process.env.LIWAN_RELEASE_ROUTES_DIR ? (options: { method: string; headers: Record<string, string>; body: string }) => tenantTransport(event, odooUrl, '/web/session/authenticate', options) : (options: RequestInit) => withUpstreamSlot(signal => fetch(`${odooUrl}/web/session/authenticate`, { ...options, signal }), event)
    const identityHeaders = visitorUpstreamHeaders(event, authProxyClientIpHeader)
    const upstream = await send({
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...uiLocaleHeaders(event), ...identityHeaders },
      body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { db: tenant?.database ?? odooDb, login, password } }),
    })

    if (upstream.status === 429) {
      const raw = await upstream.json().catch(() => null)
      const parsed = raw && typeof raw === 'object' ? raw as LoginUpstreamBody : null
      const retryAfter = retryAfterSeconds(upstream.headers, parsed)
      throw createError({ statusCode: 429, data: { code: 'rate_limited', ...(retryAfter !== undefined ? { retry_after: retryAfter } : {}) } })
    }

    // A proxy error page or an empty body is an unavailable upstream, never a raw SyntaxError.
    const rawBody = await upstream.json().catch(() => {
      throw createError({ statusCode: 502, message: 'tenant_upstream_unavailable', data: { code: 'tenant_upstream_unavailable' } })
    })
    if (!rawBody || typeof rawBody !== 'object') {
      throw createError({ statusCode: 502, message: 'tenant_upstream_unavailable', data: { code: 'tenant_upstream_unavailable' } })
    }
    const body = rawBody as LoginUpstreamBody

    if (upstream.status >= 500) {
      throw createError({ statusCode: 503, data: { code: 'unavailable' } })
    }

    // Odoo raises these only after the password checked out, so naming
    // the refusal reveals nothing to a caller without valid credentials.
    const errorName = typeof body.error?.data?.name === 'string' ? body.error.data.name : ''
    const lifecycle = LIFECYCLE_REFUSALS.find(([suffix]) => errorName.endsWith(suffix))
    if (lifecycle) throw createError({ statusCode: 403, data: { code: lifecycle[1] } })
    if (isRateLimitError(upstream.status, body, errorName)) {
      const retryAfter = retryAfterSeconds(upstream.headers, body)
      throw createError({ statusCode: 429, data: { code: 'rate_limited', ...(retryAfter !== undefined ? { retry_after: retryAfter } : {}) } })
    }
    if (body.error) {
      // Code only, no message: the *client* owns the wording so it lands in the active locale.
      // Only AccessDenied (including Odoo's per-account throttle, which raises plain AccessDenied
      // to avoid account enumeration) maps to invalid_credentials; unexpected server exceptions
      // map to 503 unavailable so outages are never misreported as wrong credentials.
      if (isAccessDeniedError(upstream.status, body, errorName)) {
        throw createError({ statusCode: 401, data: { code: 'invalid_credentials' } })
      }
      throw createError({ statusCode: 503, data: { code: 'unavailable' } })
    }
    if (body.result?.uid === false) {
      throw createError({ statusCode: 401, data: { code: 'invalid_credentials' } })
    }
    if (body.result?.uid === undefined) {
      throw createError({ statusCode: 503, data: { code: 'unavailable' } })
    }

    forwardAuthCookies(event, upstream.headers, authCookiesAreSecure(event, identityHeaders))

    if (body.result.uid === null) {
      // The second step is mandatory for every account: the cookie above now carries pre_uid/pre_login and no
      // real session, and the page continues with a 6-digit code.
      return { ok: false as const, mfa: 'code' as const }
    }
    return { ok: true as const }
  })
})
