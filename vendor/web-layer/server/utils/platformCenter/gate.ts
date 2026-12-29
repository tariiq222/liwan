import { getHeader, getQuery, getRequestURL, isError, setResponseHeader, setResponseStatus, type H3Event } from 'h3'
import { assertSameSiteJson } from '~~/server/utils/same-site'
import { requireRequestSession } from '~~/server/utils/apiSessionAdmission'
import { boundedTenantBody, withTenantBody } from '~~/server/utils/tenantTransport'
import { callControlPlane } from './client'
import { platformCenterConfig, type PlatformCenterRuntimeConfig } from './config'
import { fail, forbidden, notFound } from './failure'
import { allowPlatformWrite } from './rateLimit'
import { findPlatformCenterRoute, type PlatformCenterRoute } from './routes'
import { readPlatformSession } from './session'

const BROWSER_PREFIX = '/api/platform-center'
const MAX_BODY = 4 * 1024
/** Keys that name who acts or what signs. The acting user is the signed-in session's, derived here and nowhere else, so a client that sends one is refused. */
const FORGED_KEYS = new Set(['actor_user_id', 'actoruserid', 'actor_id', 'actorid', 'actor_subject', 'actorsubject', 'issuer', 'service_key', 'servicekey'])

function assertNoForgedFields(value: unknown, depth = 0): void {
  if (depth > 8 || value === null || typeof value !== 'object') return
  if (Array.isArray(value)) { for (const item of value) assertNoForgedFields(item, depth + 1); return }
  for (const [key, item] of Object.entries(value)) {
    if (FORGED_KEYS.has(key.toLowerCase())) fail(400, 'forbidden_field', 'Identity fields are not accepted from the client')
    assertNoForgedFields(item, depth + 1)
  }
}

function invalid(field: string): never {
  return fail(422, 'invalid', `Invalid request: ${field}`)
}

/** The route's input from the query string: only the keys the route lists, each once, integers as integers. */
function inputFromQuery(route: PlatformCenterRoute, query: Record<string, unknown>): Record<string, unknown> {
  const input: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(query)) {
    const field = route.query[key]
    if (!field || typeof value !== 'string') return invalid(key)
    if (field.type === 'string') input[field.to] = value
    else if (/^[0-9]{1,9}$/.test(value)) input[field.to] = Number(value)
    else return invalid(key)
  }
  return input
}

async function inputFromBody(event: H3Event): Promise<Record<string, unknown>> {
  const raw = (await withTenantBody(event, 'session', () => boundedTenantBody(event, MAX_BODY)))?.toString('utf8')
  let body: unknown
  try { body = JSON.parse(raw ?? '') } catch { return fail(400, 'invalid_json', 'A JSON object body is required') }
  if (body === null || typeof body !== 'object' || Array.isArray(body)) return fail(400, 'invalid_json', 'A JSON object body is required')
  assertNoForgedFields(body)
  return body as Record<string, unknown>
}

/**
 * In this order, each step before any control-plane call:
 * the configuration (unset: 404), the route (unknown: 404), a write's same-site JSON check, the session cookie (401), the
 * client's query fields (an identity field: 400), a write's query string (422), request session admission, a write's body,
 * the account id, permanent subject and capabilities read from
 * the visitor's own Odoo session, a write by a read-only tenant or account (403), the route's capability (403), a write's rate
 * limit, the route's input (422). Only then is the control plane called, signed by this instance, carrying the id from
 * `/api/v1/me` and its bound subject from the capabilities response. The answer is parsed with the route's schema.
 */
async function answer(event: H3Event, runtime: PlatformCenterRuntimeConfig): Promise<unknown> {
  const config = platformCenterConfig(runtime)
  if (!config) return notFound()
  const pathname = getRequestURL(event).pathname
  const found = pathname.startsWith(`${BROWSER_PREFIX}/`) ? findPlatformCenterRoute(event.method, pathname.slice(BROWSER_PREFIX.length)) : null
  if (!found) return notFound()
  const { route, match } = found
  const write = route.method !== 'GET'
  if (write) assertSameSiteJson(event)
  if (!getHeader(event, 'cookie')) return fail(401, 'unauthorized', 'A signed-in session is required')
  const query = getQuery(event)
  assertNoForgedFields(query)
  // A write's input is its body and nothing else.
  if (write && getRequestURL(event).search) return invalid('query')
  await requireRequestSession(event)
  const body = write ? await inputFromBody(event) : null
  const session = await readPlatformSession(event, config.odooUrl)
  if (write && session.writeRefusal) return fail(403, session.writeRefusal, 'This account has read-only access')
  if (!session.actorSubject || !session.capabilities.has(route.capability)) return forbidden()
  if (write && !allowPlatformWrite(session.userId)) return fail(429, 'rate_limited', 'Too many requests, try again shortly')
  const parsed = route.input.safeParse(body ?? inputFromQuery(route, query))
  if (!parsed.success) return invalid(String(parsed.error.issues[0]?.path[0] ?? 'body'))
  return callControlPlane(config, { path: route.upstream(match), actorUserId: session.userId, actorSubject: session.actorSubject, input: parsed.data as Record<string, unknown>, response: route.response })
}

/** The platform centre's one entry: every answer, a refusal included, is sent uncached. */
export async function handlePlatformCenter(event: H3Event, runtime: PlatformCenterRuntimeConfig): Promise<unknown> {
  setResponseHeader(event, 'cache-control', 'no-store')
  try {
    return await answer(event, runtime)
  } catch (error) {
    // Nitro's error handler rewrites a thrown 404 to `Cache-Control: no-cache`, so a 404 is answered here.
    if (!isError(error) || error.statusCode !== 404) throw error
    setResponseStatus(event, 404)
    return { statusCode: 404, data: error.data }
  }
}
