import http from 'node:http'
import https from 'node:https'
import { createHash } from 'node:crypto'
import { createError, getHeader, setResponseHeader, type H3Event } from 'h3'
import { createKeyedBudget } from './apiSessionBudget'
import { createFairQueue, hasObservableOutput, readBoundedInteger } from './bufferAdmission.mjs'
import { CLIENT_ADDRESS_HEADER, clientAddressKey } from './clientAddress'
import { tenantUpstreamHeaders } from './tenantRequest'
import { admissionTenant } from './tenantTransport'
import { UPSTREAM_TIMEOUT } from './upstreamDeadlines'

// Session IDs are opaque, not proof of authentication. Validate unknown IDs with a
// fixed, body-free identity request in a separate bounded lane. Forged slow uploads
// must never enter the application-work queue. This is admission only: Odoo still
// authenticates and authorizes every forwarded operation, including cached IDs.
const verified = new Map<string, number>()
const pending = new Map<string, { check: Promise<void>, consumers: number }>()
// Odoo refuses the session of a suspended tenant and of an expired demo with one of these codes and ends that session;
// the browser must see the reason, not the generic session_required that every later probe returns.
const NAMED_REFUSALS = { tenant_suspended: 'This tenant is suspended.', demo_expired: 'This demo workspace has expired.' } as const
type NamedRefusal = keyof typeof NAMED_REFUSALS
// Sessions the upstream definitively rejected. A forged-cookie flood costs one probe per
// key per window instead of one per request. Unavailable outcomes are never recorded. A named refusal
// is kept for the window, so requests racing the first refusal still name it.
const rejected = new Map<string, { until: number, code?: NamedRefusal }>()
// The cache only spares a probe: it stores no identity and grants nothing, because every admitted request
// is forwarded with the caller's own cookie and Odoo authenticates it again. Its size and lifetime, and the
// number of probes at once, are sized per deployment; unset variables keep these defaults.
// The UI polls every 30 s (notifications, counts). The default lifetime outlives one polling interval with a margin for
// timer drift, so a steadily polling session is probed at most once per lifetime instead of on every poll.
const MAX_VERIFIED = readBoundedInteger(process.env, { name: 'NUXT_SESSION_CHECK_CACHE_SIZE', fallback: 4_096, min: 64, max: 65_536 })
const MAX_REJECTED = 128
// Only a session that passed verification is charged, so a forged cookie never creates an entry. The key can only raise the
// budget, for test stacks that run without an edge; a deployment leaves it unset.
const DEFAULT_BUDGET_PER_MINUTE = 300
const BUDGET_PER_MINUTE = readBoundedInteger(process.env, { name: 'NUXT_SESSION_BUDGET_PER_MINUTE', fallback: DEFAULT_BUDGET_PER_MINUTE, min: DEFAULT_BUDGET_PER_MINUTE, max: 60_000 })
if (BUDGET_PER_MINUTE !== DEFAULT_BUDGET_PER_MINUTE) console.warn(`[session-admission] per-session request budget raised to ${BUDGET_PER_MINUTE} a minute (default ${DEFAULT_BUDGET_PER_MINUTE})`)
const budget = createKeyedBudget({ capacity: BUDGET_PER_MINUTE, refillPerSecond: BUDGET_PER_MINUTE / 60, maxKeys: MAX_VERIFIED })
// A probe costs Odoo a request before anything proves the caller signed in: a sealed cookie passes the guard for up to eight
// hours without use and seven days with it (24 hours on a demo) after its session ended, and the dedicated edge passes any value. So probes are charged to the client
// address, whatever cookies, tenants or paths it presents. An office behind one address re-checks each session once per TTL: the refill carries about 135 sessions, the burst a web restart.
const checkBudget = createKeyedBudget({ capacity: 60, refillPerSecond: 3, maxKeys: 4_096 })
const BUDGET_RETRY_SECONDS = 1
const TTL_MS = readBoundedInteger(process.env, { name: 'NUXT_SESSION_CHECK_TTL_MS', fallback: 45_000, min: 1_000, max: 60_000 })
const REJECTED_TTL_MS = 5_000
// The default assumes two Odoo HTTP workers: one stays available for verified application
// work even while an unknown session probe stalls. Raise it only below the worker count.
const MAX_CHECKS = readBoundedInteger(process.env, { name: 'NUXT_SESSION_CHECK_CONCURRENCY', fallback: 1, min: 1, max: 16 })
// Cold Odoo workers load the tenant registry on their first request (~2s for the full addon
// set, longer under load on a first sign-in), so the probe budget equals the ordinary upstream
// deadline: a stalled probe cannot hold the lane longer than any other upstream call.
const PROBE_TIMEOUT_MS = readBoundedInteger(process.env, { name: 'NUXT_SESSION_CHECK_TIMEOUT_MS', fallback: UPSTREAM_TIMEOUT, min: 1_000, max: 15_000 })
// Probes beyond the lane wait in a bounded queue instead of failing at once. The places are shared between client
// addresses, so one address's flood cannot starve another's honest re-validations.
const MAX_WAITERS = 96
const WAIT_MS = PROBE_TIMEOUT_MS
// Requests that may await one shared probe, the first included. Each holds a socket and a
// partially buffered upload, so the coalesced probe window must not retain an unbounded number.
const MAX_CONSUMERS_PER_PROBE = 16
const lane = createFairQueue(MAX_CHECKS, MAX_WAITERS)
const unavailable = () => createError({ statusCode: 503, data: { code: 'session_validation_unavailable', message: 'Session validation is temporarily unavailable.' } })
const required = () => createError({ statusCode: 401, data: { code: 'session_required', message: 'A valid session is required.' } })
const refused = (code: NamedRefusal) => createError({ statusCode: 403, data: { code, message: NAMED_REFUSALS[code] } })
const busy = () => createError({ statusCode: 429, data: { code: 'session_admission_busy', message: 'Session validation is busy. Try again shortly.' } })
const overBudget = (event: H3Event) => {
  setResponseHeader(event, 'retry-after', BUDGET_RETRY_SECONDS)
  return createError({ statusCode: 429, data: { code: 'rate_limited', message: 'Too many requests. Try again shortly.' } })
}

