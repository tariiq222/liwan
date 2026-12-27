import { ServerResponse } from 'node:http'

/** Reads an optional integer setting. Unset or empty means `fallback`; any other value outside
 * `min..max`, or not a plain integer, stops the process at start instead of being ignored.
 * @param {Record<string, string | undefined>} env
 * @param {{ name: string, fallback: number, min: number, max: number }} setting
 * @returns {number}
 */
export function readBoundedInteger(env, { name, fallback, min, max }) {
  const raw = env[name]?.trim()
  if (!raw) return fallback
  const value = /^\d+$/.test(raw) ? Number(raw) : NaN
  if (!(value >= min && value <= max)) throw new RangeError(`${name} must be an integer from ${min} to ${max}; received "${raw}".`)
  return value
}

/**
 * Operator memory budget of this process, independent of tenant count. The defaults assume a
 * dedicated tenant with two Odoo workers; a shared deployment takes `session` from
 * `deploy/odoo_sizing.py` (rendered into `sizing.env` as NUXT_ODOO_POOL_SESSION_ACTIVE and
 * NUXT_ODOO_POOL_SESSION_QUEUED by `deploy/stack/render.py`, which refuses hand-set pool keys),
 * while the other five pools keep these defaults.
 * Unauthenticated traffic (login, MFA, branding) has its own small pool so it can never
 * consume the credits that verified sessions depend on. Allowlisted heavy routes (reports,
 * payroll, PDFs) hold credits far longer, so they get a third small pool for the same reason.
 * The invited requester's booking-link routes get a fourth: they are the one public surface a
 * visitor can reach on a page that retries, so they must not starve sign-in.
 * The integration-key namespace (other servers, publishable-key pages) gets its own (`integration`), so a burst of machine calls
 * can never queue behind or ahead of public pages and sign-in.
 * The customer's public quotation PDF is the one heavy route an anonymous visitor reaches: it gets a fifth pool (`pdf`),
 * smaller than the staff heavy pool, so a flood of anonymous renders can never take a credit a staff report needs.
 */
const DEFAULT_POOL_LIMITS = {
  session: { active: 4, queued: 64 },
  public: { active: 2, queued: 16 },
  booking: { active: 2, queued: 16 },
  integration: { active: 2, queued: 16 },
  heavy: { active: 2, queued: 8 },
  pdf: { active: 1, queued: 4 },
}
const ACTIVE_BOUNDS = { min: 1, max: 256 }
const QUEUED_BOUNDS = { min: 0, max: 4096 }

/** @param {Record<string, string | undefined>} env
 * @returns {typeof DEFAULT_POOL_LIMITS} */
export function readPoolLimits(env) {
  /** @param {keyof typeof DEFAULT_POOL_LIMITS} pool */
  const limits = (pool) => {
    const prefix = `NUXT_ODOO_POOL_${pool.toUpperCase()}`
    return {
      active: readBoundedInteger(env, { name: `${prefix}_ACTIVE`, fallback: DEFAULT_POOL_LIMITS[pool].active, ...ACTIVE_BOUNDS }),
      queued: readBoundedInteger(env, { name: `${prefix}_QUEUED`, fallback: DEFAULT_POOL_LIMITS[pool].queued, ...QUEUED_BOUNDS }),
    }
  }
  return { session: limits('session'), public: limits('public'), booking: limits('booking'), integration: limits('integration'), heavy: limits('heavy'), pdf: limits('pdf') }
}

export const POOL_LIMITS = readPoolLimits(process.env)
/** Credits that can be held at once by heavy work; it bounds how many heavy requests can run or wait for a gate. */
export const HEAVY_CREDITS = POOL_LIMITS.heavy.active

/** The admission lane of every request that has no tenant of its own: a dedicated deployment serves one tenant, and the
 * shared public host and the heavy write gate are single process-wide lanes. It starts with a character no registry tenant
 * id can start with, so it can never coincide with a real tenant. */
export const UNSCOPED_TENANT = '#unscoped'

/** @typedef {{ granted: (release: () => void) => void, refused: () => void }} FairWaiter
 * `granted` receives the one-shot function that gives the place back; `refused` runs when a queued waiter loses its place to a
 * fairer newcomer (the waiter has already left the queue).
 * @typedef {{ status: 'granted', release: () => void } | { status: 'queued', cancel: () => void } | { status: 'refused' }} FairAcquisition */

