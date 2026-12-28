import type { H3Event } from 'h3'
import { getProxyRequestHeaders } from 'h3'
import { type HeavyBudget, legacyTenantResponse, MAX_PUBLIC_HOOK_BODY, MAX_PUBLIC_MFA_BODY, tenantTransport } from './tenantTransport'
import { INTEGRATION_API_NAMESPACE } from './integrationNamespace'
import { integrationUpstreamHeaders } from './authUpstreamHeaders'
import { tenantUpstreamHeaders } from './tenantRequest'
import { withUiLocale } from './uiLocale'

/**
 * The one public namespace of the Odoo API: every route under it is `auth='public'`, answers
 * without a session and is reached by anonymous visitors (a payer, a booking guest). Nuxt forwards
 * it without the browser's cookies and drops any cookie Odoo would set, so a public request can
 * neither use nor create a session.
 */
export const PUBLIC_API_NAMESPACE = '/api/v1/public/'
export const PUBLIC_API_NAMESPACE_METHODS = ['GET', 'HEAD', 'POST'] as const
/** The integration-key namespace (owner decision F, 2026-12-21): `auth='integration_key'`, bearer key, no cookie. Browsers on other
 * origins reach it with a publishable key, so OPTIONS (the CORS preflight) is forwarded to Odoo, which answers it. */
export const INTEGRATION_API_NAMESPACE_METHODS = ['GET', 'POST', 'PUT', 'OPTIONS'] as const
/** The invited requester's booking-link routes: the one public surface a visitor can open on a page that retries,
 * so they take their own admission pool instead of the shared public one (sign-in must never queue behind them). */
export const BOOKING_API_PREFIX = '/api/v1/public/appointments/'
/** Public JSON bodies are small forms: a token and a few ids. */
export const MAX_PUBLIC_API_BODY = 16 * 1024
/** The customer's quotation answer carries a drawn signature (a base64 PNG of up to 48 KB), so the quotation routes take a larger body. */
export const SALES_API_PREFIX = '/api/v1/public/sales/'
export const MAX_PUBLIC_SALES_BODY = 96 * 1024

// The auth='public' routes outside the public namespace: login-page branding, the second step of a
// sign-in (which needs the pre-login session cookie) and the inbox provider webhooks (WhatsApp and TikTok sign
// every POST with HMAC; Odoo verifies it). Everything under the public namespace is public too, without cookies;
// everything else requires a session cookie.
// The inbox provider webhooks: WhatsApp and TikTok call them from their own servers and sign every POST.
export const WHATSAPP_HOOK_PATH = '/api/v1/inbox/hooks/whatsapp'
export const TIKTOK_HOOK_PATH = '/api/v1/inbox/hooks/tiktok'
export const PROVIDER_HOOK_PATHS: ReadonlySet<string> = new Set([WHATSAPP_HOOK_PATH, TIKTOK_HOOK_PATH])
export const BRANDING_PATH = '/api/v1/branding'
export const PUBLIC_API_METHODS = new Map<string, readonly string[]>([
  [BRANDING_PATH, ['GET', 'HEAD']],
  ...['preview', 'challenge', 'verify', 'quote', 'order'].map(action => [`/api/v1/public/payments/buy-links/${action}`, ['POST']] as [string, readonly string[]]),
  ['/api/v1/auth/channels', ['GET']],
  ['/api/v1/auth/code', ['POST']],
  ['/api/v1/auth/verify', ['POST']],
  ['/api/v1/auth/device', ['POST']],
  [WHATSAPP_HOOK_PATH, ['GET', 'POST']],
  [TIKTOK_HOOK_PATH, ['POST']],
])
export const PUBLIC_BODY_LIMITS = new Map<string, number>([
  ['/api/v1/auth/channels', MAX_PUBLIC_MFA_BODY],
  ['/api/v1/auth/code', MAX_PUBLIC_MFA_BODY],
  ['/api/v1/auth/verify', MAX_PUBLIC_MFA_BODY],
  ['/api/v1/auth/device', MAX_PUBLIC_MFA_BODY],
  [WHATSAPP_HOOK_PATH, MAX_PUBLIC_HOOK_BODY],
  [TIKTOK_HOOK_PATH, MAX_PUBLIC_HOOK_BODY],
])

