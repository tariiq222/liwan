import { readFileSync, statSync } from 'node:fs'
import { Agent, request as httpsRequest, type AgentOptions } from 'node:https'
import type { H3Event } from 'h3'
import { createError, getHeader } from 'h3'
import { HelpdeskRequestAnswerSchema, HelpdeskRequestSchema, type HelpdeskRequestAnswer, type Me, type RequestTypeCode } from '@liwan/contracts'
import { z } from 'zod'
import { sessionCustomerCapabilities } from '../../app/utils/customerCapabilities'
import { readSessionMe } from './sessionMe'
import { tenantRequest } from './tenantRequest'
import { UI_LOCALE_HEADER, uiLocaleHeaders } from './uiLocale'

// The in-product feedback form: the browser talks to this Nuxt server only. The server adds the user's identity from the
// session and calls the vendor's Helpdesk intake with the key of the tenant it itself resolved, never one the request names.

export type FeedbackConfig = {
  feedbackIntakeUrl?: string
  feedbackIntakeKeysFile?: string
  /** The stack's forward proxy, the web tier's only way to the intake (deploy/stack/compose.yml); empty connects directly. */
  feedbackIntakeProxyUrl?: string
  customerCommercialTenantId?: string
  odooUrl?: string
}

const INTAKE_PATH = '/api/v1/integration/helpdesk/tickets'
const INTAKE_TIMEOUT_MS = 8000
const MAX_ANSWER_BYTES = 64 * 1024
/** The key a dedicated deployment without a configured tenant id is delivered under. */
const DEDICATED_KEY_NAME = 'default'
/** A key is visible ASCII with no space, so it can ride a header and never smuggle a line break into one. */
const KEY_SHAPE = /^[\x21-\x7e]+$/
const MAX_KEYS_FILE_BYTES = 1024 * 1024