/**
 * The one fair-queue algorithm of the BFF: a bounded admission count that shares its places between tenants.
 * A tenant may hold every place while no one else waits. A released place goes to the waiting tenant that holds the
 * fewest places (ties: the tenant served least recently, then the longest-waiting request). So a tenant that already holds
 * its share or more of the places (an even split among the waiting tenants) never gets the next place while another tenant
 * is waiting: with one place that is strict alternation, with several places tenants holding fewer places are served first,
 * more than once in a row if need be. A full queue refuses a newcomer, unless a tenant holds more than one queue place
 * beyond the newcomer's own: then that tenant's newest waiter is refused instead. Within one tenant the order is FIFO. An
 * `urgent` waiter (one that already holds another scarce resource the rest of the system waits on) is served before any
 * other waiter. A released place is handed directly to the next waiter, so the count never drifts; a cancelled or refused
 * waiter has left the queue first.
 * The tenant keys must be ids the server resolved, never a client value (the session-check lane keys on the client address
 * the trusted hop attests instead); an entry exists only while its tenant holds a place or waits, so the bookkeeping never
 * outgrows `limit + maxQueued` tenants. A tenant that starts waiting without an entry, new or returning, ranks as if served
 * just before the latest grant: ahead of the tenant that grant went to, behind every tenant served earlier. So arrivals cannot
 * keep overtaking a waiter: once it holds no place, at most one grant goes before it to each tenant that was active by the
 * first grant after it started waiting.
 * @param {number} limit places that may be held at once
 * @param {number} maxQueued waiters that may wait for a place
 */
export function createFairQueue(limit, maxQueued) {
  let inFlight = 0
  let queued = 0
  let arrivals = 0
  let grants = 0
  /** @type {Map<string, number>} */
  const held = new Map()
  /** When each active tenant was last served, counted in grants, so a smaller one was served longer ago.
   * @type {Map<string, number>} */
  const lastServed = new Map()
  /** @typedef {{ order: number, urgent: boolean, waiter: FairWaiter }} Entry */
  /** @type {Map<string, Entry[]>} */
  const waiting = new Map()

  /** @param {string} tenant */
  const take = tenant => { held.set(tenant, (held.get(tenant) ?? 0) + 1); lastServed.set(tenant, ++grants) }
  /** @param {string} tenant */
  const forgetIfGone = tenant => { if (!held.has(tenant) && !waiting.has(tenant)) lastServed.delete(tenant) }
  /** @param {string} tenant */
  const drop = tenant => {
    const remaining = (held.get(tenant) ?? 0) - 1
    if (remaining > 0) held.set(tenant, remaining); else held.delete(tenant)
    forgetIfGone(tenant)
  }
  /** @param {string} tenant
   * @param {Entry} entry
   * @returns {boolean} whether the entry was still queued */
  function unqueue(tenant, entry) {
    const line = waiting.get(tenant)
    const index = line ? line.indexOf(entry) : -1
    if (!line || index < 0) return false
    line.splice(index, 1)
    if (!line.length) waiting.delete(tenant)
    forgetIfGone(tenant)
    queued--
    return true
  }
  /** Whether the first waiting tenant is served before the second.
   * @param {{ tenant: string, entry: Entry }} a
   * @param {{ tenant: string, entry: Entry }} b */
  function precedes(a, b) {
    const slots = (held.get(a.tenant) ?? 0) - (held.get(b.tenant) ?? 0)
    if (slots) return slots < 0
    const served = (lastServed.get(a.tenant) ?? 0) - (lastServed.get(b.tenant) ?? 0)
    return served ? served < 0 : a.entry.order < b.entry.order
  }
  /** The waiter that takes the next free place: an urgent one, else the head of the tenant furthest below its fair share.
   * @returns {{ tenant: string, entry: Entry } | undefined} */
  function next() {
    /** @type {{ tenant: string, entry: Entry } | undefined} */
    let chosen
    for (const [tenant, line] of waiting) {
      const urgent = line.find(entry => entry.urgent)
      if (urgent) return { tenant, entry: urgent }
      const head = line[0]
      if (!head) continue
      const candidate = { tenant, entry: head }
      if (!chosen || precedes(candidate, chosen)) chosen = candidate
    }
    return chosen
  }
  /** Frees one queue place for `tenant` by refusing the newest non-urgent waiter of the tenant holding the most places.
   * An urgent waiter is never the victim; when the longest queue holds none, the newcomer is refused instead.
   * @param {string} tenant */
  function makeRoom(tenant) {
    /** @type {{ tenant: string, line: Entry[] } | undefined} */
    let longest
    for (const [owner, line] of waiting) if (!longest || line.length > longest.line.length) longest = { tenant: owner, line }
    if (!longest || longest.line.length <= (waiting.get(tenant)?.length ?? 0) + 1) return false
    const victim = longest.line.findLast(entry => !entry.urgent)
    if (!victim) return false
    unqueue(longest.tenant, victim)
    victim.waiter.refused()
    return true
  }
  /** @param {string} tenant */
  function releaser(tenant) {
    let released = false
    return () => {
      if (released) return
      released = true
      drop(tenant)
      const chosen = next()
      if (!chosen) { inFlight--; return }
      unqueue(chosen.tenant, chosen.entry)
      take(chosen.tenant)
      chosen.entry.waiter.granted(releaser(chosen.tenant))
    }
  }
  /** @param {string} tenant
   * @param {FairWaiter} waiter
   * @param {boolean} [urgent]
   * @returns {FairAcquisition} */
  function acquire(tenant, waiter, urgent = false) {
    if (inFlight < limit) { inFlight++; take(tenant); return { status: 'granted', release: releaser(tenant) } }
    if (queued >= maxQueued && !makeRoom(tenant)) return { status: 'refused' }
    /** @type {Entry} */
    const entry = { order: arrivals++, urgent, waiter }
    const line = waiting.get(tenant)
    if (line) line.push(entry); else waiting.set(tenant, [entry])
    if (!lastServed.has(tenant)) lastServed.set(tenant, grants - 0.5)
    queued++
    return { status: 'queued', cancel: () => { unqueue(tenant, entry) } }
  }
  const stats = () => ({ inFlight, queued, trackedTenants: new Set([...held.keys(), ...waiting.keys(), ...lastServed.keys()]).size })
  return { acquire, stats }
}