function remember<T>(cache: Map<string, T>, max: number, key: string, value: T) {
  if (cache.size >= max) cache.delete(cache.keys().next().value!)
  cache.set(key, value)
}

/** Waits for a place in the probe lane and returns the function that gives it back. */
function acquireLane(laneKey: string): Promise<() => void> {
  return new Promise((resolve, reject) => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const place = lane.acquire(laneKey, {
      granted: (release) => { clearTimeout(timer); resolve(release) },
      refused: () => { clearTimeout(timer); reject(busy()) },
    })
    if (place.status === 'granted') { resolve(place.release); return }
    if (place.status === 'refused') { reject(busy()); return }
    const leaveQueue = place.cancel
    timer = setTimeout(() => { leaveQueue(); reject(busy()) }, WAIT_MS)
  })
}

// Reads a 403 body (bounded) and reports the named refusal it carries, or false for any other.
function readRefusal(response: http.IncomingMessage): Promise<NamedRefusal | false> {
  return new Promise((resolve) => {
    const chunks: Buffer[] = []
    let bytes = 0
    response.on('data', (chunk) => {
      bytes += chunk.length
      if (bytes > 4 * 1024) { response.destroy(); resolve(false) } else chunks.push(Buffer.from(chunk))
    })
    response.on('error', () => resolve(false))
    response.on('end', () => {
      try {
        const code = JSON.parse(Buffer.concat(chunks).toString())?.code
        resolve(Object.hasOwn(NAMED_REFUSALS, code) ? code as NamedRefusal : false)
      } catch { resolve(false) }
    })
  })
}

// The two values this cookie holds: an Odoo session id, or on a shared deployment the envelope the guard sealed around one.
// Odoo's ids are 84 characters of URL-safe base64 (`_base64_urlsafe_re` in odoo/http.py); `sessionCodec` in
// deploy/shared/guard.mjs seals up to 256 of that alphabet and opens only `payload.signature` of it.
const SESSION_ID = /^[\w-]{1,256}$/
const SEALED_SESSION = /^[\w-]+\.[\w-]+$/
const ENVELOPE_VERSION = 2
const ENVELOPE_FIELDS = 7
const MAX_SESSION_LENGTH = 1024

/** The request's session, only when every parser behind this one reads the same: a single pair, spelled plainly. The raw
 * header is forwarded, and Odoo's parser unquotes and unescapes values, strips Unicode spaces around names and takes the
 * first of two pairs, so any other spelling could name one session here and another there. */
function readSession(event: H3Event): string | undefined {
  const pairs = (getHeader(event, 'cookie') ?? '').split(';').map(pair => pair.trim())
    .filter(pair => pair.split('=')[0]!.replace(/[^\w-]/g, '') === 'session_id')
  const value = pairs.length === 1 && pairs[0]!.startsWith('session_id=') ? pairs[0]!.slice('session_id='.length) : ''
  return value.length <= MAX_SESSION_LENGTH && (SESSION_ID.test(value) || SEALED_SESSION.test(value)) ? value : undefined
}

