import http from 'node:http'
import { EventEmitter } from 'node:events'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { H3Event } from 'h3'

afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs(); vi.resetModules() })

const WAIT_MS = 15_000
const LIMIT = 2
const QUEUED = 4

async function loadGate(limit = LIMIT, queued = QUEUED) {
  const { createGate } = await import('../tenantTransport')
  return createGate(limit, queued)
}
type Gate = Awaited<ReturnType<typeof loadGate>>

/** One request of a tenant: resolves to its release function once admitted, or to the refusal status. */
function request(gate: Gate, tenant: string) {
  const state: { release?: () => void; refused?: number } = {}
  const outcome = gate.acquire(undefined, WAIT_MS, tenant).then(
    release => { state.release = release },
    (error: { statusCode?: number }) => { state.refused = error.statusCode },
  )
  return { state, outcome }
}
const settle = () => vi.advanceTimersByTimeAsync(0)
const admitted = (...requests: Array<ReturnType<typeof request>>) => requests.map(item => item.state.release !== undefined)

it('lets a single tenant use every slot and the whole queue, then refuses with the unavailable shape', async () => {
  vi.useFakeTimers()
  const gate = await loadGate()
  const all = Array.from({ length: LIMIT + QUEUED }, () => request(gate, 'a'))
  const beyond = request(gate, 'a')
  await settle()
  expect(admitted(...all)).toEqual([true, true, false, false, false, false])
  expect(beyond.state.refused).toBe(502)
  expect(gate.stats()).toEqual({ inFlight: LIMIT, queued: QUEUED, trackedTenants: 1 })
})

// Without push-out, a flood that filled the queue first would leave no room for the quiet tenant at all.
it('serves a quiet tenant at the first completion although a flood holds every slot and the whole queue', async () => {
  vi.useFakeTimers()
  const gate = await loadGate()
  const flood = Array.from({ length: LIMIT + QUEUED }, () => request(gate, 'flood'))
  const quiet = request(gate, 'quiet')
  await settle()
  expect(quiet.state.refused).toBeUndefined()
  // The newest waiter of the flood gave up its place; the quiet request waits behind none of the others.
  expect(flood.filter(item => item.state.refused === 502)).toHaveLength(1)
  expect(flood.at(-1)!.state.refused).toBe(502)
  flood[0]!.state.release!()
  await settle()
  expect(quiet.state.release).toBeTypeOf('function')
  expect(flood[2]!.state.release).toBeUndefined()
})

it('splits slots and queue evenly while two tenants both wait, and refuses the flooder first', async () => {
  vi.useFakeTimers()
  const gate = await loadGate()
  const flood = Array.from({ length: LIMIT + QUEUED }, () => request(gate, 'flood'))
  const quiet = Array.from({ length: QUEUED }, () => request(gate, 'quiet'))
  await settle()
  // Queue of 4: two places each. Neither tenant can take a third while the other holds two.
  expect(flood.map(item => item.state.refused)).toEqual([undefined, undefined, undefined, undefined, 502, 502])
  expect(quiet.map(item => item.state.refused)).toEqual([undefined, undefined, 502, 502])
  const more = [request(gate, 'flood'), request(gate, 'quiet')]
  await settle()
  expect(more.map(item => item.state.refused)).toEqual([502, 502])
})

it('hands a freed slot to the waiting tenant holding the fewest slots', async () => {
  vi.useFakeTimers()
  const gate = await loadGate(2, 8)
  const labelled = [
    ...Array.from({ length: 5 }, () => ({ tenant: 'flood', item: request(gate, 'flood') })),
    ...Array.from({ length: 3 }, () => ({ tenant: 'quiet', item: request(gate, 'quiet') })),
  ]
  await settle()
  const running = labelled.filter(entry => entry.item.state.release)
  const seen = new Set(running)
  const order: string[] = []
  // Finish the oldest running request each time and record whose request took its slot.
  while (order.length < 6) {
    running.shift()!.item.state.release!()
    await settle()
    const admittedNow = labelled.find(entry => entry.item.state.release && !seen.has(entry))!
    seen.add(admittedNow)
    running.push(admittedNow)
    order.push(admittedNow.tenant)
  }
  // The quiet tenant holds no slot at the first release and is served; afterwards each finished request
  // leaves its own tenant with the fewest.
  expect(order).toEqual(['quiet', 'flood', 'quiet', 'flood', 'quiet', 'flood'])
})

