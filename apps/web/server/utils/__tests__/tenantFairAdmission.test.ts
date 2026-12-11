import http from 'node:http'
import { EventEmitter } from 'node:events'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, expect, it, vi } from 'vitest'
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

it('hands a freed slot to the waiting tenant holding the fewest slots, so admissions alternate', async () => {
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
  // The quiet tenant holds no slot at the first release and is served; afterwards neither tenant takes two in a row
  // while the other waits.
  expect(order).toEqual(['quiet', 'flood', 'quiet', 'flood', 'quiet', 'flood'])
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

const TOKEN = 'synthetic-fair-admission-token'.repeat(3)
const HOSTS = { a: 'a.example.test', b: 'b.example.test' }

// The transport must key the gate by the tenant the registry resolved, not by the Host text the client wrote.
it('gives a quiet tenant the next slot although the flooding tenant wrote its Host in mixed case', async () => {
  vi.stubEnv('NUXT_ODOO_MAX_CONCURRENCY', '2')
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
    return { node: { req, res } } as unknown as H3Event
  }
  const send = (host: string, name: string) => tenantTransport(event(host), base, `/api/v1/${name}`)
  const finishCurrent = async () => {
    const count = arrivals.length
    running.shift()!.end('{}')
    return count
  }
  try {
    const sent = [send(HOSTS.a, 'a1'), send('A.EXAMPLE.TEST', 'a2'), send(HOSTS.a, 'a3'), send('a.Example.test', 'a4'), send(HOSTS.b, 'b1')]
    await vi.waitFor(() => expect(arrivals).toEqual(['/api/v1/a1', '/api/v1/a2']))
    const before = await finishCurrent()
    // One completion later the quiet tenant is running, ahead of two older requests of the flooder.
    await vi.waitFor(() => expect(arrivals).toHaveLength(before + 1))
    expect(arrivals).toEqual(['/api/v1/a1', '/api/v1/a2', '/api/v1/b1'])
    while (running.length || arrivals.length < sent.length) {
      if (running.length) await finishCurrent()
      else await new Promise(resolve => setTimeout(resolve, 5))
    }
    expect((await Promise.all(sent)).map(response => response.status)).toEqual(Array(5).fill(200))
    expect(arrivals).toEqual(['/api/v1/a1', '/api/v1/a2', '/api/v1/b1', '/api/v1/a3', '/api/v1/a4'])
  } finally {
    for (const res of running) res.end('{}')
    upstream.closeAllConnections()
    await new Promise<void>(resolve => upstream.close(() => resolve()))
    rmSync(directory, { recursive: true })
  }
})
