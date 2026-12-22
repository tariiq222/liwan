import { isIP } from 'node:net'
import { createError, getHeader, type H3Event } from 'h3'
import { tenantRequest, tenantUpstreamHeaders } from './tenantRequest'

const CLIENT_ADDRESS_HEADER = 'x-liwan-client-ip'

/** A plain IP address: no padding, no zone id. */
function isPlainIp(value: string | undefined): value is string {
  return !!value && value === value.trim() && !value.includes('%') && isIP(value) !== 0
}

/** Dedicated edge opt-in only. The operator must expose Caddy alone and let
 * it overwrite these private fields from its socket peer on every Nuxt hop. */
export function authUpstreamHeaders(event: H3Event, clientIpHeader = ''): Record<string, string> {
  if (tenantRequest(event) || process.env.LIWAN_RELEASE_ROUTES_DIR) return tenantUpstreamHeaders(event)
  if (!clientIpHeader) return {}
  if (clientIpHeader !== CLIENT_ADDRESS_HEADER) {
    throw createError({ statusCode: 503, message: 'auth_proxy_identity_configuration_invalid' })
  }
  const clientIp = getHeader(event, clientIpHeader)
  if (!isPlainIp(clientIp)) {
    throw createError({ statusCode: 503, message: 'auth_proxy_identity_invalid' })
  }
  const host = getHeader(event, 'x-liwan-client-host')
  const proto = getHeader(event, 'x-liwan-client-proto')
  if (!host || /[\s/\\?#@,]/.test(host) || !['http', 'https'].includes(proto ?? '')) {
    throw createError({ statusCode: 503, message: 'auth_proxy_origin_invalid' })
  }
  try {
    if (!new URL(`${proto}://${host}`).hostname) throw Error()
  } catch {
    throw createError({ statusCode: 503, message: 'auth_proxy_origin_invalid' })
  }
  // Odoo activates ProxyFix only with X-Forwarded-Host. All three fields
  // come from the overwritten edge values, never browser-supplied XFF.
  return { 'x-forwarded-for': clientIp, 'x-forwarded-host': host, 'x-forwarded-proto': proto! }
}

/** The upstream headers of an integration-namespace request: `authUpstreamHeaders`, and on the shared (bound) hop the visitor
 * address too. The edge (Caddy) sets `x-liwan-client-ip` from the socket peer; the guard in front of Nuxt checks the proxy
 * token and the tenant revision (`tenantRequest`), refuses a namespace request without a valid address and relays a valid IP
 * it receives from its trusted peer. Only a plain IP is forwarded: a missing or malformed one is left out and Odoo refuses the request. */
export function integrationUpstreamHeaders(event: H3Event, clientIpHeader = ''): Record<string, string> {
  const headers = authUpstreamHeaders(event, clientIpHeader)
  if (!tenantRequest(event)) return headers
  const clientIp = getHeader(event, CLIENT_ADDRESS_HEADER)
  if (isPlainIp(clientIp)) headers[CLIENT_ADDRESS_HEADER] = clientIp
  return headers
}