// With one slot no waiting tenant holds any, so only the time since its last service tells a flood from a quiet tenant.
it('strictly alternates between two waiting tenants when there is a single slot', async () => {
  vi.useFakeTimers()
  const gate = await loadGate(1, 8)
  const waiting = [...Array(5).fill('flood'), ...Array(3).fill('quiet')].map(tenant => ({ tenant, item: request(gate, tenant) }))
  await settle()
  const order: string[] = []
  while (waiting.length) {
    const running = waiting.splice(waiting.findIndex(entry => entry.item.state.release), 1)[0]!
    order.push(running.tenant)
    running.item.state.release!()
    await settle()
  }
  expect(order).toEqual(['flood', 'quiet', 'flood', 'quiet', 'flood', 'quiet', 'flood', 'flood'])
})

// A tenant that leaves is forgotten; were it then ranked as never served, a rotation of tenants would keep a waiter behind it forever.
describe.each([1, 3])('with %i slots', (slots) => {
  it.each([
    ['ever new tenants', (_finished: string, turn: number) => `new-${turn}`],
    ['tenants that leave and return', (finished: string) => finished],
  ])('serves a waiting tenant after at most one grant to each tenant active when it started waiting, while %s keep arriving', async (_kind, arrival) => {
    vi.useFakeTimers()
    const gate = await loadGate(slots, 20)
    const enter = (tenant: string) => ({ tenant, item: request(gate, tenant) })
    const others = Array.from({ length: slots + 2 }, (_, index) => `other-${index}`)
    const running = ['waiter', ...others.slice(0, slots - 1)].map(enter)
    const waiter = enter('waiter')
    const waiting = [waiter, ...others.slice(slots - 1).map(enter)]
    await settle()
    const overtaking: string[] = []
    for (let turn = 0; !waiter.item.state.release && turn < 10 * others.length; turn++) {
      const finished = running.shift()!
      finished.item.state.release!()
      await settle()
      const [admittedNow] = waiting.splice(waiting.findIndex(entry => entry.item.state.release), 1)
      running.push(admittedNow!)
      if (admittedNow !== waiter) overtaking.push(admittedNow!.tenant)
      if (finished.tenant !== 'waiter') waiting.push(enter(arrival(finished.tenant, turn)))
      await settle()
    }
    expect(waiter.item.state.release).toBeTypeOf('function')
    expect(new Set(overtaking).size).toBe(overtaking.length)
    expect(others).toEqual(expect.arrayContaining(overtaking))
  })
})

it('leaves no per-tenant entry behind after admission, cancellation, timeout and refusal', async () => {
  vi.useFakeTimers()
  const gate = await loadGate(1, 2)
  const running = request(gate, 'run')
  const controller = new AbortController()
  const cancelled = gate.acquire(controller.signal, WAIT_MS, 'cancel').catch((error: { statusCode?: number }) => error.statusCode)
  const timedOut = gate.acquire(undefined, 100, 'timeout').catch((error: { statusCode?: number }) => error.statusCode)
  const refused = request(gate, 'refused')
  await settle()
  expect(gate.stats().trackedTenants).toBe(3)
  controller.abort()
  await vi.advanceTimersByTimeAsync(100)
  expect(await cancelled).toBe(502)
  expect(await timedOut).toBe(502)
  expect(refused.state.refused).toBe(502)
  running.state.release!()
  await settle()
  expect(gate.stats()).toEqual({ inFlight: 0, queued: 0, trackedTenants: 0 })
})

