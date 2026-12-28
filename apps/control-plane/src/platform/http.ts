import type { IncomingHttpHeaders } from 'node:http'
import type { Pool } from 'pg'
import { verifyPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { AI_PROVIDER_ROOT } from '../ai-provider/http.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { logCode } from '../log-text.js'
import { claimServiceNonce } from '../service-nonces.js'
import { resolvePlatformActor } from './actors.js'
import { recordPlatformCall, type PlatformCall } from './audit.js'
import { platformAddressAllowed, type PlatformConfig } from './config.js'
import { PLATFORM_ROUTES, type PlatformRoute } from './routes.js'

export type PlatformInput = { method: string; pathname: string; path: string; raw: string; headers: IncomingHttpHeaders; remoteAddress: string | undefined }
export type PlatformResponse = { status: number; data: unknown }

const NOT_FOUND: PlatformResponse = { status: 404, data: { code: 'not_found', message: 'Endpoint not found' } }
/** One answer for every failed authentication, so a caller cannot tell a bad signature from a replay or from an unknown actor. */
const UNAUTHORIZED: PlatformResponse = { status: 401, data: { code: 'unauthorized', message: 'Unauthorized' } }
const FORBIDDEN: PlatformResponse = { status: 403, data: { code: 'forbidden', message: 'Forbidden' } }
const UNAVAILABLE: PlatformResponse = { status: 503, data: { code: 'service_unavailable', message: 'Control service is unavailable' } }

/** The vendor AI-provider routes live under /v1/platform too; they are not part of this API and stay with the vendor router. */
const isVendorAiProviderPath = (pathname: string) => pathname === AI_PROVIDER_ROOT || pathname.startsWith(`${AI_PROVIDER_ROOT}/`)
const isPlatformPath = (pathname: string) => (pathname === '/v1/platform' || pathname.startsWith('/v1/platform/')) && !isVendorAiProviderPath(pathname)

/**
 * The platform API: null for any other path, 404 for an unknown route or a deployment without the API, then in this order: the caller's address,
 * the service signature, the nonce, the acting user's capability, the input. The acting user is the one in the signed body and nowhere else.
 * Nothing reads `platform_actors` and nothing is audited before the signature and the nonce have passed.
 */
export async function platformHttp(pool: Pool, platform: PlatformConfig | undefined, input: PlatformInput): Promise<PlatformResponse | null> {
  if (!isPlatformPath(input.pathname)) return null
  if (!platform || !platformAddressAllowed(platform, input.remoteAddress)) return NOT_FOUND
  const found = findRoute(input.method, input.pathname)
  if (!found) return NOT_FOUND
  const verified = verifyPlatformRequest({ method: input.method, path: input.path, raw: input.raw, headers: input.headers, issuer: platform.issuer, key: platform.key })
  if (!verified || !(await claimServiceNonce(pool, { issuer: verified.issuer, nonce: verified.nonce, timestamp: verified.timestamp }))) {
    console.error('[control-plane] platform request not authenticated')
    return UNAUTHORIZED
  }
  const { route, match } = found
  const actor = verified.envelope.actor_user_id
  const identity = { issuer: verified.issuer, subject: verified.envelope.actor_subject, user_id: actor }
  const grant = await resolvePlatformActor(pool, identity, route.capability)
  const row = (result: PlatformCall['result'], status: number | null, code: string | null): PlatformCall =>
    ({ issuer: identity.issuer, actor_subject: identity.subject, grant_id: grant?.grant_id ?? null, actor_user_id: actor, capability: route.capability, method: input.method, route: route.name, target: route.target(match), result, status, code })
  /** A refusal or an outcome: the audit row is written, and a row that cannot be written never changes the answer. */
  const answer = async (result: PlatformCall['result'], response: PlatformResponse, code: string | null): Promise<PlatformResponse> => {
    await recorded(pool, row(result, response.status, code))
    return response
  }
  if (!grant) return answer('refused', FORBIDDEN, 'forbidden')
  const parsed = route.input.safeParse(verified.envelope.input)
  if (!parsed.success) return answer('refused', { status: 422, data: { code: 'invalid', message: 'Invalid request body', field: String(parsed.error.issues[0]?.path[0] ?? 'body') } }, 'invalid')
  // An action never runs unrecorded: without its `authorized` row the handler is not called.
  if (!await recorded(pool, row('authorized', null, null))) return UNAVAILABLE
  try {
    return await answer('succeeded', await route.handler({ pool, actor: grant, match, input: parsed.data, platform }), null)
  } catch (error) {
    const { result, response, code } = outcomeOf(route, error)
    return answer(result, response, code)
  }
}

function findRoute(method: string, pathname: string): { route: PlatformRoute; match: RegExpExecArray } | null {
  for (const route of PLATFORM_ROUTES) {
    const match = route.method === method ? route.pattern.exec(pathname) : null
    if (match) return { route, match }
  }
  return null
}

/** A refusal the route raised keeps its status and code; anything else is a failure the caller learns nothing about. */
function outcomeOf(route: PlatformRoute, error: unknown): { result: 'refused' | 'failed'; response: PlatformResponse; code: string } {
  if (error instanceof CommercialHttpError && error.status < 500) {
    return { result: 'refused', response: { status: error.status, data: { code: error.code, message: error.code, ...(error.field ? { field: error.field } : {}) } }, code: error.code }
  }
  console.error(`[control-plane] platform route ${route.name} failed`, logCode(error))
  return { result: 'failed', response: UNAVAILABLE, code: 'service_unavailable' }
}

/** Writes the audit row; false, with a fixed log line, when it cannot be written. */
async function recorded(pool: Pool, call: PlatformCall): Promise<boolean> {
  try {
    await recordPlatformCall(pool, call)
    return true
  } catch {
    console.error('[control-plane] platform audit row not written')
    return false
  }
}
