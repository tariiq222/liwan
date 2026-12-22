import { readFileSync, statSync } from 'node:fs'
import type { H3Event } from 'h3'
import { createError, getHeader } from 'h3'
import { HelpdeskRequestAnswerSchema, HelpdeskRequestSchema, type HelpdeskRequestAnswer, type Me } from '@liwan/contracts'
import { z } from 'zod'
import { readSessionMe } from './sessionMe'
import { tenantRequest } from './tenantRequest'
import { UI_LOCALE_HEADER, uiLocaleHeaders } from './uiLocale'

// The in-product feedback form: the browser talks to this Nuxt server only. The server adds the user's identity from the
// session and calls the vendor's Helpdesk intake with the key of the tenant it itself resolved, never one the request names.

export type FeedbackConfig = {
  feedbackIntakeUrl?: string
  feedbackIntakeKeysFile?: string
  customerCommercialTenantId?: string
  odooUrl?: string
}

const INTAKE_PATH = '/api/v1/integration/helpdesk/tickets'
const INTAKE_TIMEOUT_MS = 8000
/** The key a dedicated deployment without a configured tenant id is delivered under. */
const DEDICATED_KEY_NAME = 'default'
/** A key is visible ASCII with no space, so it can ride a header and never smuggle a line break into one. */
const KEY_SHAPE = /^[\x21-\x7e]+$/
const MAX_KEYS_FILE_BYTES = 1024 * 1024

/** The five fields a browser may send; any other field is dropped, identity and tenant included. */
const { type, subject, body, application, page } = HelpdeskRequestSchema.shape
export const FeedbackInputSchema = z.object({ type, subject, body, application, page })
export type FeedbackInput = z.infer<typeof FeedbackInputSchema>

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

let keysCache: { path: string; mtimeMs: number; size: number; keys: ReadonlyMap<string, string> } | null = null

/** The tenant keys the operator delivered as `{"<tenant id>": "<key>"}`; a missing, unreadable or malformed file holds none. */
function readKeys(path: string): ReadonlyMap<string, string> {
  try {
    const stat = statSync(path)
    if (keysCache && keysCache.path === path && keysCache.mtimeMs === stat.mtimeMs && keysCache.size === stat.size) return keysCache.keys
    if (stat.size > MAX_KEYS_FILE_BYTES) throw Error('too_large')
    const parsed: unknown = JSON.parse(readFileSync(path, 'utf8'))
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw Error('not_an_object')
    const keys = new Map<string, string>()
    for (const [tenant, key] of Object.entries(parsed)) if (typeof key === 'string' && KEY_SHAPE.test(key)) keys.set(tenant, key)
    keysCache = { path, mtimeMs: stat.mtimeMs, size: stat.size, keys }
    return keys
  } catch {
    keysCache = null
    return new Map()
  }
}

export function resetFeedbackKeysForTests() { keysCache = null }

export type FeedbackTarget = { url: URL; key: string; tenantId: string; tenantBound: boolean }

/** Where this request's feedback goes, or null when the intake is not set up for its tenant. The tenant is the server's own: the host binding in shared mode, the configured id (else `default`) in dedicated mode. */
export function feedbackTarget(event: H3Event, config: FeedbackConfig): FeedbackTarget | null {
  const url = intakeBase(config)
  if (!url || !config.feedbackIntakeKeysFile) return null
  const tenant = tenantRequest(event)
  const tenantId = tenant ? tenant.tenantId : (config.customerCommercialTenantId || DEDICATED_KEY_NAME)
  const key = readKeys(config.feedbackIntakeKeysFile).get(tenantId)
  return key ? { url, key, tenantId, tenantBound: Boolean(tenant) } : null
}

/** Both routes need a session cookie; whether it is a valid one is the `/api/v1/me` read below. */
export function requireSessionCookie(event: H3Event): void {
  if (!getHeader(event, 'cookie')) fail(401, 'unauthorized')
}

/** The signed-in user, or 401 (the session is not valid) or 503 (it could not be checked). */
export async function feedbackSession(event: H3Event, config: FeedbackConfig, target: FeedbackTarget): Promise<Me> {
  const session = await readSessionMe(event, config.odooUrl ?? '', target.tenantBound)
  if (session.me) return session.me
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

const RATE_WINDOW_MS = 10 * 60_000
const RATE_MAX = 5
const RATE_MAX_KEYS = 5000
const hits = new Map<string, number[]>()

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

export function resetFeedbackRateForTests() { hits.clear() }

function unavailable(reason: string): never {
  // The status or reason only: neither the intake's answer nor the key ever reaches a log or the browser.
  console.warn(`[feedback] intake refused: ${reason}`)
  return fail(502, 'feedback_unavailable')
}

/** One attempt at the intake with the user's identity from the session; every failure is the same 502. */
export async function sendFeedback(event: H3Event, target: FeedbackTarget, input: FeedbackInput, me: Me): Promise<HelpdeskRequestAnswer> {
  const request = HelpdeskRequestSchema.safeParse({ ...input, user: { name: me.name.trim() || me.login, email: me.email, login: me.login } })
  if (!request.success) return unavailable('identity')
  let response: Response
  try {
    response = await fetch(new URL(INTAKE_PATH, target.url), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', Authorization: `Bearer ${target.key}`, 'Accept-Language': uiLocaleHeaders(event)[UI_LOCALE_HEADER]! },
      body: JSON.stringify(request.data),
      redirect: 'error',
      signal: AbortSignal.timeout(INTAKE_TIMEOUT_MS),
    })
  } catch (cause) {
    return unavailable((cause as Error)?.name === 'TimeoutError' ? 'timeout' : 'unreachable')
  }
  if (response.status !== 201) return unavailable(`http ${response.status}`)
  const answer = HelpdeskRequestAnswerSchema.safeParse(await response.json().catch(() => null))
  return answer.success ? answer.data : unavailable('invalid answer')
}
