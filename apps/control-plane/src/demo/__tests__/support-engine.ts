import { randomUUID } from 'node:crypto'
import { chmod, mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool, type PoolClient } from 'pg'
import type { Config } from '../../config.js'
import { migrate, transaction } from '../../db.js'
import type { SharedRuntimeConfig } from '../../shared/runtime-config.js'
import { codeDigest, demoKeys, emailKey, proofKey } from '../crypto.js'
import { createDemoEngine, DemoEffectFailure, type DemoEffects, type LeadDelivery } from '../scheduler.js'
import { allocate, type VerifyOutcome } from '../service.js'
import type { DemoSettings } from '../settings.js'
import { seedDemoCrmReady } from './support-surface.js'
import { endSession, type EndReason } from '../transitions.js'

// A demo engine on a scratch database: real rows, a real registry file, and a pretend host whose databases live in a set.

export const url = process.env.CONTROL_TEST_DATABASE_URL
if (url && !/^liwan_control_scratch_[a-z0-9_]+$/.test(new URL(url).pathname.slice(1))) throw new Error('scratch control DB required')

export const SETTINGS: DemoSettings = {
  secret: 'synthetic-demo-secret-'.repeat(3), maxConcurrent: 3, cooldownDays: 30, mailDailyLimit: 300,
  crmUrl: 'https://liwan.example.test', crmKey: 'synthetic-site-key', crmQuoteKey: 'synthetic-quote-key',
}
export const KEYS = demoKeys(SETTINGS.secret)
export const DOMAIN = 'demo.example.test'
export const VISITOR = { name: 'Sara Visitor', company: 'Visitor Trading Co', mobile: '+966500000001', pageUrl: 'https://site.example.test/visitor-page' }
const CONTEXT = { keys: KEYS, settings: SETTINGS, domainSuffix: DOMAIN }

export async function resetDemo(pool: Pool): Promise<void> {
  await pool.query('TRUNCATE demo_requests CASCADE')
  await pool.query('TRUNCATE demo_codes, demo_deliveries')
  await pool.query('UPDATE demo_registry_state SET revision=0, lease_holder=NULL, lease_until=NULL')
  await pool.query("DELETE FROM commercial_outbox WHERE kind LIKE 'demo.%'")
  await seedDemoCrmReady(pool, SETTINGS)
}

export async function openDemoDatabase(): Promise<Pool> {
  const pool = new Pool({ connectionString: url })
  await migrate(pool)
  await resetDemo(pool)
  return pool
}

