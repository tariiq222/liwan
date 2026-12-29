import type { ZodType } from 'zod'
import { signPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { egressPost, type EgressReply } from '~~/server/utils/egressPost'
import type { PlatformCenterConfig } from './config'
import { fail, unavailable } from './failure'

const TIMEOUT_MS = 10_000
/** Far above a page of 25 records; an answer past it is an outage. */
const MAX_ANSWER_BYTES = 8 * 1024 * 1024
/** A refusal's code is copied from the control plane's answer only when it looks like one; its message never is. */
const CODE = /^[a-z][a-z0-9_]{0,63}$/

/**
 * One signed call to the control plane. The body is `{actor_user_id, actor_subject, input}` and nothing else rides along: no cookie, no
 * browser header. The service key signs and is never put in a header, a log line or an error. The answer is parsed with the
 * route's schema; whatever does not match is an outage, never passed through.
 */
export async function callControlPlane<T>(config: PlatformCenterConfig, call: { path: string; actorUserId: number; actorSubject: string; input: Record<string, unknown>; response: ZodType<T> }): Promise<T> {
  const target = new URL(call.path, config.control)
  const signed = signPlatformRequest({
    method: 'POST', path: `${target.pathname}${target.search}`, envelope: { actor_user_id: call.actorUserId, actor_subject: call.actorSubject, input: call.input }, issuer: config.issuer, key: config.key,
  })
  let reply: EgressReply
  try {
    reply = await egressPost(target, {
      payload: signed.body, headers: { ...signed.headers, 'content-type': 'application/json', accept: 'application/json' },
      timeoutMs: TIMEOUT_MS, maxAnswerBytes: MAX_ANSWER_BYTES, proxyUrl: config.proxyUrl,
    })
  } catch {
    console.error('[platform-center] control plane not reached')
    return unavailable()
  }
  let body: unknown = null
  try { body = JSON.parse(reply.body) } catch { /* an answer without a JSON body carries only its status */ }
  if (reply.status === 401) {
    // The control plane did not accept this instance's signature: a deployment fault the visitor cannot act on.
    console.error('[platform-center] control plane refused the service signature')
    return unavailable()
  }
  if (reply.status >= 500) return unavailable()
  if (reply.status >= 400) {
    const refusal = body && typeof body === 'object' ? (body as { code?: unknown; field?: unknown }) : {}
    const code = typeof refusal.code === 'string' && CODE.test(refusal.code) ? refusal.code : 'request_failed'
    return fail(reply.status, code, code)
  }
  const parsed = call.response.safeParse(body)
  if (!parsed.success) {
    console.error('[platform-center] control plane answer did not match its contract')
    return unavailable()
  }
  return parsed.data
}