it('keeps no entry for thousands of distinct one-request tenants', async () => {
  vi.useFakeTimers()
  const gate = await loadGate(4, 4)
  for (let index = 0; index < 2_000; index++) {
    const release = await gate.acquire(undefined, WAIT_MS, `tenant-${index}`)
    release()
    release() // a second release is ignored, never double-counted
  }
  expect(gate.stats()).toEqual({ inFlight: 0, queued: 0, trackedTenants: 0 })
})

it('serves an urgent waiter before a waiter of a tenant with fewer slots', async () => {
  vi.useFakeTimers()
  const gate = await loadGate(2, 8)
  const holders = [request(gate, 'a'), request(gate, 'a')]
  const quiet = request(gate, 'b')
  const urgent = gate.acquire(undefined, WAIT_MS, 'a', true).then(release => release)
  await settle()
  holders[0]!.state.release!()
  const granted = await Promise.race([urgent.then(() => 'urgent'), settle().then(() => 'none')])
  expect(granted).toBe('urgent')
  expect(quiet.state.release).toBeUndefined()
})

// The urgent waiter already holds the single heavy write place: losing its queue place to a newcomer would waste that wait.
it('never refuses an urgent waiter to make room, and refuses the newcomer when the longest queue holds only urgent ones', async () => {
  vi.useFakeTimers()
  const gate = await loadGate(1, 3)
  const holder = request(gate, 'flood')
  const ordinary = [request(gate, 'flood'), request(gate, 'flood')]
  const urgent = gate.acquire(undefined, WAIT_MS, 'flood', true).then(() => 'granted', (error: { statusCode?: number }) => `refused:${error.statusCode}`)
  await settle()
  // The queue is full (two ordinary, then the urgent one last): the newcomer displaces the newest ordinary waiter.
  const quiet = request(gate, 'quiet')
  await settle()
  expect(quiet.state.refused).toBeUndefined()
  expect(ordinary.map(item => item.state.refused)).toEqual([undefined, 502])
  holder.state.release!()
  expect(await Promise.race([urgent, settle().then(() => 'pending')])).toBe('granted')

  // A queue that holds only urgent waiters of the longest tenant has nothing to give: the newcomer is refused.
  const only = await loadGate(1, 2)
  const running = request(only, 'flood')
  const urgentOnly = [only.acquire(undefined, WAIT_MS, 'flood', true), only.acquire(undefined, WAIT_MS, 'flood', true)].map(item => item.then(() => 'granted', () => 'refused'))
  await settle()
  const newcomer = request(only, 'quiet')
  await settle()
  expect(newcomer.state.refused).toBe(502)
  running.state.release!()
  expect(await Promise.race([urgentOnly[0]!, settle().then(() => 'pending')])).toBe('granted')
})

const TOKEN = 'synthetic-fair-admission-token'.repeat(3)
const HOSTS = { a: 'a.example.test', b: 'b.example.test' }
const HEAVY_WRITE = { timeoutMs: 40_000, write: true }