/** How long a caller may wait for a credit of its pool before it is refused. */
const BUFFER_TIMEOUT = 15_000

const bufferAdmissionFailure = () => Object.assign(Error('tenant_upstream_unavailable'), {
  statusCode: 502,
  data: { code: 'tenant_upstream_unavailable', message: 'The upstream service is temporarily unavailable.' },
})
/** @param {import('node:http').ServerResponse} res */
function closeAfterError(res) { if (!res.headersSent && !res.destroyed) res.setHeader('connection', 'close') }
/** @param {import('node:http').IncomingMessage} req
 * @param {import('node:http').ServerResponse} res */
function disconnected(req, res) { return req.aborted || (res.destroyed && !res.writableEnded) }

/** Nitro's in-process fetch answers with a socketless node-mock-http response that never reports settled output, so only a real ServerResponse is awaited.
 * @param {import('node:http').ServerResponse} res */
export const hasObservableOutput = res => res instanceof ServerResponse

/** @typedef {keyof typeof POOL_LIMITS} AdmissionPool */

/** One pool per buffering hop/process, shared fairly between the tenants it serves (`createFairQueue`). The owner releases only after
 * its callback/forwarder settles, so completed bodies waiting for work retain credit.
 * @param {boolean} skipBodyless
 * @param {AdmissionPool} pool
 * @param {number} waitMs longest a queued caller waits for a credit before it is refused
 * @returns {(req: import('node:http').IncomingMessage, res: import('node:http').ServerResponse, tenant?: string) => Promise<() => void>}
 */
function createAdmission(skipBodyless, pool, waitMs) {
  const { active: maxActive, queued: maxQueued } = POOL_LIMITS[pool]
  const queue = createFairQueue(maxActive, maxQueued)
  return (req, res, tenant = UNSCOPED_TENANT) => {
    if (skipBodyless && ['GET', 'HEAD'].includes(req.method ?? 'GET')) return Promise.resolve(() => {})
    if (disconnected(req, res)) return Promise.reject(bufferAdmissionFailure())
    return new Promise((resolve, reject) => {
      const refuse = () => { closeAfterError(res); reject(bufferAdmissionFailure()) }
      const cleanup = () => {
        clearTimeout(timer)
        req.removeListener('aborted', cancel)
        req.removeListener('error', cancel)
        res.removeListener('close', onClose)
      }
      const result = queue.acquire(tenant, { granted: release => { cleanup(); resolve(release) }, refused: () => { cleanup(); refuse() } })
      if (result.status === 'granted') { resolve(result.release); return }
      if (result.status === 'refused') { refuse(); return }
      // Taken here, where `result` is narrowed to the queued case: the hoisted `cancel` below cannot rely on that narrowing.
      const leaveQueue = result.cancel
      function cancel() { leaveQueue(); cleanup(); refuse() }
      const onClose = () => { if (!res.writableEnded) cancel() }
      const timer = setTimeout(cancel, waitMs)
      req.once('aborted', cancel); req.once('error', cancel); res.once('close', onClose)
    })
  }
}

/** Incoming-body pools do not consume credits for GET/HEAD. Queued callers wait `waitMs`
 * (default: the ordinary buffer wait); a pool whose holders legitimately run longer passes its own.
 * @param {AdmissionPool} pool
 * @param {number} [waitMs] */
