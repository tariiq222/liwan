import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { Pool } from 'pg'
import { demoSignedBody, type DemoAction } from '@liwan/commercial-contracts'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { demoHandler } from '../../../apps/control-plane/src/demo/http.js'
import { createDemoEngine } from '../../../apps/control-plane/src/demo/scheduler.js'
import { createDemoCrmReadiness } from '../../../apps/control-plane/src/demo/crm-readiness.js'
import type { CrmReadiness } from '../../../apps/control-plane/src/demo/crm-client.js'
import { createLeadDelivery } from '../../../apps/control-plane/src/demo/lead-delivery.js'
import type { DemoSettings } from '../../../apps/control-plane/src/demo/settings.js'
import type { Config } from '../../../apps/control-plane/src/config.js'
import { assertLabDatabase, labConnection, MAX_HELD, MAX_VISITORS, trialInput } from './guards.js'
import { simulatedEffects } from './simulated-effects.js'

const connectionString = labConnection(process.env)
if (Number(process.versions.node.split('.')[0]) < 22) throw new Error('node_22_required')
// No transport adapter may silently acquire a network implementation in this isolated bundle.
globalThis.fetch = async () => { throw new Error('lab_external_transport_refused') }
const pool = new Pool({ connectionString, max: 4, connectionTimeoutMillis: 3_000, statement_timeout: 10_000,
  idle_in_transaction_session_timeout: 15_000, application_name: 'liwan-isolated-demo-lab' })
pool.on('error', () => { console.error('lab_database_connection_failed'); process.exitCode = 1 })
await assertLabDatabase(pool)
const exclusive = await pool.connect()
if (!(await exclusive.query("SELECT pg_try_advisory_lock(hashtextextended('isolated-ovh-demo-lab-runtime',0)) AS held")).rows[0].held) throw new Error('lab_runtime_already_running')
const stateDir = await mkdtemp('/tmp/liwan-demo-lab-')
await mkdir(join(stateDir, 'demo-registry'))
await mkdir(join(stateDir, 'classifications'))
const service = { issuer: 'isolated-demo-lab', key: randomBytes(32).toString('hex') }
const settings: DemoSettings = { secret: randomBytes(32).toString('hex'), maxConcurrent: 3, cooldownDays: 30, mailDailyLimit: 40,
  crmUrl: 'https://crm.example.test', crmKey: 'synthetic-registration-only', crmQuoteKey: 'synthetic-quote-only' }