let leads = 0
/** A form the CRM accepted, on a lead of its own unless one is named. */
export async function acceptedRequest(pool: Pool, email = `${randomUUID()}@visitor.example.test`, leadId = ++leads): Promise<{ requestId: string; email: string }> {
  const requestId = randomUUID()
  await pool.query(
    `INSERT INTO demo_requests(id, email_key, name, company, email, mobile, lang, page_url, intake_state, lead_id) VALUES($1, $2, $3, $4, $5, $6, 'ar', $7, 'received', $8)`,
    [requestId, emailKey(KEYS, email), VISITOR.name, VISITOR.company, email, VISITOR.mobile, VISITOR.pageUrl, leadId])
  return { requestId, email }
}
/** Fixture for an independently verified email plus its request-bound SMS code; lifecycle tests begin after the public proof flow. */
export async function storeCode(pool: Pool, email: string, code = '123456', requestId?: string): Promise<void> {
  const requests = (await pool.query<{ id: string; mobile: string }>('SELECT id,mobile FROM demo_requests WHERE lower(email)=lower($1) AND purged_at IS NULL AND ($2::uuid IS NULL OR id=$2)', [email, requestId ?? null])).rows
  for (const request of requests) {
    const key = proofKey(KEYS, request.id, 'sms', request.mobile)
    await pool.query('UPDATE demo_requests SET email_verified_at=now(), verified_at=NULL WHERE id=$1', [request.id])
    await pool.query(`INSERT INTO demo_codes(request_id,channel,recipient_key,code_digest,expires_at) VALUES($1,'sms',$2,$3,now() + interval '10 minutes')
      ON CONFLICT (request_id,channel) DO UPDATE SET code_digest=excluded.code_digest,attempts=0,expires_at=excluded.expires_at`,
      [request.id, key, codeDigest(KEYS, key, code)])
  }
}
export async function verifyCode(pool: Pool, request: { requestId: string; email: string }, options: { code?: string; settings?: Partial<DemoSettings> } = {}): Promise<VerifyOutcome> {
  const { requestId, email } = request
  const mobile = (await pool.query<{ mobile: string | null }>('SELECT mobile FROM demo_requests WHERE id=$1', [requestId])).rows[0]?.mobile ?? VISITOR.mobile
  return allocate(pool, { ...CONTEXT, settings: { ...SETTINGS, ...options.settings } },
    { requestId, email, mobile, emailKey: emailKey(KEYS, email), codeDigest: codeDigest(KEYS, proofKey(KEYS, requestId, 'sms', mobile), options.code ?? '123456') })
}
export type StartedDemo = { requestId: string; email: string; sessionId: string; statusSecret: string }
/** A form, its code and the right answer to it. */
export const startDemo = async (pool: Pool, email?: string): Promise<StartedDemo> => demoFrom(pool, await acceptedRequest(pool, email))
/** The demo a form gets for the right code. */
export async function demoFrom(pool: Pool, request: { requestId: string; email: string }): Promise<StartedDemo> {
  await storeCode(pool, request.email)
  const outcome = await verifyCode(pool, request)
  if (outcome.outcome !== 'preparing') throw new Error(`expected a demo, got ${outcome.outcome}`)
  return { ...request, sessionId: outcome.sessionId, statusSecret: outcome.statusSecret }
}

export type SessionRow = {
  id: string; slug: string; host: string; tenant_id: string; database_name: string; state: string; end_reason: string | null; registry_published: boolean
  database_verified_at: Date | null; expires_at: Date; applied_expires_at: Date | null; failures: number; last_error: string | null; dropped_at: Date | null; next_attempt_at: Date
}
export const sessionRow = async (pool: Pool, id: string): Promise<SessionRow> => (await pool.query<SessionRow>('SELECT * FROM demo_sessions WHERE id=$1', [id])).rows[0]!
export const handoffRows = async (pool: Pool, sessionId: string) => (await pool.query<{ id: string; purpose: string; state: string; boxes: number }>(
  'SELECT id, purpose, state, num_nonnulls(credentials_box, enter_token_box) AS boxes FROM demo_handoffs WHERE session_id=$1 ORDER BY created_at, purpose', [sessionId])).rows
export const claimOf = async (pool: Pool, sessionId: string): Promise<'open' | 'revoked' | 'none'> => {
  const row = (await pool.query<{ revoked_at: Date | null }>('SELECT revoked_at FROM demo_claims WHERE session_id=$1', [sessionId])).rows[0]
  return row ? row.revoked_at ? 'revoked' : 'open' : 'none'
}
/** The local lifecycle state; this bookkeeping never becomes an outbound CRM reference. */
export const localReference = async (pool: Pool, requestId: string): Promise<string | null> => (await pool.query<{ state: string | null }>(
  'SELECT reference_state AS state FROM demo_requests WHERE id=$1', [requestId])).rows[0]?.state ?? null
/** Historical reference jobs, used only to assert no new lifecycle export is queued. */
export const queuedReferences = async (pool: Pool, requestId: string): Promise<string[]> => (await pool.query<{ dedupe_key: string }>(
  "SELECT dedupe_key FROM commercial_outbox WHERE kind='demo.reference' AND aggregate_id=$1 ORDER BY created_at, dedupe_key", [requestId])).rows.map(row => row.dedupe_key.split(':')[0]!)
