import { request } from 'node:http'
import { format } from 'node:util'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { z } from 'zod'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { migrate } from '../../db.js'
import { createApp } from '../../http.js'
import { TEST_KEY as key } from '../../__tests__/helpers/vendor-session.js'
import { invoicePaidSchema, subscriptionSnapshotSchema } from '../catalogue.js'
import { EventRejected, type EventHandler } from '../handler.js'
import { LIWAN_EVENTS_BODY_LIMIT, LIWAN_EVENTS_PATH } from '../receiver.js'
import { fixture, FIXTURE_SECRET, FIXTURES, signatureHeader, type EventFixture } from './fixtures.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
const issuer = 'vendor-scratch'
const baseConfig = { installationId: issuer, key, inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state' }
const config = { ...baseConfig, liwanEvents: { secret: FIXTURE_SECRET, sourceUrl: 'https://liwan.example.com' } }
const NOT_FOUND = { code: 'not_found', message: 'Endpoint not found' }
const UNAUTHORIZED = { code: 'unauthorized' }

type Mode = 'ok' | 'fail' | 'reject' | 'slow' | 'sql'
type Answer = { status: number; body: unknown; text: string; cacheControl: string | null }

if (!url) describe.skip('Liwan event receiver (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('Liwan event receiver', () => {
  const pool = new Pool({ connectionString: url })
  const servers: Array<{ close: (done: () => void) => void }> = []
  const answers: string[] = []
  const logged: string[] = []
  let clock = 0
  let mode: Mode = 'ok'
  const calls: string[] = []

  /** Every handler writes to a scratch table, then behaves as `mode` says, so a refusal's rollback can be seen. */
  const handlerFor = <D>(type: string, data: z.ZodType<D>): EventHandler<D> => ({
    type, data,
    handle: async (client: PoolClient, event) => {
      calls.push(event.id)
      await client.query('INSERT INTO c0_handler_writes(event_id) VALUES($1)', [event.id])
      if (mode === 'fail') throw new Error('transient')
      if (mode === 'sql') await client.query('SELECT * FROM c0_no_such_table')
      if (mode === 'reject') throw new EventRejected('stale_customer')
      if (mode === 'slow') await new Promise(resolve => setTimeout(resolve, 150))
    },
  })
  const allHandlers = [
    ...['subscription.created', 'subscription.updated', 'subscription.ended'].map(type => handlerFor(type, subscriptionSnapshotSchema)),
    handlerFor('finance.invoice.paid', invoicePaidSchema),
  ]

  async function start(options: { handlers?: readonly EventHandler<any>[]; events?: boolean } = {}): Promise<string> {
    const server = createApp(pool, options.events === false ? baseConfig : config, { eventHandlers: options.handlers ?? allHandlers, eventsNow: () => clock }).listen(0, '127.0.0.1')
    await new Promise<void>((resolve) => server.once('listening', resolve))
    servers.push(server)
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('missing address')
    return `http://127.0.0.1:${address.port}`
  }

  async function send(origin: string, body: string | Buffer, headers: Record<string, string> = {}, method = 'POST', path = LIWAN_EVENTS_PATH): Promise<Answer> {
    const res = await fetch(origin + path, { method, headers: { 'content-type': 'application/json', ...headers }, body: method === 'GET' ? undefined : typeof body === 'string' ? body : new Uint8Array(body) })
    const text = await res.text()
    answers.push(text)
    return { status: res.status, body: text ? JSON.parse(text) : undefined, text, cacheControl: res.headers.get('cache-control') }
  }
  /** Delivers a fixture as the Liwan instance would, at its own t. */
  const deliver = (origin: string, item: EventFixture) => {
    clock = item.signed.t
    return send(origin, item.signed.body, { 'liwan-signature': item.signed.header })
  }
  /** Signs a body the test builds, at the clock of the first fixture. */
  const deliverBody = (origin: string, body: string | Buffer) => {
    clock = FIXTURES[0]!.signed.t
    return send(origin, body, { 'liwan-signature': signatureHeader(FIXTURE_SECRET, clock, body) })
  }
  const rows = async () => (await pool.query('SELECT id::text,type,status,reason FROM received_events ORDER BY id')).rows
  const writes = async () => Number((await pool.query('SELECT count(*) FROM c0_handler_writes')).rows[0].count)

  beforeAll(async () => {
    for (const method of ['error', 'log', 'warn', 'info'] as const) {
      vi.spyOn(console, method).mockImplementation((...args: unknown[]) => { logged.push(format(...args)) })
    }
    await migrate(pool)
    await pool.query('CREATE TABLE IF NOT EXISTS c0_handler_writes(event_id uuid NOT NULL)')
  })
  beforeEach(async () => {
    await pool.query('TRUNCATE received_events, c0_handler_writes')
    mode = 'ok'
    calls.length = 0
  })
  afterAll(async () => {
    for (const server of servers) await new Promise<void>((resolve) => server.close(() => resolve()))
    await pool.query('DROP TABLE IF EXISTS c0_handler_writes')
    // The receiver prunes in the background; give a pending prune its turn before the pool closes.
    await new Promise(resolve => setTimeout(resolve, 50))
    await pool.end()
    vi.restoreAllMocks()
  })

  it('answers 200 to every fixture, handles the known types and records the provisional one as ignored', async () => {
    const origin = await start()
    for (const item of FIXTURES) expect(await deliver(origin, item)).toMatchObject({ status: 200, body: { received: true }, cacheControl: 'no-store' })
    expect(await rows()).toEqual(FIXTURES.map(item => ({ id: item.event.id, type: item.event.type, status: item.event.type === 'crm.lead.created' ? 'ignored' : 'handled', reason: null })).sort((a, b) => (a.id < b.id ? -1 : 1)))
    expect(calls).toHaveLength(4)
  })

  it('treats a redelivery of a handled id as a duplicate, also after a restart', async () => {
    const created = fixture('subscription.created')
    const origin = await start()
    expect((await deliver(origin, created)).body).toEqual({ received: true })
    expect((await deliver(origin, created)).body).toEqual({ received: true, duplicate: true })
    const restarted = await start()
    expect(await deliver(restarted, created)).toMatchObject({ status: 200, body: { received: true, duplicate: true } })
    expect(calls).toEqual([created.event.id])
    expect(await writes()).toBe(1)
  })

  it('records an unknown type as ignored and processes it once a handler is registered', async () => {
    const paid = fixture('finance.invoice.paid')
    expect((await deliver(await start({ handlers: [] }), paid)).body).toEqual({ received: true })
    expect(await rows()).toEqual([{ id: paid.event.id, type: paid.event.type, status: 'ignored', reason: null }])
    expect((await deliver(await start(), paid)).body).toEqual({ received: true })
    expect(await rows()).toEqual([{ id: paid.event.id, type: paid.event.type, status: 'handled', reason: null }])
  })

  it('answers 503 and records nothing when the handler fails, then handles the redelivery', async () => {
    const origin = await start()
    const updated = fixture('subscription.updated')
    mode = 'fail'
    expect(await deliver(origin, updated)).toMatchObject({ status: 503, body: { code: 'unavailable', message: 'Event could not be processed' } })
    expect(await rows()).toEqual([])
    expect(await writes()).toBe(0)
    expect(logged.some(line => line.includes(`liwan event failed: id=${updated.event.id} type=subscription.updated error=Error`))).toBe(true)
    mode = 'ok'
    expect((await deliver(origin, updated)).status).toBe(200)
    expect(await rows()).toEqual([{ id: updated.event.id, type: updated.event.type, status: 'handled', reason: null }])
  })

  it('answers 503 and records nothing when the handler hits a database error, then handles the redelivery', async () => {
    const origin = await start()
    const paid = fixture('finance.invoice.paid')
    mode = 'sql'
    expect(await deliver(origin, paid)).toMatchObject({ status: 503, body: { code: 'unavailable', message: 'Event could not be processed' } })
    expect(await rows()).toEqual([])
    expect(await writes()).toBe(0)
    mode = 'ok'
    expect((await deliver(origin, paid)).body).toEqual({ received: true })
    expect(await rows()).toEqual([{ id: paid.event.id, type: paid.event.type, status: 'handled', reason: null }])
  })

  it('records a permanent refusal as rejected, rolls back the handler writes, and processes it again on redelivery', async () => {
    const origin = await start()
    const ended = fixture('subscription.ended')
    mode = 'reject'
    expect(await deliver(origin, ended)).toMatchObject({ status: 200, body: { received: true } })
    expect(await rows()).toEqual([{ id: ended.event.id, type: ended.event.type, status: 'rejected', reason: 'stale_customer' }])
    expect(await writes()).toBe(0)
    mode = 'ok'
    expect((await deliver(origin, ended)).body).toEqual({ received: true })
    expect(await rows()).toEqual([{ id: ended.event.id, type: ended.event.type, status: 'handled', reason: null }])
    expect(await writes()).toBe(1)
  })

  it('records data that fails the handler schema as rejected without running the handler', async () => {
    const event = fixture('subscription.created').event
    const { covered_until: _dropped, ...data } = event.data
    expect((await deliverBody(await start(), JSON.stringify({ ...event, data }))).body).toEqual({ received: true })
    expect(await rows()).toEqual([{ id: event.id, type: event.type, status: 'rejected', reason: 'invalid_data' }])
    expect(calls).toEqual([])
  })

  it('records an invalid envelope whose type holds a NUL character as rejected with an empty type', async () => {
    const origin = await start()
    const event = fixture('subscription.created').event
    expect(await deliverBody(origin, JSON.stringify({ ...event, type: 'a\u0000b' }))).toMatchObject({ status: 200, body: { received: true } })
    expect(await rows()).toEqual([{ id: event.id, type: '', status: 'rejected', reason: 'invalid_envelope' }])
  })

  it('records an invalid envelope with a valid id as rejected, and keeps nothing for one without an id or for non-JSON', async () => {
    const origin = await start()
    const event = fixture('subscription.created').event
    expect((await deliverBody(origin, JSON.stringify({ ...event, version: 2 }))).body).toEqual({ received: true })
    expect(await rows()).toEqual([{ id: event.id, type: event.type, status: 'rejected', reason: 'invalid_envelope' }])
    await pool.query('TRUNCATE received_events')
    expect((await deliverBody(origin, JSON.stringify({ ...event, id: 'not-an-id' }))).body).toEqual({ received: true })
    expect((await deliverBody(origin, 'not json {')).body).toEqual({ received: true })
    expect((await deliverBody(origin, Buffer.from([0x7b, 0xff, 0x7d]))).body).toEqual({ received: true })
    expect(await rows()).toEqual([])
    expect(logged).toContain('[control-plane] liwan event rejected: invalid_json')
    expect(calls).toEqual([])
  })

  it('refuses every signature failure with the same 401 and no detail', async () => {
    const origin = await start()
    const item = fixture('subscription.created')
    const { body, header, t } = item.signed
    clock = t
    const refusals = [
      await send(origin, body, {}),
      await send(origin, body, { 'liwan-signature': header.replace(/v1=./, 'v1=0') }),
      await send(origin, body, { 'liwan-signature': 'garbage' }),
      await send(origin, body.replace('"sequence":101', '"sequence":102'), { 'liwan-signature': header }),
      await send(origin, body, { 'liwan-signature': signatureHeader('whsec_another_secret_of_enough_length', t, body) }),
    ]
    clock = t + 301
    refusals.push(await send(origin, body, { 'liwan-signature': header }))
    clock = t - 301
    refusals.push(await send(origin, body, { 'liwan-signature': header }))
    for (const refusal of refusals) expect(refusal).toEqual({ status: 401, body: UNAUTHORIZED, text: JSON.stringify(UNAUTHORIZED), cacheControl: 'no-store' })
    expect(await rows()).toEqual([])
  })

  it('refuses two Liwan-Signature headers, which Node joins into one malformed value', async () => {
    const origin = await start()
    const { body, header, t } = fixture('subscription.created').signed
    clock = t
    const answer = await new Promise<{ status: number; text: string }>((resolve, reject) => {
      const req = request(`${origin}${LIWAN_EVENTS_PATH}`, { method: 'POST', headers: { 'content-type': 'application/json', 'liwan-signature': [header, header] } }, (res) => {
        let text = ''
        res.setEncoding('utf8').on('data', (chunk: string) => { text += chunk }).on('end', () => resolve({ status: res.statusCode ?? 0, text }))
      })
      req.on('error', reject)
      req.end(body)
    })
    answers.push(answer.text)
    expect(answer).toEqual({ status: 401, text: JSON.stringify(UNAUTHORIZED) })
    expect(await rows()).toEqual([])
  })

  it('never reaches the vendor path: a vendor-signed request with a bad Liwan signature is still 401 unauthorized', async () => {
    const origin = await start()
    const { body, t } = fixture('subscription.created').signed
    clock = t
    const vendor = signServiceRequest({ method: 'POST', path: LIWAN_EVENTS_PATH, body, actor: 1, issuer, key })
    expect(await send(origin, body, { ...vendor, 'liwan-signature': `t=${t},v1=${'0'.repeat(64)}` })).toMatchObject({ status: 401, body: UNAUTHORIZED })
  })

  it('answers like an unknown path when the keys are unset or the method is not POST', async () => {
    const off = await start({ events: false })
    const item = fixture('subscription.created')
    const unknown = await send(off, '', {}, 'GET', '/unknown')
    expect(unknown).toMatchObject({ status: 404, body: NOT_FOUND })
    clock = item.signed.t
    expect(await send(off, item.signed.body, { 'liwan-signature': item.signed.header })).toEqual(unknown)
    expect(await send(await start(), '', {}, 'GET')).toEqual(unknown)
    expect(await rows()).toEqual([])
  })

  it('reads a body of up to 64 KiB and refuses a larger one with 413', async () => {
    expect(LIWAN_EVENTS_BODY_LIMIT).toBe(64 * 1024)
    const origin = await start()
    expect((await deliverBody(origin, Buffer.alloc(LIWAN_EVENTS_BODY_LIMIT, 0x20))).status).toBe(200)
    expect((await deliverBody(origin, Buffer.alloc(LIWAN_EVENTS_BODY_LIMIT + 1, 0x20))).status).toBe(413)
  })

  it('runs the handler once for two concurrent deliveries of the same id', async () => {
    const origin = await start()
    const created = fixture('subscription.created')
    mode = 'slow'
    clock = created.signed.t
    const both = await Promise.all([1, 2].map(() => send(origin, created.signed.body, { 'liwan-signature': created.signed.header })))
    expect(both.map(answer => answer.status)).toEqual([200, 200])
    expect(both.map(answer => answer.body)).toEqual(expect.arrayContaining([{ received: true }, { received: true, duplicate: true }]))
    expect(calls).toEqual([created.event.id])
  })

  it('prunes rows older than 35 days after a verified request', async () => {
    await pool.query("INSERT INTO received_events(id,type,status,received_at) VALUES('00000000-0000-4000-8000-000000000001','subscription.created','handled',now() - interval '36 days'),('00000000-0000-4000-8000-000000000002','subscription.created','handled',now() - interval '34 days')")
    await deliver(await start(), fixture('finance.invoice.paid'))
    await vi.waitFor(async () => expect((await rows()).map(row => row.id)).not.toContain('00000000-0000-4000-8000-000000000001'))
    expect((await rows()).map(row => row.id)).toContain('00000000-0000-4000-8000-000000000002')
  })

  // Last, so it sees every answer and log line of the suite.
  it('never shows the secret in an answer or a log line', () => {
    expect(answers.length).toBeGreaterThan(20)
    expect(logged.length).toBeGreaterThan(0)
    for (const text of [...answers, ...logged]) expect(text).not.toContain(FIXTURE_SECRET)
  })
})
