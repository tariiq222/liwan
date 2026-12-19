import { setCookie, type H3Event } from 'h3'
import { signupSetupDraftSchema } from '@liwan/commercial-contracts'
import { acceptOutcome, assertPublicMutationOrigin, pickAcceptBody } from '../../utils/invitation-accept'
import { customerControlBase, invitationAcceptHeaders } from '../../utils/customer-commercial'
import { authCookiesAreSecure, forwardAuthCookies } from '../../utils/authCookies'
import { authUpstreamHeaders } from '../../utils/authUpstreamHeaders'
import { tenantRequest } from '../../utils/tenantRequest'
import { boundedTenantBody, tenantTransport, withTenantBody, withUpstreamSlot } from '../../utils/tenantTransport'
import { uiLocaleHeaders } from '../../utils/uiLocale'

const DEVICE_COOKIE_MAX_AGE = 30 * 24 * 60 * 60

type AcceptRuntimeConfig = {
  customerCommercialPublicOrigin?: string
  customerCommercialControlUrl?: string
  customerCommercialIssuer?: string
  customerCommercialServiceKey?: string
  customerCommercialTenantId?: string
  odooUrl?: string
  odooDb?: string
  authProxyClientIpHeader?: string
}

type AuthenticateUpstreamBody = {
  result?: { uid?: number | null | false }
  error?: unknown
}

function extractSessionCookie(headers: Headers): string | null {
  const setCookies = typeof headers.getSetCookie === 'function'
    ? headers.getSetCookie()
    : (headers.get('set-cookie') ? [headers.get('set-cookie')!] : [])
  for (const entry of setCookies) {
    const match = /(?:^|,\s*)session_id=([^;,\s]+)/.exec(entry)
    if (match?.[1]) return `session_id=${match[1]}`
  }
  return null
}

/** Completes Odoo sign-in for a founder invitation using the password just set and the one-time
 *  remembered-device token returned by the control plane. Failures never fail the accept response
 *  (the password is already set and the invitation consumed); the page falls back to manual sign-in. */
async function signInFounder(
  event: H3Event,
  config: Pick<AcceptRuntimeConfig, 'odooUrl' | 'odooDb' | 'authProxyClientIpHeader'>,
  login: string,
  password: string,
  deviceToken: string,
): Promise<boolean> {
  try {
    const odooUrl = config.odooUrl ?? ''
    if (!odooUrl) return false
    const tenant = tenantRequest(event)
    const bound = Boolean(tenant || process.env.LIWAN_RELEASE_ROUTES_DIR)
    const identityHeaders = authUpstreamHeaders(event, config.authProxyClientIpHeader)
    const localeHeaders = uiLocaleHeaders(event)
    const send = (path: string, init: { method: string; headers: Record<string, string>; body: string }) => bound
      ? tenantTransport(event, odooUrl, path, init)
      : withUpstreamSlot(signal => fetch(`${odooUrl}${path}`, { ...init, signal }), event)

    const authRes = await send('/web/session/authenticate', {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...(bound ? { cookie: '' } : {}), ...localeHeaders, ...identityHeaders },
      body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { db: tenant?.database ?? config.odooDb, login, password } }),
    })
    if (authRes.status !== 200) return false
    const authBody = await authRes.json().catch(() => null) as AuthenticateUpstreamBody | null
    if (!authBody || typeof authBody !== 'object' || authBody.error) return false

    const uid = authBody.result?.uid
    const secure = authCookiesAreSecure(event, identityHeaders)
    let finalHeaders: Headers | null = null

    if (typeof uid === 'number' && uid > 0) {
      finalHeaders = authRes.headers
    } else if (uid === null) {
      const sessionCookie = extractSessionCookie(authRes.headers)
      if (!sessionCookie) return false
      const deviceRes = await send('/api/v1/auth/device', {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          cookie: `${sessionCookie}; liwan_device=${deviceToken}`,
          ...localeHeaders,
          ...identityHeaders,
        },
        body: '{}',
      })
      if (deviceRes.status !== 200) return false
      finalHeaders = extractSessionCookie(deviceRes.headers) ? deviceRes.headers : authRes.headers
    } else {
      return false
    }

    if (!extractSessionCookie(finalHeaders)) return false
    forwardAuthCookies(event, finalHeaders, secure)
    setCookie(event, 'liwan_device', deviceToken, {
      httpOnly: true,
      sameSite: 'lax',
      path: '/',
      secure,
      maxAge: DEVICE_COOKIE_MAX_AGE,
    })
    return true
  } catch {
    return false
  }
}

// Public route: no user signature. The workspace binding and the visitor's edge-derived address are signed for the
// control plane's tenant check and its per-visitor budget. Never log or echo the token, password, or device token.
export default defineEventHandler(async (event) => {
  const config = useRuntimeConfig(event) as AcceptRuntimeConfig
  setResponseHeader(event, 'cache-control', 'no-store')
  assertPublicMutationOrigin(event, config)
  const base = customerControlBase(config)
  // Bound chunked uploads before parsing, separately from the effect's own deadline.
  const raw = await withTenantBody(event, 'public', () => boundedTenantBody(event, 8 * 1024))
  let parsed: unknown
  try { parsed = JSON.parse(raw?.toString('utf8') ?? '') } catch { parsed = null }
  const body = pickAcceptBody(parsed)
  if (!body) throw createError({ statusCode: 400, data: { code: 'invalid_invitation', message: 'Invalid invitation' } })
  let response
  try {
    const target = new URL('/v1/invitations/accept', base)
    response = await $fetch.raw(target.toString(), {
      method: 'POST', body: JSON.stringify(body), headers: { ...invitationAcceptHeaders(event, config, target), 'content-type': 'application/json', accept: 'application/json' },
      // Longer than control-api's own effect wait (215s), so a slow Odoo effect that still succeeds is not reported
      // to the browser as a failure after the password has already changed.
      redirect: 'error', signal: AbortSignal.timeout(230000),
    })
  } catch (cause: any) {
    const status = Number(cause?.statusCode ?? cause?.response?.status)
    const outcome = acceptOutcome(status, cause?.data?.code)
    if (outcome) throw createError({ statusCode: outcome.status, data: { code: outcome.code, message: outcome.message } })
    // A rate-limited accept says nothing about the token: it is a temporary outage, so the form and Retry stay.
    if (status >= 400 && status < 500 && status !== 429) throw createError({ statusCode: 400, data: { code: 'invalid_invitation', message: 'Invalid invitation' } })
    throw createError({ statusCode: 503, data: { code: 'unavailable', message: 'Service unavailable' } })
  }

  setResponseStatus(event, response.status)
  const data = (response._data ?? null) as {
    login?: unknown
    mode?: unknown
    device_token?: unknown
    setup_draft?: unknown
  } | null
  const login = typeof data?.login === 'string' ? data.login : null
  const mode = data?.mode === 'founder' || data?.mode === 'invite' ? data.mode : undefined
  const deviceToken = typeof data?.device_token === 'string' ? data.device_token : undefined
  const parsedDraft = data?.setup_draft !== undefined ? signupSetupDraftSchema.safeParse(data.setup_draft) : null
  const setupDraft = parsedDraft?.success ? parsedDraft.data : undefined

  let signedIn = false
  if (mode === 'founder' && deviceToken && deviceToken.length >= 20 && login && login.length > 0) {
    signedIn = await signInFounder(event, config, login, body.password, deviceToken)
  }

  return {
    login,
    ...(mode ? { mode } : {}),
    signed_in: signedIn,
    ...(setupDraft ? { setup_draft: setupDraft } : {}),
  }
})
