import http from 'node:http'
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, toNodeListener } from 'h3'

// Acceptance test of the session-check lane under a cookie flood. Real: the shared guard with its session codec, the tenant
// boundary, the /api/v1 route and requireApiSession, joined by loopback HTTP. Faked: Odoo, the edge (the test writes the
// client address header) and the clock. Date, performance and setTimeout are virtual, so every latency below is exact.

const token = 'synthetic-flood-proxy-token-'.repeat(3)
const keys = { test: 'synthetic-flood-cookie-key-'.repeat(3) }
const TENANTS = 41
const OTHER_TENANT = 40
const tenants = Array.from({ length: TENANTS }, (_, index) => ({ tenantId: `tenant_${index}`, host: `t${index}.example.test`, database: `db_${index}`, filestore: `db_${index}`, registryRevision: 1, enabled: true }))

const FLOOD_MS = 15_000
const ATTACK_INTERVAL_MS = 20
const FORGED = 260
const VICTIMS = 31
const VICTIM_FIRST_MS = 107
const VICTIM_INTERVAL_MS = 480
const ATTACKER = '203.0.113.10'
const OFFICE = '198.51.100.20'
const PROBE_BURST = 60
const PROBES_PER_SECOND = 3
// A victim may find every place taken by probes that started just before it, so it waits at most one probe (T) for the next
// place, and then runs its own (T). The margin is the design's simulated queueing figure.
const QUEUE_MARGIN_MS = 100
const LANE_WAIT_MS = 15_000

type Request = { at: number, host: string, cookie: string, sid: string, ip: string, victim: boolean }
type Result = Request & { status: number, code?: string, ms: number }
type Probe = { sid: string, at: number, due: number, answer: () => void }