export function createBodyAdmission(pool, waitMs = BUFFER_TIMEOUT) { return createAdmission(true, pool, waitMs) }
/** Response buffers belong to both the operation and its actual HTTP output.
 * H3's native Response sender can settle before ServerResponse drains.
 * @param {AdmissionPool} pool
 * @param {number} [waitMs] queued callers wait this long for a credit (default: the ordinary buffer wait)
 */
export function createResponseAdmission(pool, waitMs = BUFFER_TIMEOUT) {
  const acquire = createAdmission(false, pool, waitMs)
  /** @template T
   * @param {import('node:http').IncomingMessage} req
   * @param {import('node:http').ServerResponse} res
   * @param {() => Promise<T>} run
   * @param {string} [tenant] the tenant the server resolved for this request (default: the unscoped lane)
   * @returns {Promise<T>}
   */
  return async function withResponse(req, res, run, tenant) {
    const release = await acquire(req, res, tenant)
    let operationSettled = false
    let outputSettled = !hasObservableOutput(res) || res.writableFinished || res.closed
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let drainTimer
    const releaseWhenSettled = () => {
      if (!operationSettled || !outputSettled) return
      clearTimeout(drainTimer)
      res.removeListener('finish', outputDone); res.removeListener('close', outputDone)
      release()
    }
    const outputDone = () => { outputSettled = true; releaseWhenSettled() }
    if (!outputSettled) { res.once('finish', outputDone); res.once('close', outputDone) }
    try {
      if (disconnected(req, res)) throw bufferAdmissionFailure()
      return await run()
    } finally {
      operationSettled = true
      // Start only after native/claimed work has settled. Never cancel that work
      // to reclaim memory; only its already-complete downstream output expires.
      if (!outputSettled && !res.writableFinished && !res.closed) drainTimer = setTimeout(() => res.destroy(), BUFFER_TIMEOUT)
      else outputSettled = true
      releaseWhenSettled()
    }
  }
}

/** A forwarded hop holds its body credit until `upstream` closes, so a hung target must never
 * outlive a departed caller. External hops are destroyed at once. An internal claimed write may
 * already be applying, so it keeps its credit only for one BUFFER_TIMEOUT after the caller closes.
 * @param {import('node:http').ServerResponse} res
 * @param {import('node:http').ClientRequest} upstream
 * @param {boolean} internal
 */
export function destroyUpstreamWhenCallerCloses(res, upstream, internal) {
  let upstreamClosed = false
  upstream.once('close', () => { upstreamClosed = true })
  res.once('close', () => {
    if (upstreamClosed) return
    if (!internal) { upstream.destroy(); return }
    const timer = setTimeout(() => upstream.destroy(), BUFFER_TIMEOUT)
    timer.unref()
    upstream.once('close', () => clearTimeout(timer))
  })
}

/** Read once under a total deadline without destroying the socket before the error
 * response can be serialized. Pausing and removing listeners stops body consumption.
 * @param {import('node:http').IncomingMessage} req
 * @param {import('node:http').ServerResponse} res
 * @param {number} maxBytes
 * @returns {Promise<Buffer>}
 */
export function readBodyBytes(req, res, maxBytes) {
  const oversized = () => Object.assign(Error('payload_too_large'), { statusCode: 413, data: { code: 'payload_too_large', message: 'The request body exceeds the allowed size.' } })
  if (Number(req.headers?.['content-length']) > maxBytes) { closeAfterError(res); return Promise.reject(oversized()) }
  if (disconnected(req, res)) return Promise.reject(bufferAdmissionFailure())
  return new Promise((resolve, reject) => {
    /** @type {Buffer[]} */
    const chunks = []
    let bytes = 0
    let settled = false
    /** @param {Error} [error] */
    const finish = error => {
      if (settled) return
      settled = true; clearTimeout(timer); req.pause()
      req.removeListener('data', data); req.removeListener('end', end)
      req.removeListener('error', failed); req.removeListener('aborted', failed); res.removeListener('close', closed)
      if (error) { closeAfterError(res); reject(error) } else resolve(Buffer.concat(chunks, bytes))
    }
    /** @param {Buffer|string} chunk */
    const data = chunk => {
      const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
      bytes += buffer.length
      if (bytes > maxBytes) { finish(oversized()); return }
      chunks.push(buffer)
    }
    const end = () => finish()
    const failed = () => finish(bufferAdmissionFailure())
    const closed = () => { if (!res.writableEnded) failed() }
    const timer = setTimeout(failed, BUFFER_TIMEOUT)
    req.on('data', data); req.once('end', end); req.once('error', failed); req.once('aborted', failed); res.once('close', closed)
  })
}