/** Moves a whole demo back in time. */
export const ageSession = (pool: Pool, sessionId: string, interval: string) => pool.query(
  `UPDATE demo_sessions SET created_at = created_at - $2::interval, expires_at = expires_at - $2::interval, applied_expires_at = applied_expires_at - $2::interval,
   dropped_at = dropped_at - $2::interval WHERE id=$1`, [sessionId, interval])
export const retryNow = (pool: Pool) => pool.query('UPDATE demo_sessions SET next_attempt_at=now()')
export const lapseLease = (pool: Pool) => pool.query("UPDATE demo_registry_state SET lease_until=clock_timestamp() - interval '1 second' WHERE lease_holder IS NOT NULL")
export const endDemo = (pool: Pool, sessionId: string, reason: EndReason, revokeClaim = false) => transaction(pool, client => endSession(client, sessionId, { reason, revokeClaim }))

/** Holds the allocation lock until the returned function is called. */
export async function holdAllocation(pool: Pool): Promise<() => Promise<void>> {
  const client = await pool.connect()
  await client.query("BEGIN; SELECT pg_advisory_xact_lock(hashtextextended('demo-allocation', 0))")
  return async () => { await client.query('COMMIT'); client.release() }
}
/** Returns once that many sessions of this database wait for a lock. */
export async function lockWaiters(pool: Pool, waiting: number, timeoutMs = 5_000): Promise<void> {
  const deadline = performance.now() + timeoutMs
  while (performance.now() < deadline) {
    const { rowCount } = await pool.query(
      'SELECT 1 FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid WHERE NOT l.granted AND a.datname = current_database()')
    if (rowCount === waiting) return
    await new Promise(resolve => setTimeout(resolve, 5))
  }
  throw new Error(`no ${waiting} sessions wait for a lock`)
}

export type Moment = 'clone' | 'rotate' | 'extend' | 'drop'
/** The host behind the effect gate. */
export class PretendHost {
  readonly databases = new Map<string, { expiresAt: string; password: string }>()
  readonly calls: string[] = []
  readonly cloned: Parameters<DemoEffects['clone']>[0][] = []
  /** Runs before an effect does anything; throwing makes it fail without a change. */
  before: (moment: Moment, database: string) => Promise<void> | void = () => {}
  /** Runs once the effect has changed the host, before its answer is given. */
  after: (moment: Moment, database: string) => Promise<void> | void = () => {}
  private passwords = 0

  constructor(readonly stateDir: string) {}
  get registryPath(): string { return join(this.stateDir, 'demo-registry', 'registry.json') }
  get runtime(): SharedRuntimeConfig {
    return { schemaVersion: 1, projectName: 'liwan-saas-demotest', composeFile: join(this.stateDir, 'compose.yml'), envFile: join(this.stateDir, 'env'), stateDir: this.stateDir, domainSuffix: DOMAIN }
  }
  classification(database: string): string { return join(this.stateDir, 'classifications', `${database}.json`) }
  async publishedHosts(): Promise<string[]> {
    try { return (JSON.parse(await readFile(this.registryPath, 'utf8')) as { targets: { host: string }[] }).targets.map(target => target.host) }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') return []; throw error }
  }
  /** What a release drain does to a demo behind the engine's back. */
  async loseDatabase(database: string): Promise<void> {
    this.databases.delete(database)
    await rm(this.classification(database), { force: true })
  }
  resetRegistry(): Promise<void> { return writeFile(this.registryPath, '{"schemaVersion":1,"snapshotRevision":0,"targets":[]}') }

