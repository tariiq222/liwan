import http from 'node:http'
import { readFileSync } from 'node:fs'
import { afterEach, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, toNodeListener } from 'h3'
import { ApiErrorSchema } from '../../../../../packages/contracts/src/common/error'

afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.resetModules() })

const CLIENT_ADDRESS_HEADER = 'x-liwan-client-ip'

/** A dedicated deployment without a release boundary: its edge attests the client address only when the operator declares the header. */
async function fixture({ declaredHeader = CLIENT_ADDRESS_HEADER } = {}) {
  vi.resetModules()
  vi.stubGlobal('useRuntimeConfig', () => ({ authProxyClientIpHeader: declaredHeader }))
  const { requireApiSession } = await import('../apiSessionAdmission')
  const { withUpstreamSlot } = await import('../tenantTransport')
  const held: Array<() => void> = []
  const waiting: Array<() => void> = []
  const probes: string[] = []
  let active = 0
  let entered = 0
  let maxActive = 0
  let hold = false
  let unavailable = false
  let glitches = 0
  const upstream = http.createServer((req, res) => {
    req.resume()
    // Model the deployed two HTTP worker processes: a request retains one worker
    // until its response finishes, and all other requests wait for a free worker.
    const serve = () => {
      active++
      maxActive = Math.max(maxActive, active)
      let finished = false
      const release = () => {
        if (finished) return
        finished = true
        active--
        waiting.shift()?.()
      }
      res.once('finish', release)
      res.once('close', release)
      if (req.url !== '/api/v1/me') { res.end('application'); return }
      probes.push(req.headers.cookie ?? '')
      const respond = () => {
        if (glitches > 0) { glitches--; res.statusCode = 503; res.end('{}'); return }
        if (unavailable) { res.statusCode = 503; res.end('{}'); return }
        if (req.headers.cookie?.startsWith('session_id=suspended')) { res.statusCode = 403; res.end(JSON.stringify({ code: 'tenant_suspended', message: 'this tenant is suspended' })); return }
        if (req.headers.cookie?.startsWith('session_id=expired-demo')) { res.statusCode = 403; res.end(JSON.stringify({ code: 'demo_expired', message: 'this demo workspace has expired' })); return }
        if (!req.headers.cookie?.startsWith('session_id=verified')) { res.statusCode = 403; res.end('{}'); return }
        res.end(JSON.stringify({ id: 7, company: { id: 1 } }))
      }
      if (hold) held.push(respond); else respond()
    }
    if (active < 2) serve(); else waiting.push(serve)
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  const upstreamUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  const h3 = createApp()
  h3.use(defineEventHandler(async event => {
    // requireApiSession registers its lane waiter synchronously, so once a request has
    // entered, its probe is either running or already queued.
    entered++
    await requireApiSession(event, upstreamUrl, {})
    const response = await withUpstreamSlot(signal => fetch(upstreamUrl + '/api/v1/tasks', { signal }), event)
    return response.text()
  }))
  const app = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  const url = `http://127.0.0.1:${(app.address() as { port: number }).port}`
  return {
    probes, held,
    get entered() { return entered }, get active() { return active }, get maxActive() { return maxActive }, get waiting() { return waiting.length },
    hold() { hold = true }, outage() { unavailable = true }, glitch(count: number) { glitches = count }, recover() { unavailable = false },
    release() { hold = false; for (const respond of held.splice(0)) respond() },
    call(session?: string, clientIp = '203.0.113.7') { return fetch(url, { headers: { [CLIENT_ADDRESS_HEADER]: clientIp, ...(session && { cookie: `session_id=${session}` }) } }) },
    async close() {
      hold = false
      for (const release of held) release()
      for (const server of [app, upstream]) {
        server.closeAllConnections()
        await new Promise<void>(resolve => server.close(() => resolve()))
      }
    },
  }
}

// Omitting message from admission data breaks the same strict schema useApi consumes.
it.each([
  ['missing', 401, 'session_required', 'A valid session is required.'],
  ['forged', 401, 'session_required', 'A valid session is required.'],
  // Odoo ends a suspended tenant's session; the reason must reach the browser.
  ['suspended', 403, 'tenant_suspended', 'This tenant is suspended.'],
  // The same for an expired demo.
  ['expired-demo', 403, 'demo_expired', 'This demo workspace has expired.'],
  ['outage', 503, 'session_validation_unavailable', 'Session validation is temporarily unavailable.'],
] as const)('returns the complete strict API envelope for %s admission', async (kind, status, code, message) => {
  const wire = await fixture()
  try {
    if (kind === 'outage') wire.outage()
    const response = await wire.call(kind === 'missing' ? undefined : kind)
    expect(response.status).toBe(status)
    const body = await response.json()
    expect(ApiErrorSchema.parse(body.data)).toEqual({ code, message })
  } finally { await wire.close() }
})

it('keeps naming an expired demo to later requests of the ended session without probing again', async () => {
  const wire = await fixture()
  try {
    for (let attempt = 0; attempt < 2; attempt++) {
      const response = await wire.call('expired-demo')
      expect(response.status).toBe(403)
      expect((await response.json()).data.code).toBe('demo_expired')
    }
    expect(wire.probes).toEqual(['session_id=expired-demo'])
  } finally { await wire.close() }
})

// Allowing two forged probes consumes both fixture workers and stalls warm work.
it('reserves one of two HTTP workers for verified work while queueing an excess cold probe', async () => {
  const wire = await fixture()
  const pending: Array<Promise<Response>> = []
  try {
    expect(await (await wire.call('verified')).text()).toBe('application')
    wire.hold()
    pending.push(wire.call('forged-a'))
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    let excessStatus: number | undefined
    let warmBody: string | undefined
    const excess = wire.call('forged-b').then(response => { excessStatus = response.status; return response })
    pending.push(excess)
    const warm = wire.call('verified').then(response => response.text()).then(body => { warmBody = body })
    await vi.waitFor(() => expect(warmBody).toBe('application'), { timeout: 500 })
    // The excess cold probe now waits in the lane queue instead of being rejected at once.
    expect(excessStatus).toBeUndefined()
    await warm
    expect(wire.probes).toEqual(['session_id=verified', 'session_id=forged-a'])
    expect(wire.active).toBe(1)
    expect(wire.maxActive).toBe(2)
    expect(wire.waiting).toBe(0)
    wire.held[0]!()
    expect((await pending[0]!).status).toBe(401)
    // Releasing the lane hands it to the queued probe.
    await vi.waitFor(() => expect(wire.held).toHaveLength(2))
    wire.held[1]!()
    expect((await excess).status).toBe(401)
    wire.held.length = 0
    const recovery = wire.call('forged-recovery')
    pending.push(recovery)
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    wire.held[0]!()
    expect((await recovery).status).toBe(401)
  } finally { await wire.close(); await Promise.allSettled(pending) }
})

const busyBody = { code: 'session_admission_busy', message: 'Session validation is busy. Try again shortly.' }

it('lets two distinct valid sessions probe concurrently by queueing the second', async () => {
  const wire = await fixture()
  try {
    wire.hold()
    const first = wire.call('verified-a')
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    const second = wire.call('verified-b')
    wire.held[0]!()
    expect(await (await first).text()).toBe('application')
    await vi.waitFor(() => expect(wire.held).toHaveLength(2))
    wire.held[1]!()
    const response = await second
    expect([response.status, await response.text()]).toEqual([200, 'application'])
    expect(wire.probes).toEqual(['session_id=verified-a', 'session_id=verified-b'])
  } finally { await wire.close() }
})

it('rejects only the waiter beyond the bounded queue and leaks no lane state', async () => {
  const WAITERS = 96
  // Two addresses share the queue evenly, so neither loses a place to the other and each stays inside its check budget.
  const address = (index: number) => `203.0.113.${index % 2}`
  const wire = await fixture()
  const queued: Array<Promise<Response>> = []
  try {
    wire.hold()
    queued.push(wire.call('forged-0', address(0)))
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    for (let index = 1; index <= WAITERS; index++) queued.push(wire.call(`forged-${index}`, address(index)))
    await vi.waitFor(() => expect(wire.entered).toBe(WAITERS + 1))
    const overflow = await wire.call('forged-overflow', address(1))
    expect(overflow.status).toBe(429)
    expect(ApiErrorSchema.parse((await overflow.json()).data)).toEqual(busyBody)
    wire.release()
    expect((await Promise.all(queued)).map(response => response.status)).toEqual(Array(WAITERS + 1).fill(401))
    expect(wire.probes).toHaveLength(WAITERS + 1)
    // The lane is free again: a new identity check is probed at once.
    expect(await (await wire.call('verified-after')).text()).toBe('application')
  } finally { await wire.close(); await Promise.allSettled(queued) }
})

it('answers 429 to a waiter whose wait expires and removes it from the queue', async () => {
  vi.stubEnv('NUXT_SESSION_CHECK_TIMEOUT_MS', '1000')
  const wire = await fixture()
  const pending: Array<Promise<Response>> = []
  try {
    wire.hold()
    pending.push(wire.call('forged-a'))
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    pending.push(wire.call('forged-b'))
    await vi.waitFor(() => expect(wire.entered).toBe(2))
    const expired = wire.call('forged-c')
    pending.push(expired)
    // The first probe hits its own 1s deadline, which was armed before forged-b queued, and
    // hands the lane to forged-b; forged-c then waits its full 1s behind that probe and is rejected.
    const response = await expired
    expect(response.status).toBe(429)
    expect(ApiErrorSchema.parse((await response.json()).data)).toEqual(busyBody)
    expect((await pending[0]!).status).toBe(503)
    wire.release()
    expect((await pending[1]!).status).toBe(401)
    expect(wire.probes).toEqual(['session_id=forged-a', 'session_id=forged-b'])
    expect(await (await wire.call('verified-after')).text()).toBe('application')
  } finally { await wire.close(); await Promise.allSettled(pending) }
}, 10_000)

it('serves a definitively rejected session from the negative cache but never caches unavailable', async () => {
  const wire = await fixture()
  try {
    expect((await wire.call('forged-x')).status).toBe(401)
    expect((await wire.call('forged-x')).status).toBe(401)
    expect(wire.probes).toEqual(['session_id=forged-x'])
    wire.outage()
    expect((await wire.call('verified-flaky')).status).toBe(503)
    expect((await wire.call('verified-flaky')).status).toBe(503)
    wire.recover()
    expect(await (await wire.call('verified-flaky')).text()).toBe('application')
    expect(wire.probes.filter(probe => probe === 'session_id=verified-flaky')).toHaveLength(5)
  } finally { await wire.close() }
})

it('repeats the probe once so one transient upstream failure does not fail a valid session', async () => {
  const wire = await fixture()
  try {
    wire.glitch(1)
    expect(await (await wire.call('verified-glitch')).text()).toBe('application')
    wire.glitch(2)
    expect((await wire.call('verified-glitch-2')).status).toBe(503)
  } finally { await wire.close() }
})

// Odoo ended the suspended session with the first refusal; a request racing it must still name the suspension.
it('keeps the suspension reason for a session served from the negative cache', async () => {
  const wire = await fixture()
  try {
    for (let call = 0; call < 2; call++) {
      const response = await wire.call('suspended-x')
      expect(response.status).toBe(403)
      expect((await response.json()).data.code).toBe('tenant_suspended')
    }
    expect(wire.probes).toEqual(['session_id=suspended-x'])
  } finally { await wire.close() }
})

it('validates a real session queued behind a flood of forged sessions', async () => {
  const wire = await fixture()
  const flood: Array<Promise<Response>> = []
  try {
    wire.hold()
    flood.push(wire.call('forged-0'))
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    for (let index = 1; index <= 8; index++) flood.push(wire.call(`forged-${index}`))
    const valid = wire.call('verified-real')
    wire.release()
    const response = await valid
    expect([response.status, await response.text()]).toEqual([200, 'application'])
    expect((await Promise.all(flood)).map(item => item.status)).toEqual(Array(9).fill(401))
  } finally { await wire.close(); await Promise.allSettled(flood) }
})

const CONSUMERS_PER_PROBE = 16

// The first request owns the probe; excess consumers of one key are refused before they can
// retain a socket or buffered upload for the probe window, and a settled probe leaves no count.
it.each([
  ['rejects', 401, false],
  ['is unavailable', 503, true],
] as const)('caps requests attached to one probe and frees the count when the probe %s', async (_outcome, status, outage) => {
  const wire = await fixture()
  const attached: Array<Promise<Response>> = []
  try {
    wire.hold()
    if (outage) wire.outage()
    attached.push(wire.call('forged-same'))
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    for (let index = 1; index < CONSUMERS_PER_PROBE; index++) attached.push(wire.call('forged-same'))
    await vi.waitFor(() => expect(wire.entered).toBe(CONSUMERS_PER_PROBE))
    for (let extra = 0; extra < 4; extra++) {
      const response = await wire.call('forged-same')
      expect(response.status).toBe(429)
      expect(ApiErrorSchema.parse((await response.json()).data)).toEqual(busyBody)
    }
    expect(wire.probes).toEqual(['session_id=forged-same'])
    wire.release()
    expect((await Promise.all(attached)).map(response => response.status)).toEqual(Array(CONSUMERS_PER_PROBE).fill(status))
    if (!outage) return
    // Unavailable is never cached, so a full burst attaches again: the count returned to zero.
    wire.hold()
    const again = Array.from({ length: CONSUMERS_PER_PROBE }, () => wire.call('forged-same'))
    attached.push(...again)
    await vi.waitFor(() => expect(wire.entered).toBe(CONSUMERS_PER_PROBE * 2 + 4))
    wire.release()
    expect((await Promise.all(again)).map(response => response.status)).toEqual(Array(CONSUMERS_PER_PROBE).fill(503))
    // Each unavailable burst probes twice (the one quick retry).
    expect(wire.probes).toEqual(Array(4).fill('session_id=forged-same'))
  } finally { await wire.close(); await Promise.allSettled(attached) }
})

it('probes a verified session once inside the default cache lifetime', async () => {
  const wire = await fixture()
  try {
    for (let call = 0; call < 3; call++) expect(await (await wire.call('verified-warm')).text()).toBe('application')
    expect(wire.probes).toEqual(['session_id=verified-warm'])
  } finally { await wire.close() }
})

// The UI polls notifications and counts every 30 s: a lifetime shorter than that sends every poll through the probe lane.
it('probes a session polling every 30 s once per default lifetime, not once per poll', async () => {
  const POLL_MS = 30_000
  vi.useFakeTimers({ toFake: ['Date'] })
  const wire = await fixture()
  try {
    const probeCounts: number[] = []
    for (let poll = 0; poll < 4; poll++) {
      expect(await (await wire.call('verified-polling')).text()).toBe('application')
      probeCounts.push(wire.probes.length)
      vi.setSystemTime(Date.now() + POLL_MS)
    }
    // Polls at 0, 30, 60 and 90 s: the second is served from the cache; the entry lapses before the third.
    expect(probeCounts).toEqual([1, 1, 2, 2])
  } finally { vi.useRealTimers(); await wire.close() }
})

it('probes a verified session again once the configured cache lifetime has passed', async () => {
  vi.stubEnv('NUXT_SESSION_CHECK_TTL_MS', '1000')
  const wire = await fixture()
  try {
    expect(await (await wire.call('verified-short')).text()).toBe('application')
    expect(await (await wire.call('verified-short')).text()).toBe('application')
    expect(wire.probes).toHaveLength(1)
    await new Promise(resolve => setTimeout(resolve, 1_050))
    expect(await (await wire.call('verified-short')).text()).toBe('application')
    expect(wire.probes).toHaveLength(2)
  } finally { await wire.close() }
})

it('runs as many probes at once as the configured concurrency', async () => {
  vi.stubEnv('NUXT_SESSION_CHECK_CONCURRENCY', '2')
  const wire = await fixture()
  const pending: Array<Promise<Response>> = []
  try {
    wire.hold()
    pending.push(wire.call('forged-a'), wire.call('forged-b'))
    // With the default single lane the second probe would wait behind the first.
    await vi.waitFor(() => expect(wire.held).toHaveLength(2))
    wire.release()
    expect((await Promise.all(pending)).map(response => response.status)).toEqual([401, 401])
  } finally { await wire.close(); await Promise.allSettled(pending) }
})

it('keeps as many verified sessions as the configured cache size and evicts the oldest beyond it', async () => {
  const CACHE_SIZE = 64
  vi.stubEnv('NUXT_SESSION_CHECK_CACHE_SIZE', String(CACHE_SIZE))
  const wire = await fixture()
  try {
    // Each session comes from its own address, so no address reaches its check budget.
    for (let index = 0; index < CACHE_SIZE; index++) await (await wire.call(`verified-${index}`, `198.51.100.${index}`)).text()
    await (await wire.call('verified-0')).text()
    expect(wire.probes).toHaveLength(CACHE_SIZE)
    // One more session evicts the oldest entry, so that session is probed again.
    await (await wire.call('verified-extra')).text()
    await (await wire.call('verified-0')).text()
    expect(wire.probes).toHaveLength(CACHE_SIZE + 2)
  } finally { await wire.close() }
})

// Without a guard or a declared edge header the caller itself writes the header, and could name a new address each time.
it('charges a named client address only when the operator declared the edge that sets it', async () => {
  const BURST = 60
  vi.useFakeTimers({ toFake: ['Date', 'performance'] })
  const statuses = async (wire: Awaited<ReturnType<typeof fixture>>) => {
    try {
      const seen = []
      for (let index = 0; index <= BURST; index++) seen.push((await wire.call(`forged-${index}`, `198.51.100.${index}`)).status)
      return seen
    } finally { await wire.close() }
  }
  try {
    expect(await statuses(await fixture())).toEqual(Array(BURST + 1).fill(401))
    expect(await statuses(await fixture({ declaredHeader: '' }))).toEqual([...Array(BURST).fill(401), 429])
  } finally { vi.useRealTimers() }
})

it('allows a cold probe longer than two seconds within the default timeout', async () => {
  const wire = await fixture()
  try {
    wire.hold()
    const call = wire.call('verified-cold')
    await vi.waitFor(() => expect(wire.held).toHaveLength(1))
    await new Promise(resolve => setTimeout(resolve, 2_200))
    wire.release()
    const response = await call
    expect([response.status, await response.text()]).toEqual([200, 'application'])
    expect(wire.probes).toEqual(['session_id=verified-cold'])
  } finally { await wire.close() }
}, 10_000)

it('fails a stalled probe with 503 without retrying once the configured timeout expires', async () => {
  vi.stubEnv('NUXT_SESSION_CHECK_TIMEOUT_MS', '1000')
  const wire = await fixture()
  try {
    wire.hold()
    const response = await wire.call('verified-stalled')
    expect(response.status).toBe(503)
    expect(ApiErrorSchema.parse((await response.json()).data)).toEqual({
      code: 'session_validation_unavailable',
      message: 'Session validation is temporarily unavailable.',
    })
    expect(wire.probes).toEqual(['session_id=verified-stalled'])
  } finally { await wire.close() }
}, 10_000)

it('logs the timeout outcome once, without the session cookie, before answering 503', async () => {
  vi.stubEnv('NUXT_SESSION_CHECK_TIMEOUT_MS', '1000')
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const wire = await fixture()
  try {
    wire.hold()
    const response = await wire.call('verified-logged')
    expect(response.status).toBe(503)
    expect(warn).toHaveBeenCalledTimes(1)
    const line = String(warn.mock.calls[0]?.[0])
    expect(line).toContain('[session-admission]')
    expect(line).toContain('timeout')
    expect(line).not.toContain('verified-logged')
  } finally { warn.mockRestore(); await wire.close() }
}, 10_000)

it('defaults the probe timeout to the ordinary upstream deadline', async () => {
  const { UPSTREAM_TIMEOUT } = await import('../upstreamDeadlines')
  const source = readFileSync(new URL('../apiSessionAdmission.ts', import.meta.url), 'utf8')
  expect(source).toContain('fallback: UPSTREAM_TIMEOUT')
  expect(UPSTREAM_TIMEOUT).toBe(15_000)
})

it.each([
  ['NUXT_SESSION_CHECK_CACHE_SIZE', '63', '64 to 65536'], ['NUXT_SESSION_CHECK_CACHE_SIZE', '65537', '64 to 65536'],
  ['NUXT_SESSION_CHECK_CONCURRENCY', '0', '1 to 16'], ['NUXT_SESSION_CHECK_CONCURRENCY', '17', '1 to 16'], ['NUXT_SESSION_CHECK_CONCURRENCY', '-1', '1 to 16'],
  ['NUXT_SESSION_CHECK_TIMEOUT_MS', '999', '1000 to 15000'], ['NUXT_SESSION_CHECK_TIMEOUT_MS', '15001', '1000 to 15000'], ['NUXT_SESSION_CHECK_TIMEOUT_MS', '1500.5', '1000 to 15000'],
  ['NUXT_SESSION_CHECK_TIMEOUT_MS', 'five', '1000 to 15000'],
  ['NUXT_SESSION_CHECK_TTL_MS', '999', '1000 to 60000'], ['NUXT_SESSION_CHECK_TTL_MS', '60001', '1000 to 60000'], ['NUXT_SESSION_CHECK_TTL_MS', '1500.5', '1000 to 60000'],
  ['NUXT_SESSION_CHECK_TTL_MS', 'fifteen', '1000 to 60000'],
] as const)('refuses to load with %s set to "%s"', async (name, value, range) => {
  vi.stubEnv(name, value)
  vi.resetModules()
  await expect(import('../apiSessionAdmission')).rejects.toThrow(`${name} must be an integer from ${range}`)
})