/** Shared-mode transport against a two-tenant registry and an upstream that answers only when the test says so. */
async function twoTenantTransport(concurrency: number) {
  vi.stubEnv('NUXT_ODOO_MAX_CONCURRENCY', String(concurrency))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  const directory = mkdtempSync(join(tmpdir(), 'liwan-fair-wire-'))
  const registry = join(directory, 'registry.json')
  writeFileSync(registry, JSON.stringify({
    schemaVersion: 1, snapshotRevision: 1,
    targets: Object.entries(HOSTS).map(([tenantId, host]) => ({ host, tenantId, database: `db_${tenantId}`, filestore: `db_${tenantId}`, registryRevision: 1, enabled: true })),
  }))
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registry)
  vi.resetModules()
  const { tenantTransport } = await import('../tenantTransport')
  const { tenantRequest } = await import('../tenantRequest')
  const arrivals: string[] = []
  const running: http.ServerResponse[] = []
  const upstream = http.createServer((req, res) => {
    arrivals.push(req.url!)
    req.resume()
    running.push(res)
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  const event = (host: string) => {
    const req = Object.assign(new EventEmitter(), { aborted: false, headers: { host, 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1', cookie: 'session_id=synthetic' } })
    const res = Object.assign(new EventEmitter(), { destroyed: false, writableEnded: false })
    const bound = { node: { req, res }, context: {} } as unknown as H3Event
    // What the tenant-boundary middleware does for every request: the registry's answer, never the Host text.
    bound.context.tenant = tenantRequest(bound)
    return bound
  }
  return {
    arrivals,
    send: (host: string, name: string, heavy?: { timeoutMs: number, write: boolean }) => tenantTransport(event(host), base, `/api/v1/${name}`, { method: heavy?.write ? 'POST' : 'GET', body: heavy?.write ? '{}' : undefined, heavy }),
    /** Answers the oldest running request and waits for the one that takes its place, if any is queued. */
    async finishOne() { running.shift()!.end('{}') },
    async drain(total: number) {
      while (running.length || arrivals.length < total) {
        if (running.length) running.shift()!.end('{}')
        else await new Promise(resolve => setTimeout(resolve, 5))
      }
    },
    async close() {
      for (const res of running) res.end('{}')
      upstream.closeAllConnections()
      await new Promise<void>(resolve => upstream.close(() => resolve()))
      rmSync(directory, { recursive: true })
    },
  }
}
const names = (arrivals: string[]) => arrivals.map(url => url.replace('/api/v1/', ''))

// The transport must key the gate by the tenant the registry resolved, not by the Host text the client wrote.
it('gives a quiet tenant the next slot although the flooding tenant wrote its Host in mixed case', async () => {
  const wire = await twoTenantTransport(2)
  try {
    const sent = [wire.send(HOSTS.a, 'a1'), wire.send('A.EXAMPLE.TEST', 'a2'), wire.send(HOSTS.a, 'a3'), wire.send('a.Example.test', 'a4'), wire.send(HOSTS.b, 'b1')]
    await vi.waitFor(() => expect(names(wire.arrivals)).toEqual(['a1', 'a2']))
    await wire.finishOne()
    // One completion later the quiet tenant is running, ahead of two older requests of the flooder.
    await vi.waitFor(() => expect(names(wire.arrivals)).toEqual(['a1', 'a2', 'b1']))
    await wire.drain(sent.length)
    expect((await Promise.all(sent)).map(response => response.status)).toEqual(Array(5).fill(200))
    expect(names(wire.arrivals)).toEqual(['a1', 'a2', 'b1', 'a3', 'a4'])
  } finally { await wire.close() }
})

// The single write place is held while waiting for a slot. Without priority, a tenant above its fair share would wait for
// the upstream deadline with the place held, and every other tenant's heavy writes would wait behind it.
it('gives the holder of the heavy write place the next free slot even when another tenant holds fewer', async () => {
  const wire = await twoTenantTransport(2)
  try {
    const sent = [wire.send(HOSTS.a, 'a1'), wire.send(HOSTS.a, 'a2'), wire.send(HOSTS.a, 'heavy-a', HEAVY_WRITE), wire.send(HOSTS.b, 'b1'), wire.send(HOSTS.b, 'heavy-b', HEAVY_WRITE)]
    await vi.waitFor(() => expect(names(wire.arrivals)).toEqual(['a1', 'a2']))
    await wire.finishOne()
    await vi.waitFor(() => expect(names(wire.arrivals)).toEqual(['a1', 'a2', 'heavy-a']))
    await wire.drain(sent.length)
    expect((await Promise.all(sent)).map(response => response.status)).toEqual(Array(5).fill(200))
    // The other tenant's heavy write follows once the place is free; nothing waits for a deadline.
    expect(names(wire.arrivals)).toEqual(['a1', 'a2', 'heavy-a', 'b1', 'heavy-b'])
  } finally { await wire.close() }
})