/** The largest JSON body a public path takes: its own limit, the quotation routes' larger one, or the form size; undefined outside the public namespace. */
export function publicBodyLimit(apiPath: string): number | undefined {
  const own = PUBLIC_BODY_LIMITS.get(apiPath)
  if (own !== undefined) return own
  if (apiPath.startsWith(SALES_API_PREFIX)) return MAX_PUBLIC_SALES_BODY
  return isPublicApiPath(apiPath) || isIntegrationApiPath(apiPath) ? MAX_PUBLIC_API_BODY : undefined
}

/** Not `/api/v1/integrations/` (plural): that is the session settings API and keeps its session behaviour. */
export function isIntegrationApiPath(apiPath: string): boolean {
  return apiPath.startsWith(INTEGRATION_API_NAMESPACE)
}

export function isPublicApiPath(apiPath: string): boolean {
  return apiPath.startsWith(PUBLIC_API_NAMESPACE)
}

/** The paths forwarded with no cookie either way: the public namespace, the provider webhooks (their signature is
 * the credential) and the login-page branding, and the integration-key namespace (its key is the credential). None of them reads a session, so none may carry or set one. */
export function isCookielessApiPath(apiPath: string): boolean {
  return isPublicApiPath(apiPath) || isIntegrationApiPath(apiPath) || PROVIDER_HOOK_PATHS.has(apiPath) || apiPath === BRANDING_PATH
}

/** Whether a public path is one of the invited requester's booking-link routes, which draw on the `booking` pool. */
export function isBookingApiPath(apiPath: string): boolean {
  return apiPath.startsWith(BOOKING_API_PREFIX)
}

/** Forward one public request to Odoo with no cookie either way. `path` is canonical and may carry a query. */
export async function forwardPublicApi(event: H3Event, odooUrl: string, path: string, options: { method: string; body?: Buffer; heavy?: HeavyBudget; clientIpHeader?: string }): Promise<Response> {
  const isIntegration = isIntegrationApiPath(path.split('?')[0] ?? path)
  const integration = isIntegration ? { integration: true } : {}
  // The caller's address (for the key's per-client rate limit) is the edge's overwritten value (`x-liwan-client-ip` on the
  // bound hop, `x-forwarded-*` on the dedicated one), never a client-supplied one.
  const identity = isIntegration ? integrationUpstreamHeaders(event, options.clientIpHeader) : {}
  const response = Object.keys(tenantUpstreamHeaders(event)).length
    ? await tenantTransport(event, odooUrl, path, { method: options.method, body: options.body, headers: { cookie: '', ...identity }, heavy: options.heavy, ...integration })
    : await legacyTenantResponse(event, odooUrl, path, { method: options.method, body: options.body, headers: { ...withUiLocale(event, withoutCookie(getProxyRequestHeaders(event, { host: false }), isIntegration)), ...identity }, heavy: options.heavy, ...integration })
  response.headers.delete('set-cookie')
  return response
}

/** The headers a client could use to name another address or host; an integration request carries the edge's own instead. */
const CLIENT_ADDRESS_HEADERS = /^(?:x-forwarded-.+|forwarded|x-real-ip|true-client-ip|cf-connecting-ip|x-liwan-client-.+)$/

function withoutCookie(headers: Record<string, string | undefined>, withoutClientAddress = false): Record<string, string> {
  const kept: Record<string, string> = {}
  for (const [name, value] of Object.entries(headers)) {
    const lower = name.toLowerCase()
    if (value !== undefined && lower !== 'cookie' && !(withoutClientAddress && CLIENT_ADDRESS_HEADERS.test(lower))) kept[name] = value
  }
  return kept
}