const listen = (server: http.Server) => new Promise<string>(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(server.address() as { port: number }).port}`)))
const turn = () => new Promise<void>(resolve => setImmediate(resolve))

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules() })

async function fixture({ lanes, meMs, ttlMs }: { lanes: number, meMs: number, ttlMs?: number }) {
  vi.useFakeTimers({ toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  vi.resetModules()
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-flood-')))
  const registryPath = join(root, 'registry.json')
  writeFileSync(registryPath, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: tenants }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registryPath)
  vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '')
  vi.stubEnv('NUXT_SESSION_CHECK_CONCURRENCY', String(lanes))
  if (ttlMs) vi.stubEnv('NUXT_SESSION_CHECK_TTL_MS', String(ttlMs))
  const { createGuard, sessionCodec } = await import('../../../../../deploy/shared/guard.mjs')

  // Read from the faked monotonic clock, so a reply or probe caused by a timer is dated when it happened, not at the next event.
  const start = performance.now()
  const clock = () => Math.round(performance.now() - start)
  const probes: Array<{ sid: string, at: number }> = []
  const held: Probe[] = []
  const verifiedUntil = new Map<string, number>()
  const sockets = new Set<import('node:net').Socket>()
  const track = (server: http.Server) => server.on('connection', socket => { sockets.add(socket); socket.once('close', () => sockets.delete(socket)) })

  const odoo = track(http.createServer((req, res) => {
    req.resume()
    res.setHeader('content-type', 'application/json')
    if (req.url !== '/api/v1/me') { res.end('{"ok":true}'); return }
    const sid = String(req.headers.cookie).replace('session_id=', '')
    const at = clock()
    probes.push({ sid, at })
    held.push({ sid, at, due: at + meMs, answer: () => {
      if (!sid.startsWith('live-')) { res.statusCode = 401; res.end('{}'); return }
      verifiedUntil.set(sid, clock() + (ttlMs ?? 45_000))
      res.end(JSON.stringify({ id: 7, company: { id: 1 } }))
    } })
  }))
  const odooUrl = await listen(odoo)

  let guardUrl = ''
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: guardUrl, authProxyClientIpHeader: '' }))
  const boundary = (await import('../../middleware/tenant-boundary')).default
  const api = (await import('../../routes/api/v1/[...path]')).default
  // Which requests reached the route, and whether it has finished with them: an unfinished one waits for a probe.
  const route = new Map<number, { done: boolean }>()
  const app = createApp()
  app.use(boundary)
  app.use(defineEventHandler(async event => {
    const state = { done: false }
    route.set(Number(event.node.req.headers['x-test-id']), state)
    try { return await api(event) } finally { state.done = true }
  }))
  const web = track(http.createServer(toNodeListener(app)))
  const webUrl = await listen(web)
  const guard = track(createGuard({ registryPath, proxyToken: token, keys, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, releaseRoutesDir: undefined, releaseAssetsDir: undefined }))
  guardUrl = await listen(guard)

  const sealedAt = Math.floor(Date.now() / 1000)
  /** A cookie the real codec sealed; an older `age` gives a different envelope text of the same session. */
  const cookie = (sid: string, tenant: number, age = 0) => `__Host-session_id=${sessionCodec(keys, 'test', () => sealedAt - age).seal(sid, tenants[tenant]!)}`

  function send(id: number, request: Request) {
    return new Promise<{ status: number, code?: string }>((resolve, reject) => {
      const outgoing = http.request(new URL('/api/v1/tasks', guardUrl), {
        agent: false,
        headers: { host: request.host, cookie: request.cookie, 'sec-fetch-site': 'same-origin', 'x-liwan-client-ip': request.ip, 'x-test-id': String(id) },
      }, response => {
        const chunks: Buffer[] = []
        response.on('data', chunk => chunks.push(Buffer.from(chunk)))
        response.on('end', () => {
          const text = Buffer.concat(chunks).toString()
          let code: string | undefined
          try { code = JSON.parse(text).data?.code } catch { code = text.slice(0, 60) }
          resolve({ status: response.statusCode!, code })
        })
      })
      outgoing.on('error', reject)
      outgoing.end()
    })
  }

  /** Plays the requests in virtual time. Between two events the whole chain is run until it can only wait for the clock. */
  async function play(requests: Request[]): Promise<Result[]> {
    const arrivals = [...requests].sort((a, b) => a.at - b.at)
    const outstanding = new Map<number, Request>()
    const results: Result[] = []
    let failure: unknown
    let answered: string | undefined
    const idle = () => {
      const parked = new Set<string>()
      for (const [id, request] of outstanding) {
        const state = route.get(id)
        // Not yet at the route, finished but not yet received, or on its way to the application: still moving.
        if (!state || state.done || request.sid === answered || (verifiedUntil.get(request.sid) ?? -1) > clock()) return false
        parked.add(request.sid)
      }
      return held.length === Math.min(lanes, parked.size)
    }
    const settle = async () => {
      const deadline = process.hrtime.bigint() + 5_000_000_000n
      for (let quiet = 0; quiet < 2;) {
        await turn()
        if (failure) throw failure
        if (new Set(held.map(probe => probe.sid)).size < held.length) throw Error(`one session had two checks running at once at ${clock()} ms`)
        quiet = idle() ? quiet + 1 : 0
        if (process.hrtime.bigint() > deadline) throw Error(`the chain did not settle at ${clock()} ms: ${outstanding.size} outstanding, ${held.length} probes held`)
      }
    }
    let next = 0
    while (next < arrivals.length || held.length) {
      held.sort((a, b) => a.due - b.due)
      const completion = held[0] && (next >= arrivals.length || held[0].due <= arrivals[next]!.at)
      const at = completion ? held[0]!.due : arrivals[next]!.at
      await vi.advanceTimersByTimeAsync(Math.max(0, at - clock()))
      if (completion) {
        const probe = held.shift()!
        answered = probe.sid
        probe.answer()
      } else {
        const id = next++
        const request = arrivals[id]!
        answered = undefined
        outstanding.set(id, request)
        send(id, request).then((reply) => {
          outstanding.delete(id)
          results.push({ ...request, ...reply, ms: clock() - request.at })
        }, (error) => { failure = error })
      }
      await settle()
    }
    expect(outstanding.size).toBe(0)
    return results
  }

  return {
    probes, cookie, play,
    async close() {
      for (const socket of sockets) socket.destroy()
      await Promise.all([guard, web, odoo].map(server => new Promise<void>(resolve => server.close(() => resolve()))))
      rmSync(root, { recursive: true })
    },
  }
}

type Fixture = Awaited<ReturnType<typeof fixture>>

const attackerRequests = (count: number, build: (index: number) => Omit<Request, 'at' | 'victim'>): Request[] =>
  Array.from({ length: count }, (_, index) => ({ at: index * ATTACK_INTERVAL_MS, victim: false, ...build(index) }))

/** `FORGED` sealed cookies of sessions Odoo never signed in, rotated at 50 a second over `hosts` tenant hosts. */
function forgedFlood(wire: Fixture, hosts: number, addresses: string[]) {
  const cookies = Array.from({ length: FORGED }, (_, index) => wire.cookie(`forged-${index}`, index % hosts))
  return attackerRequests(FLOOD_MS / ATTACK_INTERVAL_MS, index => ({
    host: tenants[index % FORGED % hosts]!.host, cookie: cookies[index % FORGED]!, sid: `forged-${index % FORGED}`, ip: addresses[index % addresses.length]!,
  }))
}

const victimRequests = (wire: Fixture, tenant: number): Request[] => Array.from({ length: VICTIMS }, (_, index) => ({
  at: VICTIM_FIRST_MS + index * VICTIM_INTERVAL_MS, victim: true, ip: OFFICE, sid: `live-${index}`,
  host: tenants[tenant]!.host, cookie: wire.cookie(`live-${index}`, tenant),
}))

const count = (results: Result[], status: number, code?: string) => results.filter(result => result.status === status && (!code || result.code === code)).length
const tally = (results: Result[]) => results.reduce<Record<string, number>>((all, result) => {
  const key = `${result.status}${result.status === 200 ? '' : `:${result.code}`}`
  all[key] = (all[key] ?? 0) + 1
  return all
}, {})
/** How far the n-th probe of a set ran ahead of the allowance at the time it started; never positive within the bound. */
const overAllowance = (probes: Array<{ at: number }>) => Math.max(...probes.map((probe, index) => index + 1 - (PROBE_BURST + PROBES_PER_SECOND * probe.at / 1_000)))

const matrix = [1, 4].flatMap(lanes => [60, 200].flatMap(meMs => [1, 40].flatMap(hosts => (['same', 'other'] as const).map(victims => ({ lanes, meMs, hosts, victims })))))

describe('a cookie flood from one client address', () => {
  it.each(matrix)('leaves another address its sessions: lanes $lanes, /me $meMs ms, $hosts attacked host(s), victims in the $victims tenant', async ({ lanes, meMs, hosts, victims }) => {
    const wire = await fixture({ lanes, meMs })
    try {
      const results = await wire.play([...forgedFlood(wire, hosts, [ATTACKER]), ...victimRequests(wire, victims === 'same' ? 0 : OTHER_TENANT)])
      const office = results.filter(result => result.victim)
      const attack = results.filter(result => !result.victim)
      const forged = wire.probes.filter(probe => probe.sid.startsWith('forged-'))
      const refused = office.filter(result => result.status !== 200)
      const worst = Math.max(...office.map(result => result.ms))
      console.log(`[matrix] lanes=${lanes} me=${meMs} hosts=${hosts} victims=${victims} refused=${refused.length}/${office.length} worstMs=${worst} boundMs=${2 * meMs + QUEUE_MARGIN_MS} attackerProbes=${forged.length}/${PROBE_BURST + PROBES_PER_SECOND * FLOOD_MS / 1_000} lastProbeMs=${forged.at(-1)?.at} attacker=${JSON.stringify(tally(attack))}`)
      expect(office).toHaveLength(VICTIMS)
      expect(refused).toEqual([])
      expect(worst).toBeLessThanOrEqual(2 * meMs + QUEUE_MARGIN_MS)
      expect(wire.probes.filter(probe => probe.sid.startsWith('live-'))).toHaveLength(VICTIMS)
      // The flood must really have exhausted the burst, or the bound proves nothing.
      expect(forged.length).toBeGreaterThanOrEqual(PROBE_BURST)
      expect(forged.length).toBeLessThanOrEqual(PROBE_BURST + PROBES_PER_SECOND * FLOOD_MS / 1_000)
      expect(overAllowance(forged)).toBeLessThanOrEqual(0)
      expect(count(attack, 429, 'rate_limited')).toBeGreaterThan(0)
      // The one other answer: a check the address did pay for, still queued behind its own flood when the lane wait ran out.
      // Every request attached to that check is told so at the same instant, the one that waited the whole time among them.
      const busy = attack.filter(result => result.code === 'session_admission_busy')
      const check = (result: Result) => `${result.sid} ${result.at + result.ms}`
      const expired = new Set(busy.filter(result => result.ms >= LANE_WAIT_MS).map(check))
      expect(busy.filter(result => !expired.has(check(result)))).toEqual([])
      expect(count(attack, 401, 'session_required') + count(attack, 429, 'rate_limited') + busy.length).toBe(attack.length)
    } finally { await wire.close() }
  }, 120_000)
})

describe('a flood of re-sealed envelopes of one live session', () => {
  const TTL_MS = 5_000

  it.each([
    { lanes: 1, addresses: 1 }, { lanes: 4, addresses: 1 }, { lanes: 4, addresses: 10 },
  ])('costs at most one probe per cache lifetime: lanes $lanes, $addresses address(es)', async ({ lanes, addresses }) => {
    const wire = await fixture({ lanes, meMs: 200, ttlMs: TTL_MS })
    try {
      const envelopes = Array.from({ length: FORGED }, (_, index) => wire.cookie('live-shared', 0, index))
      expect(new Set(envelopes).size).toBe(FORGED)
      const results = await wire.play(attackerRequests(FLOOD_MS / ATTACK_INTERVAL_MS, index => ({
        host: tenants[0]!.host, cookie: envelopes[index % FORGED]!, sid: 'live-shared', ip: `203.0.113.${index % addresses}`,
      })))
      const times = wire.probes.map(probe => probe.at)
      console.log(`[one-session] lanes=${lanes} addresses=${addresses} probesAtMs=${JSON.stringify(times)} answers=${JSON.stringify(tally(results))}`)
      expect(times.length).toBeGreaterThanOrEqual(1)
      expect(times.length).toBeLessThanOrEqual(Math.ceil(FLOOD_MS / TTL_MS))
      for (let index = 1; index < times.length; index++) expect(times[index]! - times[index - 1]!).toBeGreaterThanOrEqual(TTL_MS)
      // A live session is served until its own request budget ends, and is never told the lane is busy.
      expect(count(results, 200) + count(results, 429, 'rate_limited')).toBe(results.length)
      expect(count(results, 200)).toBeGreaterThanOrEqual(300)
    } finally { await wire.close() }
  }, 120_000)
})

// A known limit of the design: many addresses together can fill the lane. The outcome is recorded; only the per-address bound holds.
describe('the same flood from ten client addresses', () => {
  it.each([{ lanes: 1, meMs: 200 }, { lanes: 1, meMs: 60 }, { lanes: 4, meMs: 200 }])('keeps each address within its probe allowance: lanes $lanes, /me $meMs ms', async ({ lanes, meMs }) => {
    const wire = await fixture({ lanes, meMs })
    try {
      const addresses = Array.from({ length: 10 }, (_, index) => `203.0.113.${10 + index}`)
      const flood = forgedFlood(wire, 40, addresses)
      const results = await wire.play([...flood, ...victimRequests(wire, OTHER_TENANT)])
      const office = results.filter(result => result.victim)
      // A forged session belongs to the address that presented it when its probe was started.
      const perAddress = addresses.map(address => wire.probes.filter((probe) => {
        if (!probe.sid.startsWith('forged-')) return false
        const starter = flood.filter(request => request.sid === probe.sid && request.at <= probe.at)
        return starter.length > 0 && starter.every(request => request.ip === address)
      }))
      const forged = wire.probes.filter(probe => probe.sid.startsWith('forged-'))
      console.log(`[ten-addresses] lanes=${lanes} me=${meMs} victims=${JSON.stringify(tally(office))} worstServedMs=${Math.max(0, ...office.filter(result => result.status === 200).map(result => result.ms))} forgedProbes=${forged.length} perAddress=${JSON.stringify(perAddress.map(list => list.length))} attacker=${JSON.stringify(tally(results.filter(result => !result.victim)))}`)
      expect(office).toHaveLength(VICTIMS)
      // 260 cookies over 10 addresses: cookie i is only ever presented by address i % 10, so every probe has one owner.
      expect(perAddress.reduce((sum, list) => sum + list.length, 0)).toBe(forged.length)
      for (const list of perAddress) expect(list.length === 0 ? 0 : overAllowance(list)).toBeLessThanOrEqual(0)
    } finally { await wire.close() }
  }, 120_000)
})