  readonly effects: DemoEffects = {
    clone: input => this.run('clone', input.database, async () => {
      if (this.databases.has(input.database)) throw new DemoEffectFailure('demo_database_exists', true)
      this.cloned.push(input)
      await writeFile(this.classification(input.database), '{}')
      return { login: input.login, ...this.newPassword(input.database, input.expiresAt) }
    }),
    rotate: database => this.run('rotate', database, () => ({ login: 'demo-admin', ...this.newPassword(database, this.existing(database).expiresAt) })),
    extend: (database, expiresAt) => this.run('extend', database, () => { this.existing(database).expiresAt = expiresAt }),
    drop: database => this.run('drop', database, () => this.loseDatabase(database)),
  }
  private existing(database: string) {
    const found = this.databases.get(database)
    if (!found) throw new DemoEffectFailure('demo_database_missing', true)
    return found
  }
  private newPassword(database: string, expiresAt: string) {
    const password = `synthetic-password-${++this.passwords}`
    this.databases.set(database, { expiresAt, password })
    return { password, deviceToken: `synthetic-device-${this.passwords}` }
  }
  private async run<T>(moment: Moment, database: string, change: () => T | Promise<T>): Promise<T> {
    this.calls.push(moment)
    await this.before(moment, database)
    const answer = await change()
    await this.after(moment, database)
    return answer
  }
}
export async function pretendHost(): Promise<PretendHost> {
  const stateDir = await realpath(await mkdtemp(join(tmpdir(), 'liwan-demo-engine-')))
  await mkdir(join(stateDir, 'demo-registry'))
  await chmod(join(stateDir, 'demo-registry'), 0o775)
  await mkdir(join(stateDir, 'classifications'))
  return new PretendHost(stateDir)
}

export type EngineOptions = { settings?: DemoSettings | null; registryPath?: string; signal?: AbortSignal; leadDelivery?: LeadDelivery; raiseAlert?: (code: 'drop_failing', detail: string) => Promise<void>; log?: (message: string) => void }
/** A fresh worker process. Its first tick always looks for missing databases and sweeps. */
export const engineOf = (pool: Pool, host: PretendHost, options: EngineOptions = {}) => createDemoEngine({
  pool, config: { demoRegistryPath: options.registryPath } as Config, runtime: host.runtime, settings: options.settings === null ? undefined : options.settings ?? SETTINGS,
  signal: options.signal ?? new AbortController().signal, effects: host.effects, leadDelivery: options.leadDelivery, raiseAlert: options.raiseAlert, log: options.log ?? (() => {}),
})
/** Ticks of one process until nothing is due any more. */
export async function runUntilIdle(pool: Pool, host: PretendHost, options: EngineOptions = {}, ticks = 6): Promise<void> {
  const engine = engineOf(pool, host, options)
  for (let tick = 0; tick < ticks; tick++) await engine.tick()
}

/** A database connection of a process that dies: after `die`, or before statement number `diesBefore`, nothing it sends arrives any more. */
export class MortalPool {
  readonly pool: Pool
  statements = 0
  private dead = false
  constructor(private readonly diesBefore = Infinity) {
    this.pool = new Pool({ connectionString: url, max: 4 })
    const connect = this.pool.connect.bind(this.pool)
    const query = this.pool.query.bind(this.pool)
    this.pool.query = ((...args: unknown[]) => this.gate(() => Reflect.apply(query, this.pool, args))) as Pool['query']
    // pool.query() checks a client out through the callback form; it is gated as a whole.
    const checkOut = async (): Promise<PoolClient> => {
      const client = await connect()
      const send = Object.getPrototypeOf(client).query as (...args: unknown[]) => unknown
      client.query = ((...args: unknown[]) => this.gate(() => Reflect.apply(send, client, args))) as PoolClient['query']
      const release = client.release.bind(client)
      client.release = error => { client.query = send as PoolClient['query']; release(error) }
      return client
    }
    this.pool.connect = ((callback?: Parameters<Pool['connect']>[0]) => callback ? connect(callback) : checkOut()) as Pool['connect']
  }
  get died(): boolean { return this.dead }
  die(): void { this.dead = true }
  private gate(send: () => unknown): Promise<unknown> {
    if (++this.statements >= this.diesBefore) this.dead = true
    return this.dead ? Promise.reject(new Error('the process is dead')) : Promise.resolve(send())
  }
}