/** The Odoo session id a cookie value names, or undefined for a value this deployment does not issue. The guard of a shared
 * deployment seals a new envelope whenever Odoo sets the cookie again and when it renews a session in use, so the envelope's text does not identify the session.
 * The signature is not checked here: the guard in front of this server opened this exact text on this same request, or
 * refused the request. No hop opens an envelope outside a shared deployment, so there the id inside one would only be the
 * caller's claim and could borrow another session's verified entry: only a raw id counts. The mode is the
 * deployment's own setting, the one `tenantRequest` builds the binding from. */
function sessionId(session: string): string | undefined {
  if (!SEALED_SESSION.test(session)) return session
  if (process.env.LIWAN_TENANCY_MODE !== 'shared') return undefined
  try {
    const fields: unknown = JSON.parse(Buffer.from(session.split('.')[0]!, 'base64url').toString())
    if (!Array.isArray(fields) || fields.length !== ENVELOPE_FIELDS || fields[0] !== ENVELOPE_VERSION) return undefined
    const id: unknown = fields[6]
    return typeof id === 'string' && SESSION_ID.test(id) ? id : undefined
  } catch { return undefined }
}

const digest = (parts: unknown[]) => createHash('sha256').update(JSON.stringify(parts)).digest('hex')

/** Who a session check is for: the key of its share of the lane, and `pay`, which takes one check from the client's budget.
 * The address counts only when a trusted hop attests it: the guard, whose token the binding proves, or a dedicated edge the
 * operator declared; otherwise a caller could name a new one each time. Without an attested address nothing tells the clients
 * of a tenant apart, and one shared budget would let any of them lock out the rest: the check is then unbudgeted and shares
 * the lane as its tenant. That is the case behind an edge that does not send the address yet, and in a dedicated deployment
 * without a release boundary, where page rendering sends its own calls with the cookie alone. A caller of a shared deployment
 * cannot bring it about, because the edge writes the address on every request. */
function checkClient(event: H3Event, binding: Record<string, string>): { laneKey: string, pay: () => boolean } {
  const attested = 'x-liwan-proxy-token' in binding || useRuntimeConfig(event).authProxyClientIpHeader === CLIENT_ADDRESS_HEADER
  const address = attested ? clientAddressKey(getHeader(event, CLIENT_ADDRESS_HEADER)) : undefined
  if (!address) return { laneKey: `tenant:${admissionTenant(event)}`, pay: () => true }
  return { laneKey: address, pay: () => checkBudget.charge(address) }
}

// These may change while the session stays the same, so they name no other check.
const UNKEYED_BINDING = new Set([CLIENT_ADDRESS_HEADER, 'x-liwan-release-admission'])

/** Admits a request of a verified session and charges it once to that session's budget. A refusal
 * comes before the caller takes any body or response credit. A call made inside this process (server
 * rendering) never passed the edge, so its session is not charged; a check it starts is charged like any other. */
export async function requireApiSession(event: H3Event, upstream: string, binding: Record<string, string>, identityHeaders?: Record<string, string>): Promise<Response | undefined> {
  const session = readSession(event)
  const id = session && sessionId(session)
  if (!id) throw required()
  // The boundary accepts any letter case of a host; one spelling keeps a session to one cache entry and one budget.
  const host = binding.host?.toLowerCase()
  // The tenant host is the only binding field in this key: the client address, the tenant revision and the release may
  // change while the session stays the same, and must not hand it a fresh budget.
  const budgetKey = hasObservableOutput(event.node.res) ? digest([upstream, host ?? '', id]) : undefined
  // A drained session must not cost Odoo a probe per request.
  if (budgetKey && budget.isEmpty(budgetKey)) throw overBudget(event)
  const identityBinding = Object.fromEntries(Object.entries({ ...binding, host }).filter(([name]) => !UNKEYED_BINDING.has(name)))
  const identity = await verifySession(event, { key: digest([upstream, identityBinding, id]), session, upstream, binding, identityHeaders })
  if (budgetKey && !budget.charge(budgetKey)) throw overBudget(event)
  return identity
}

// One request is one admission, however often it asks and however long it lives: a run that outlives the TTL is not checked again.
const admissions = new WeakMap<H3Event, Promise<void>>()

/** Admits a request of the web server's own routes that ask Odoo about its session, from the same cache and budgets as the
 * `/api/v1` proxy. It answers nothing about the caller: the route still asks Odoo itself, and a refusal is thrown as it is. */
export function requireRequestSession(event: H3Event): Promise<void> {
  const known = admissions.get(event)
  if (known) return known
  const admission = admitRequest(event)
  admissions.set(event, admission)
  return admission
}

async function admitRequest(event: H3Event): Promise<void> {
  await requireApiSession(event, useRuntimeConfig(event).odooUrl, tenantUpstreamHeaders(event))
}

type SessionCheck = { key: string, session: string, upstream: string, binding: Record<string, string>, identityHeaders?: Record<string, string> }