/** The five fields a browser may send; any other field is dropped, identity and tenant included. */
const { type, subject, body, application, page, user } = HelpdeskRequestSchema.shape
/** A query or fragment can carry a token or a search term, so only the path of the page reaches the vendor. */
const pagePath = z.string().transform(value => value.split(/[?#]/, 1)[0]!).pipe(page)
export const FeedbackInputSchema = z.object({ type, subject, body, application, page: pagePath })
export type FeedbackInput = z.infer<typeof FeedbackInputSchema>
export type FeedbackUser = z.infer<typeof user>

function fail(statusCode: number, code: string, field?: string): never {
  throw createError({ statusCode, data: field ? { code, field } : { code } })
}

/** The intake origin, or null when none is set or it is not https (a loopback address may be plain http). */
function intakeBase(config: FeedbackConfig): URL | null {
  if (!config.feedbackIntakeUrl) return null
  let url: URL
  try { url = new URL(config.feedbackIntakeUrl) } catch { return null }
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) return null
  if (url.username || url.password) return null
  return url
}

let keysCache: { path: string; signature: string; keys: ReadonlyMap<string, string> } | null = null
let reportedKeysProblem: string | null = null

/** One warning per distinct reason until the file reads again; the reason only, never the path or the content. */
function reportKeysProblem(reason: string): void {
  if (reason !== reportedKeysProblem) console.warn(`[feedback] keys file unusable: ${reason}`)
  reportedKeysProblem = reason
}

/** The tenant keys the operator delivered as `{"<tenant id>": "<key>"}`; a missing, unreadable or malformed file holds none. */
function readKeys(path: string): ReadonlyMap<string, string> {
  try {
    const stat = statSync(path, { bigint: true })
    const signature = [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].join(':')
    if (keysCache && keysCache.path === path && keysCache.signature === signature) return keysCache.keys
    if (stat.size > MAX_KEYS_FILE_BYTES) throw Error('too_large')
    const parsed: unknown = JSON.parse(readFileSync(path, 'utf8'))
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw Error('not_an_object')
    const entries = Object.entries(parsed)
    const keys = new Map<string, string>()
    for (const [tenant, key] of entries) if (typeof key === 'string' && KEY_SHAPE.test(key)) keys.set(tenant, key)
    if (entries.length && !keys.size) throw Error('no_usable_key')
    keysCache = { path, signature, keys }
    reportedKeysProblem = null
    return keys
  } catch (cause) {
    keysCache = null
    reportKeysProblem(cause instanceof SyntaxError ? 'invalid_json' : (cause as NodeJS.ErrnoException).code ?? 'invalid_shape')
    return new Map()
  }
}

export function resetFeedbackKeysForTests() { keysCache = null; reportedKeysProblem = null }

export type FeedbackTarget = { url: URL; key: string; tenantId: string; tenantBound: boolean; proxyUrl?: string }

/** Where this request's feedback goes, or null when the intake is not set up for its tenant. The tenant is the server's own: the host binding in shared mode, the configured id (else `default`) in dedicated mode. */
export function feedbackTarget(event: H3Event, config: FeedbackConfig): FeedbackTarget | null {
  const url = intakeBase(config)
  if (!url || !config.feedbackIntakeKeysFile) return null
  const tenant = tenantRequest(event)
  const tenantId = tenant ? tenant.tenantId : (config.customerCommercialTenantId || DEDICATED_KEY_NAME)
  const key = readKeys(config.feedbackIntakeKeysFile).get(tenantId)
  if (!key) return null
  // The proxy tunnels TLS only; a plain-http loopback intake is reached directly.
  const proxyUrl = url.protocol === 'https:' ? config.feedbackIntakeProxyUrl || undefined : undefined
  return { url, key, tenantId, tenantBound: Boolean(tenant), proxyUrl }
}

/** Both routes need a session cookie; whether it is a valid one is the `/api/v1/me` read below. */
export function requireSessionCookie(event: H3Event): void {
  if (!getHeader(event, 'cookie')) fail(401, 'unauthorized')
}

/** The signed-in user, or 401 (the session is not valid), 403 (its demo expired) or 503 (it could not be checked). */
export async function feedbackSession(event: H3Event, config: FeedbackConfig, target: FeedbackTarget): Promise<Me> {
  const session = await readSessionMe(event, config.odooUrl ?? '', target.tenantBound)
  if (session.me) return session.me
  if (session.failure === 'demo_expired') fail(403, 'demo_expired')
  return session.failure === 'unauthorized' ? fail(401, 'unauthorized') : fail(503, 'unavailable')
}

/** Feedback is a SaaS feature: a customer-hosted (`non_saas`) install has no vendor to send it to (R8). */
export function feedbackAvailableTo(me: Me): boolean {
  return me.commercial?.mode !== 'non_saas'
}

export function parseFeedbackInput(raw: unknown): FeedbackInput {
  const parsed = FeedbackInputSchema.safeParse(raw)
  if (parsed.success) return parsed.data
  const field = parsed.error.issues[0]?.path[0]
  return fail(422, 'invalid', typeof field === 'string' ? field : undefined)
}

/** A plan change is for who may write the subscription (the root company's managers), a trial request for any account that
 * takes writes; feedback and problem reports are every signed-in user's. */
export function assertMayRequest(requestType: RequestTypeCode, me: Me): void {
  if (requestType === 'feedback' || requestType === 'issue') return
  const allowed = requestType === 'app_trial' ? !me.read_only : sessionCustomerCapabilities(me).includes('subscription.manage')
  if (!allowed) fail(403, 'forbidden')
}

/** The sender as the intake accepts it, from the session. An account without a usable address is asked to add one; a name
 * or login the contract's text rule refuses gives way to the next one, so it never blocks the account. */
export function feedbackIdentity(me: Me): FeedbackUser {
  const first = (schema: z.ZodType<string>, values: string[]) => values.find(value => schema.safeParse(value).success) ?? ''
  const email = first(user.shape.email, [me.email, me.login])
  // The message makes this a whole API error, so the browser keeps the code apart from any other 422.
  if (!email) throw createError({ statusCode: 422, data: { code: 'email_required', message: 'a valid email address is required' } })
  return { name: first(user.shape.name, [me.name, me.login, email]), email, login: first(user.shape.login, [me.login, email]) }
}

const RATE_WINDOW_MS = 10 * 60_000
const RATE_MAX = 5
const RATE_MAX_KEYS = 5000
const hits = new Map<string, number[]>()
const sending = new Set<string>()

/** One intake call at a time per user, inside the window below: the release for this send, or null when it is refused. */
export function claimFeedback(userKey: string): (() => void) | null {
  if (sending.has(userKey) || !allowFeedback(userKey)) return null
  sending.add(userKey)
  return () => { sending.delete(userKey) }
}

/** A sliding window per user: false once the user has sent five in ten minutes. */
export function allowFeedback(userKey: string, now = Date.now()): boolean {
  const recent = (hits.get(userKey) ?? []).filter(time => now - time < RATE_WINDOW_MS)
  hits.delete(userKey)
  if (recent.length >= RATE_MAX) { hits.set(userKey, recent); return false }
  hits.set(userKey, [...recent, now])
  if (hits.size > RATE_MAX_KEYS) {
    for (const [key, times] of hits) if (!times.some(time => now - time < RATE_WINDOW_MS)) hits.delete(key)
    // Still over: the oldest users go first (a Map keeps insertion order, and every hit re-inserts its user).
    for (const key of hits.keys()) { if (hits.size <= RATE_MAX_KEYS) break; hits.delete(key) }
  }
  return true
}

export function resetFeedbackRateForTests() { hits.clear(); sending.clear() }

function unavailable(reason: string): never {
  // The status or reason only: neither the intake's answer nor the key ever reaches a log or the browser.
  console.warn(`[feedback] intake refused: ${reason}`)
  return fail(502, 'feedback_unavailable')
}

type IntakeReply = { status: number; body: string }

async function boundedText(chunks: AsyncIterable<Uint8Array>): Promise<string> {
  const held: Uint8Array[] = []
  let bytes = 0
  for await (const chunk of chunks) {
    bytes += chunk.byteLength
    if (bytes > MAX_ANSWER_BYTES) throw Error('answer_too_large')
    held.push(chunk)
  }
  return Buffer.concat(held).toString('utf8')
}

async function postDirect(url: URL, headers: Record<string, string>, payload: string): Promise<IntakeReply> {
  const response = await fetch(url, { method: 'POST', headers, body: payload, redirect: 'error', signal: AbortSignal.timeout(INTAKE_TIMEOUT_MS) })
  // A Node web stream iterates; the DOM type of `body` does not say so.
  return { status: response.status, body: response.body ? await boundedText(response.body as unknown as AsyncIterable<Uint8Array>) : '' }
}

/** A CONNECT tunnel through the allow-listed forward proxy, so TLS stays end to end with the intake. `node:https` follows
 * no redirect. */
function postThroughProxy(url: URL, proxyUrl: string, headers: Record<string, string>, payload: string): Promise<IntakeReply> {
  // `proxyEnv` (Node 24.5+, apps/web/Dockerfile) is not in the installed Node type definitions.
  const options: AgentOptions & { proxyEnv: { HTTPS_PROXY: string } } = { proxyEnv: { HTTPS_PROXY: proxyUrl } }
  const agent = new Agent(options)
  let deadline: ReturnType<typeof setTimeout> | undefined
  return new Promise<IntakeReply>((resolve, reject) => {
    // `timeout` bounds the CONNECT exchange, which destroying the request does not reach; the timer bounds the whole attempt.
    const request = httpsRequest(url, { method: 'POST', agent, headers: { ...headers, 'Content-Length': String(Buffer.byteLength(payload)) }, timeout: INTAKE_TIMEOUT_MS }, (response) => {
      boundedText(response).then(body => resolve({ status: response.statusCode ?? 0, body }), reject)
    })
    request.on('error', reject)
    deadline = setTimeout(() => {
      reject(Object.assign(new Error('intake deadline'), { name: 'TimeoutError' }))
      request.destroy()
    }, INTAKE_TIMEOUT_MS)
    request.end(payload)
  }).finally(() => {
    clearTimeout(deadline)
    agent.destroy()
  })
}

function parsedJson(text: string): unknown {
  try { return JSON.parse(text) } catch { return null }
}

/** One attempt at the intake with the user's identity from the session; every failure is the same 502. */
export async function sendFeedback(event: H3Event, target: FeedbackTarget, input: FeedbackInput, sender: FeedbackUser): Promise<HelpdeskRequestAnswer> {
  const request = HelpdeskRequestSchema.safeParse({ ...input, user: sender })
  if (!request.success) return unavailable('identity')
  const url = new URL(INTAKE_PATH, target.url)
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json', Authorization: `Bearer ${target.key}`, 'Accept-Language': uiLocaleHeaders(event)[UI_LOCALE_HEADER]! }
  const payload = JSON.stringify(request.data)
  let reply: IntakeReply
  try {
    reply = target.proxyUrl ? await postThroughProxy(url, target.proxyUrl, headers, payload) : await postDirect(url, headers, payload)
  } catch (cause) {
    return unavailable((cause as Error)?.name === 'TimeoutError' ? 'timeout' : 'unreachable')
  }
  if (reply.status !== 201) return unavailable(`http ${reply.status}`)
  const answer = HelpdeskRequestAnswerSchema.safeParse(parsedJson(reply.body))
  return answer.success ? answer.data : unavailable('invalid answer')
}