const counts = { registrations: 0, quotes: 0, email: 0, sms: 0, verified: 0, entry: 0 }
const channel = { email: '', sms: '' }
const leads = new Map<string, number>()
const syntheticEmail = (email: string) => /^[a-z0-9-]+@company\.example\.test$/.test(email)
const crm = {
  async readiness(key: string): Promise<CrmReadiness> {
    assert.ok(key === settings.crmKey || key === settings.crmQuoteKey, 'lab_crm_key_refused')
    return { company_id: 1, intake_id: key === settings.crmKey ? 1 : 2, submission_purpose: key === settings.crmKey ? 'registration' : 'quote' }
  },
  async submitLead(key: string, form: { email: string; sales_request?: unknown }): Promise<number> {
    if (!syntheticEmail(form.email)) throw new Error('lab_visitor_refused')
    if (form.sales_request) { assert.equal(key, settings.crmQuoteKey); counts.quotes++ }
    else { assert.equal(key, settings.crmKey); counts.registrations++ }
    if (!leads.has(form.email)) leads.set(form.email, leads.size + 1)
    return leads.get(form.email)!
  },
}
const abort = new AbortController()
const readiness = createDemoCrmReadiness({ pool, crm, settings })
await readiness.clear()
assert.equal(await readiness.verify(abort.signal), true, 'lab_crm_pair_refused')
const handler = demoHandler(pool, { service, settings, domainSuffix: () => 'demo.example.test', crm,
  mail: { async send(message) { if (!syntheticEmail(message.to)) throw new Error('lab_visitor_refused'); channel.email = message.subject.slice(0, 6); counts.email++; return { accepted: true, provider_message_id: 'synthetic-only' } } },
  sms: async (recipient, code) => { if (!/^\+96650000\d{4}$/.test(recipient)) throw new Error('lab_visitor_refused'); channel.sms = code; counts.sms++; return true },
  humanCheck: async token => token === 'synthetic-lab-only', overLimit: () => false, bucket: address => address,
})
const host = simulatedEffects(stateDir)
const engine = () => createDemoEngine({ pool, config: {} as Config, runtime: {
  schemaVersion: 1, projectName: 'liwan-isolated-demo-lab', composeFile: join(stateDir, 'unused-compose'), envFile: join(stateDir, 'unused-env'), stateDir, domainSuffix: 'demo.example.test',
}, settings, signal: abort.signal, effects: host.effects,
  leadDelivery: createLeadDelivery({ pool, crm, settings, readiness }), log: () => { console.error('lab_worker_failed') },
})
let worker = engine()
let busy = false
let healthy = true
const tick = async () => {
  assert.equal(await readiness.verify(abort.signal), true, 'lab_crm_pair_refused')
  for (let n = 0; n < 6; n++) await worker.tick()
}
const call = async (action: DemoAction, body: unknown, tenant = '', address = '192.0.2.1') => {
  const raw = JSON.stringify(body)
  const headers = signServiceRequest({ method: 'POST', path: `/v1/customer/demo/${action}`, body: demoSignedBody(action, address, tenant, raw),
    actor: 'anonymous', anonymous: true, ...service })
  return handler(`/v1/customer/demo/${action}`, 'POST', raw, { ...headers, 'x-liwan-client-ip': address, ...(tenant ? { 'x-liwan-tenant': tenant } : {}) })
}
async function snapshot() {
  const sessions = (await pool.query<{ state: string; n: number }>('SELECT state,count(*)::int AS n FROM demo_sessions GROUP BY state ORDER BY state')).rows
  return { lab_only: true, status: healthy ? 'ok' : 'failed', busy, visitors: Number((await pool.query('SELECT count(*)::int AS n FROM demo_requests')).rows[0].n),
    sessions: Object.fromEntries(sessions.map(row => [row.state, row.n])), channels: { email: counts.email, sms: counts.sms },
    verification: counts.verified, entry: counts.entry, registration: counts.registrations, quote: counts.quotes, cleanup: sessions.find(row => row.state === 'dropped')?.n ?? 0, purged_visitors: Number((await pool.query('SELECT count(*)::int AS n FROM demo_requests WHERE purged_at IS NOT NULL')).rows[0].n), simulated_effects: { ...host.counts } }
}
async function trial(hold: boolean) {
  assert.equal(await readiness.verify(abort.signal), true, 'lab_crm_pair_refused')
  const before = await snapshot()
  if (before.visitors >= MAX_VISITORS) return { status: 429, data: { code: 'lab_volume_limit' } }
  if (hold && (await pool.query("SELECT count(*)::int AS n FROM demo_sessions WHERE dropped_at IS NULL")).rows[0].n >= MAX_HELD) return { status: 429, data: { code: 'lab_hold_limit' } }
  const number = before.visitors + 1
  const address = `192.0.2.${number}`
  const mobile = `+96650000${String(number).padStart(4, '0')}`
  const email = `${randomUUID()}@company.example.test`
  const start = await call('start', { name: 'Synthetic Lab Visitor', company: 'Synthetic Lab Company', email, mobile, lang: 'ar', turnstile_token: 'synthetic-lab-only' }, '', address)
  assert.equal(start.status, 200, 'lab_start_failed')
  const challenge = start.data as { challenge_id: string }
  assert.ok(challenge.challenge_id, 'lab_challenge_missing')
  const confirmed = await call('verify', { challenge_id: challenge.challenge_id, channel: 'email', code: channel.email }, '', address)
  assert.equal((confirmed.data as { outcome: string }).outcome, 'sms_required', 'lab_email_verification_failed')
  const verified = await call('verify', { challenge_id: challenge.challenge_id, channel: 'sms', code: channel.sms }, '', address)
  const demo = verified.data as { outcome: string; session_id: string; status_secret: string }
  assert.equal(demo.outcome, 'preparing', 'lab_sms_verification_failed')
  channel.email = ''; channel.sms = ''; counts.verified++
  await tick()
  const ready = await call('status', { session_id: demo.session_id, status_secret: demo.status_secret }, '', address)
  assert.equal((ready.data as { status: string }).status, 'ready', 'lab_provisioning_failed')
  const enter = (ready.data as { enter_url: string }).enter_url
  const token = enter.split('#token=')[1]
  const tenant = (await pool.query('SELECT tenant_id FROM demo_sessions WHERE id=$1', [demo.session_id])).rows[0].tenant_id as string
  const redeemed = await call('redeem', { token }, tenant, address)
  assert.equal(redeemed.status, 200, 'lab_entry_failed')
  // A second redemption must be refused by the real single-use handoff implementation.
  assert.equal((await call('redeem', { token }, tenant, address)).status, 400, 'lab_entry_replay_accepted')
  counts.entry++
  assert.equal((await call('quote', { company: 'Synthetic Lab Company', activity: 'Synthetic rehearsal', contact: 'registered' }, tenant, address)).status, 202, 'lab_quote_failed')
  await tick()
  assert.equal(counts.quotes, before.quote + 1, 'lab_quote_delivery_failed')
  if (!hold) {
    // Only this lab-generated session is aged. Normal worker sweep and drop/purge logic perform cleanup.
    await pool.query("UPDATE demo_sessions SET created_at=created_at-interval '25 hours',expires_at=expires_at-interval '25 hours',applied_expires_at=applied_expires_at-interval '25 hours' WHERE id=$1", [demo.session_id])
    worker = engine() // A new real worker performs its initial maintenance sweep immediately.
    await tick()
    const ended = (await pool.query('SELECT state,registry_published,dropped_at FROM demo_sessions WHERE id=$1', [demo.session_id])).rows[0]
    assert.equal(ended.state, 'dropped', 'lab_cleanup_failed')
    assert.equal(ended.registry_published, false, 'lab_registry_cleanup_failed')
    assert.ok(ended.dropped_at, 'lab_drop_missing')
    assert.equal((await pool.query('SELECT email IS NULL AND mobile IS NULL AND purged_at IS NOT NULL AS cleared FROM demo_requests WHERE id=$1', [challenge.challenge_id])).rows[0].cleared, true, 'lab_purge_failed')
  }
  return { status: 200, data: { outcome: hold ? 'held_for_natural_expiry' : 'completed', verification: 'email_and_sms_verified', provisioning: 'simulated_host_ready', entry: 'single_use_verified', quote: 'delivered_to_fake_crm',
    cleanup: hold ? 'awaiting_24h_worker_expiry' : 'expired_dropped_and_purged', counts: await snapshot() } }
}
function answer(response: ServerResponse, status: number, body: unknown) {
  response.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' })
  response.end(JSON.stringify(body))
}
async function readBody(request: IncomingMessage): Promise<unknown> {
  let raw = ''
  for await (const chunk of request) { raw += chunk.toString(); if (Buffer.byteLength(raw) > 128) throw new Error('lab_body_too_large') }
  return JSON.parse(raw || '{}')
}
const server = createServer(async (request, response) => {
  try {
    if (request.url === '/health' && request.method === 'GET') { answer(response, healthy ? 200 : 503, await snapshot()); return }
    if (request.url !== '/lab/trial' || request.method !== 'POST') { answer(response, 404, { code: 'not_found' }); return }
    if (request.headers.origin || request.headers.cookie || !/^application\/json(?:;|$)/i.test(request.headers['content-type'] ?? '')) { answer(response, 403, { code: 'lab_private_request_required' }); return }
    if (busy) { answer(response, 429, { code: 'lab_busy' }); return }
    if (!healthy) { answer(response, 503, { code: 'lab_failed' }); return }
    busy = true
    try {
      let input: { hold: boolean }
      try { input = trialInput(await readBody(request)) } catch { answer(response, 400, { code: 'invalid_lab_request' }); return }
      const result = await trial(input.hold)
      answer(response, result.status, result.data)
    } finally { busy = false; channel.email = ''; channel.sms = '' }
  } catch { healthy = false; console.error('lab_rehearsal_failed'); answer(response, 503, { code: 'lab_rehearsal_failed' }) }
})
server.requestTimeout = 15_000
server.headersTimeout = 5_000
server.maxHeadersCount = 20
server.maxConnections = 8
const timer = setInterval(async () => {
  if (busy || !healthy) return
  busy = true
  try { await tick() } catch { healthy = false; console.error('lab_worker_failed') } finally { busy = false }
}, 5_000)
const stop = async () => { clearInterval(timer); abort.abort(); server.close(); exclusive.release(true); await pool.end(); await rm(stateDir, { recursive: true, force: true }) }
process.once('SIGTERM', () => { void stop().then(() => process.exit(0)) })
process.once('SIGINT', () => { void stop().then(() => process.exit(0)) })
server.listen(8080, '0.0.0.0', () => { console.log('isolated_demo_lab_ready') })