/** Only the request that owns a cold probe may consume its identity response. Coalesced
 * callers share admission, never application data; the TTL stores no identity or capabilities. */
async function verifySession(event: H3Event, { key, session, upstream, binding, identityHeaders }: SessionCheck): Promise<Response | undefined> {
  let identity: Response | undefined
  if ((verified.get(key) ?? 0) > Date.now()) return
  verified.delete(key)
  const refusal = rejected.get(key)
  if (refusal && refusal.until > Date.now()) throw refusal.code ? refused(refusal.code) : required()
  rejected.delete(key)
  const existing = pending.get(key)
  if (existing) {
    if (existing.consumers >= MAX_CONSUMERS_PER_PROBE) throw busy()
    existing.consumers++
    try { await existing.check } finally { existing.consumers-- }
    return
  }
  // Paid by the request that starts the probe, before it takes a place in the queue or leaves an entry.
  const client = checkClient(event, binding)
  if (!client.pay()) throw overBudget(event)
  // Registered before waiting for the lane, so identical keys share this one probe and
  // reuse its verified or rejected result instead of probing again.
  const check = (async () => {
    const releaseLane = await acquireLane(client.laneKey)
    try {
      const target = new URL('/api/v1/me', upstream)
      if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password) throw required()
      // A coalesced probe has its own short deadline, independent of whichever
      // browser request arrived first. Canceling one consumer must not fail others.
      const probe = () => new Promise<boolean | 'unavailable' | 'timeout' | NamedRefusal>((resolve) => {
        let settled = false
        const finish = (value: boolean | 'unavailable' | 'timeout' | NamedRefusal) => {
          if (settled) return
          settled = true
          clearTimeout(timer)
          resolve(value)
        }
        const request = (target.protocol === 'https:' ? https : http).request(target, {
          method: 'GET', agent: false,
          headers: { ...identityHeaders, ...binding, cookie: identityHeaders?.cookie ?? `session_id=${session}`, accept: 'application/json', 'accept-encoding': 'identity', connection: 'close' },
        }, response => {
          if (response.statusCode === 403) { readRefusal(response).then(finish); return }
          if (response.statusCode !== 200) { response.destroy(); finish(response.statusCode === 401 ? false : 'unavailable'); return }
          let bytes = 0
          const chunks: Buffer[] = []
          response.on('data', chunk => {
            bytes += chunk.length
            if (bytes > 64 * 1024) { response.destroy(); finish('unavailable') } else chunks.push(Buffer.from(chunk))
          })
          response.on('error', () => finish('unavailable'))
          response.on('end', () => {
            try {
              const me = JSON.parse(Buffer.concat(chunks).toString())
              const valid = Number.isSafeInteger(me?.id) && me.id > 0 && Number.isSafeInteger(me?.company?.id) && me.company.id > 0
              if (valid && identityHeaders) {
                const headers = new Headers()
                const hop = new Set(['connection', 'keep-alive', 'transfer-encoding', 'upgrade', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', ...(response.headers.connection ?? '').toLowerCase().split(',').map(name => name.trim())])
                for (const [name, value] of Object.entries(response.headers)) {
                  if (hop.has(name) || value === undefined) continue
                  for (const item of Array.isArray(value) ? value : [value]) headers.append(name, item)
                }
                identity = new Response(Buffer.concat(chunks), { status: 200, headers })
              }
              finish(valid)
            } catch { finish('unavailable') }
          })
        })
        const cancel = () => { request.destroy(); finish('timeout') }
        const timer = setTimeout(cancel, PROBE_TIMEOUT_MS)
        request.on('error', () => finish('unavailable'))
        request.end()
      })
      // One quick upstream failure (a 5xx, a reset) must not fail a valid session: the probe is repeated once. A timeout is not
      // repeated, because the lane is held for the whole wait and queued probes would expire behind it. The repeat is a probe
      // like the first, so the client pays for it too.
      let valid = await probe()
      if (valid === 'unavailable' && client.pay()) valid = await probe()
      if (valid === 'unavailable' || valid === 'timeout') {
        // Names the outcome only: the cookie and identity never reach the log.
        console.warn(`[session-admission] validation unavailable: ${valid === 'timeout' ? `timeout after ${PROBE_TIMEOUT_MS}ms` : 'upstream failure'}`)
        throw unavailable()
      }
      if (valid !== true) {
        const code = valid || undefined
        remember(rejected, MAX_REJECTED, key, { until: Date.now() + REJECTED_TTL_MS, code })
        throw code ? refused(code) : required()
      }
      remember(verified, MAX_VERIFIED, key, Date.now() + TTL_MS)
    } finally { releaseLane() }
  })()
  const entry = { check, consumers: 1 }
  pending.set(key, entry)
  try { await check; return identity } finally { pending.delete(key) }
}
