import { readdir, readFile } from 'node:fs/promises'
import { Pool, type PoolClient } from 'pg'
import { paymentTokenKeyring } from './config.js'
import type { Keyring } from './shared/keyring.js'
import { decodeTokenDeletionBox, sealPaymentToken, sealTokenDeletion, TOKEN_DELETE_KIND } from './commercial/payment-token.js'

const CONNECTION_TIMEOUT_MS = 5_000
const POOL_SETUP_TIMEOUT_MS = 5_000
const STATEMENT_TIMEOUT_MS = 30_000
/** The longest one query on a pool may take to answer: a place in the pool, the new connection's setup and the statement itself. */
export const QUERY_LIMIT_MS = CONNECTION_TIMEOUT_MS + POOL_SETUP_TIMEOUT_MS + STATEMENT_TIMEOUT_MS
const MIGRATION_STATEMENT_TIMEOUT_MS = 10 * 60_000
// Backstop, not an effect limit: invitations hold a transaction during the 215 s API wait for a 200 s worker effect.
const IDLE_IN_TRANSACTION_TIMEOUT_MS = 300_000
const STATEMENT_CANCELED = '57014'
const DRIVER_READ_TIMEOUT = 'Query read timeout'

/** The driver can abandon a read without stopping the statement. Only the bounded setup query opts into this timeout. */
function withoutDriverQueryTimeout(dsn: string): string {
  const queryStart = dsn.indexOf('?')
  const fragmentStart = dsn.indexOf('#')
  const queryEnd = fragmentStart === -1 ? dsn.length : fragmentStart
  if (queryStart === -1 || queryStart >= queryEnd) return dsn
  const params = new URLSearchParams(dsn.slice(queryStart + 1, queryEnd))
  if (!params.has('query_timeout')) return dsn
  params.delete('query_timeout')
  return `${dsn.slice(0, queryStart)}${params.size ? `?${params}` : ''}${dsn.slice(queryEnd)}`
}

type Checkout = { failure: Promise<never>; error?: Error; discard?: boolean }
const checkouts = new WeakMap<PoolClient, Checkout>()

/** pg-pool's idle error listener is removed during checkout. A fatal event must reject work and poison the checkout, not crash Node. */
function guardCheckout(client: PoolClient): Checkout | undefined {
  if (!client.on) return // Minimal query fakes do not emit events.
  const active = checkouts.get(client)
  if (active) return active
  let reject!: (error: Error) => void
  const checkout: Checkout = { failure: new Promise((_, rejectError) => { reject = rejectError }) }
  void checkout.failure.catch(() => {}) // Direct checkouts rely on pg to reject their current/next query.
  const failed = (error: Error) => { checkout.error ??= error; reject(error) }
  const release = client.release.bind(client)
  const query = client.query
  const cancelled = (error: unknown) => {
    // A client-side read timeout leaves the statement running. Tell transaction() not to queue a rollback on this socket.
    if (error instanceof Error && error.message === DRIVER_READ_TIMEOUT) failed(error)
    // A server cancellation may have taken a session lock. Allow cleanup, but never reuse this session.
    if ((error as { code?: unknown } | null)?.code === STATEMENT_CANCELED) checkout.discard = true
  }
  client.query = ((...args: unknown[]) => {
    const last = args.length - 1
    const callback = args[last]
    // Never queue another statement behind a read the caller has abandoned.
    const failure = checkout.error
    if (failure) {
      if (typeof callback !== 'function') return Promise.reject(failure)
      queueMicrotask(() => callback(failure))
      return
    }
    if (typeof callback === 'function') args[last] = (error: unknown, ...values: unknown[]) => {
      cancelled(error)
      return callback(error, ...values)
    }
    const result = Reflect.apply(query, client, args)
    return result instanceof Promise ? result.catch(error => { cancelled(error); throw error }) : result
  }) as PoolClient['query']
  client.on('error', failed)
  client.release = (error) => {
    client.removeListener('error', failed)
    checkouts.delete(client)
    client.query = query
    release(checkout.error || checkout.discard ? true : error)
  }
  checkouts.set(client, checkout)
  return checkout
}

export function createPool(connectionString: string, { max, migration = false }: { max?: number; migration?: boolean } = {}): Pool {
  const statementTimeout = migration ? MIGRATION_STATEMENT_TIMEOUT_MS : STATEMENT_TIMEOUT_MS
  const pool = new Pool({
    connectionString: withoutDriverQueryTimeout(connectionString), max,
    connectionTimeoutMillis: CONNECTION_TIMEOUT_MS,
    // pg lets the DSN override startup options. Await the SETs before releasing a new connection to any caller.
    onConnect: async (client) => {
      // The SET has no server-side deadline yet. A failed hook makes pg-pool remove and close the client.
      const setup = {
        text: `SET statement_timeout = ${statementTimeout}; SET idle_in_transaction_session_timeout = ${IDLE_IN_TRANSACTION_TIMEOUT_MS}`,
        query_timeout: POOL_SETUP_TIMEOUT_MS,
      }
      try { await client.query(setup) }
      catch (error) {
        if (error instanceof Error && error.message === DRIVER_READ_TIMEOUT) {
          throw Object.assign(new Error('database session setup timed out', { cause: error }), { code: 'ETIMEDOUT' })
        }
        throw error
      }
    },
  })
  attachPoolErrorHandler(pool)
  const connect = pool.connect.bind(pool)
  const checkedConnect = (callback: Parameters<Pool['connect']>[0]) => connect((error, client, done) => {
    if (client) guardCheckout(client)
    callback(error, client, client?.release ?? done)
  })
  // Install the listener synchronously in pg-pool's callback, before the protocol can emit another event.
  pool.connect = ((callback?: Parameters<Pool['connect']>[0]) => callback ? checkedConnect(callback)
    : new Promise<PoolClient>((resolve, reject) => checkedConnect((error, client) => {
      if (client) resolve(client)
      else reject(error)
    }))) as Pool['connect']
  return pool
}

export function isTransientDatabaseError(error: unknown): boolean {
  if (!(error instanceof Error)) return false
  const candidate = error as Error & { code?: unknown }
  const stack = error.stack ?? ''
  if (candidate.code === undefined && error.constructor === Error) {
    // pg-pool replaces the original stack for promise callers; match its exact timeout errors.
    if (error.message === DRIVER_READ_TIMEOUT || error.message === 'timeout exceeded when trying to connect' || (error.message === 'Connection terminated due to connection timeout' && error.cause instanceof Error)) return true
    if (!('cause' in error) && error.message === 'Connection terminated unexpectedly' && stack.split('\n').some((line) => line.includes('at Connection.<anonymous>') && (line.includes('/pg/lib/client.js:') || line.includes('\\pg\\lib\\client.js:')))) return true
  }
  return typeof candidate.code === 'string' && (
    /^08[0-9A-Z]{3}$/.test(candidate.code) ||
    ['57P01', '57P02', '57P03', STATEMENT_CANCELED, '25P03', 'ECONNRESET', 'ECONNREFUSED', 'EPIPE', 'ETIMEDOUT'].includes(candidate.code)
  )
}

/** PostgreSQL rolled the transaction back because a concurrent one conflicted with it (deadlock 40P01, serialization failure 40001): nothing was written and the same request may be sent again. */
export function isConcurrencyAbort(error: unknown): boolean {
  const code = (error as { code?: unknown } | null)?.code
  return code === '40P01' || code === '40001'
}

export function attachPoolErrorHandler(pool: Pool, onError: (error: Error) => void = () => {
  console.error('[control-plane] database pool connection error')
}): void {
  pool.on('error', (error: Error) => {
    try { onError(error) } catch { /* never let logging recreate an unhandled pool error */ }
  })
}

const MIGRATIONS_DIRECTORY = new URL('./migrations/', import.meta.url)
const MIGRATION_FILE = /^schema_(\d{3})\.sql$/
/** The numbering skips 40 and 41: no such migration was ever written. */
const SKIPPED_VERSIONS: ReadonlySet<number> = new Set([40, 41])

/** Every migration in the folder, by version. Throws before anything is applied when the folder is not a clean 1..N sequence. */
export async function loadMigrations(directory: URL = MIGRATIONS_DIRECTORY): Promise<Map<number, string>> {
  const files = new Map<number, string>()
  for (const name of (await readdir(directory)).sort()) {
    if (name.startsWith('.')) continue
    const match = MIGRATION_FILE.exec(name)
    if (!match) throw new Error(`migrations folder holds ${name}, which is not named schema_NNN.sql`)
    const version = Number(match[1])
    if (version < 1) throw new Error(`migration ${name} has no valid version: numbering starts at 001`)
    files.set(version, name)
  }
  if (!files.has(1)) throw new Error('migrations folder has no schema_001.sql')
  const last = Math.max(...files.keys())
  for (let version = 1; version <= last; version++) {
    if (!files.has(version) && !SKIPPED_VERSIONS.has(version)) throw new Error(`migrations folder has no file for version ${version}: schema_${String(version).padStart(3, '0')}.sql is missing`)
  }
  const migrations = new Map<number, string>()
  for (const [version, name] of [...files].sort(([a], [b]) => a - b)) migrations.set(version, await readFile(new URL(name, directory), 'utf8'))
  return migrations
}

/**
 * An empty database is migrated only when this says `1`. `deploy/control-plane/ci-test.sh`, `test-local.sh` and
 * `run-local.sh` create their database empty and set it; a release sets it only on a host's first deploy, whose control
 * database is created by that release.
 */
export const ALLOW_EMPTY_DATABASE = 'CONTROL_ALLOW_EMPTY_DATABASE'

export interface MigrateOptions {
  /** Migrate a database that carries no applied migration. Default: the environment says it is a fresh test database. */
  allowEmptyDatabase?: boolean
}

/** The schema version the database carried before this migration and the one it carries after it. */
export interface MigrateResult {
  before: number | null
  after: number | null
}

/** Whether this database ever recorded a migration. Two statements, because a failed one would abort the transaction. */
const MIGRATIONS_TABLE_PRESENT = "SELECT to_regclass('schema_migrations') IS NOT NULL AS present"
const RECORDED_VERSION = 'SELECT max(version) AS version FROM schema_migrations'

/** The highest applied version, or null when no migration was ever applied here (no table, or an empty one). */
async function recordedVersion(client: PoolClient): Promise<number | null> {
  if (!(await client.query<{ present: boolean }>(MIGRATIONS_TABLE_PRESENT)).rows[0]?.present) return null
  const { rows } = await client.query<{ version: number | null }>(RECORDED_VERSION)
  const version = rows[0]?.version
  return version === null || version === undefined ? null : Number(version)
}

/**
 * Refuse a database this build cannot place. An empty one is only the fresh test database its creator declared; a
 * populated one must sit on a version this build wrote, because a version it does not know belongs to another build and
 * one newer than its newest migration was written by a release that already ran forward.
 */
function requireMigratable(before: number | null, migrations: Map<number, string>, allowEmptyDatabase: boolean): void {
  if (before === null) {
    if (allowEmptyDatabase) return
    throw new Error(`refusing to migrate an empty database: it holds no schema_migrations row. Set ${ALLOW_EMPTY_DATABASE}=1 only for a fresh test, CI or local database; a release never treats a served database as new`)
  }
  const newest = Math.max(...migrations.keys())
  if (before > newest) throw new Error(`refusing to migrate schema version ${before}: it is newer than this build's newest migration (${newest})`)
  if (!migrations.has(before)) throw new Error(`refusing to migrate schema version ${before}: this build has no such migration (known: 1..${newest}, without 40 and 41)`)
}

/** Only ciphertext is written during the conversion; the migration SQL converts its temporary hex encoding to bytea. */
async function sealExistingPaymentTokens(client: PoolClient): Promise<void> {
  type LegacyToken = { id: string; provider_token: string }
  let after: string | null = null
  let ring: Keyring | undefined
  for (;;) {
    const params: [string | null] = [after]
    const { rows } = await client.query<LegacyToken>(
      `SELECT id,provider_token FROM payment_methods
       WHERE provider_token IS NOT NULL AND ($1::uuid IS NULL OR id > $1) ORDER BY id LIMIT 500`, params)
    if (!rows.length) return
    // The ring is read here, once a text token is there to seal: a fresh or already-sealed database needs none, so the
    // migrator that holds only its own URL still runs.
    ring ??= paymentTokenKeyring(process.env)
    for (const { id, provider_token } of rows) {
      try {
        const { box, fingerprint } = sealPaymentToken(ring, id, provider_token)
        const result = await client.query('UPDATE payment_methods SET provider_token=$2,token_fingerprint=$3 WHERE id=$1', [id, box.toString('hex'), fingerprint])
        if (result.rowCount !== 1) throw new Error('expected one updated row')
      } catch {
        throw new Error(`could not seal provider_token for payment method ${id}; migration rolled back`)
      }
      after = id
    }
  }
}

async function sealExistingTokenDeletions(client: PoolClient): Promise<void> {
  type LegacyToken = { id: string; token: unknown }
  let after: string | null = null
  let ring: Keyring | undefined
  for (;;) {
    const params: [string, string | null] = [TOKEN_DELETE_KIND, after]
    const { rows } = await client.query<LegacyToken>(`SELECT id,payload->'token' AS token FROM commercial_outbox
      WHERE kind=$1 AND status='pending' AND payload ? 'token' AND ($2::uuid IS NULL OR id > $2)
      ORDER BY id LIMIT 500`, params)
    if (!rows.length) return
    for (const { id, token } of rows) {
      after = id
      if (decodeTokenDeletionBox(token)) continue
      try {
        if (typeof token !== 'string') throw new Error('expected a legacy token string')
        // The ring is read here, once a text token is there to seal: a fresh or already-sealed database needs none.
        ring ??= paymentTokenKeyring(process.env)
        const box = sealTokenDeletion(ring, id, token)
        const result = await client.query("UPDATE commercial_outbox SET payload=jsonb_set(payload,'{token}',$2::jsonb) WHERE id=$1", [id, JSON.stringify(box)])
        if (result.rowCount !== 1) throw new Error('expected one updated row')
      } catch {
        throw new Error(`could not seal payment token deletion outbox row ${id}; migration rolled back`)
      }
    }
  }
}

const PAYMENT_TOKEN_DATA_STEPS = [
  { marker: '\n-- data-step: seal-payment-tokens\n', run: sealExistingPaymentTokens },
  { marker: '\n-- data-step: seal-payment-token-deletions\n', run: sealExistingTokenDeletions },
]

export async function lockSchemaMigrations(client: PoolClient): Promise<void> {
  await client.query('SELECT pg_advisory_xact_lock(1397969233)')
}

/**
 * Applies every migration this build has and the database lacks, and returns the versions it moved between. Only the
 * migration command (`migrate.ts`, which connects as the owner role) calls it: the API, the workers and the admin CLI
 * never migrate, they refuse a database this build does not fit (`requireServingDatabase`).
 */
export async function migrate(pool: Pool, options: MigrateOptions = {}): Promise<MigrateResult> {
  const migrations = await loadMigrations()
  const allowEmptyDatabase = options.allowEmptyDatabase ?? process.env[ALLOW_EMPTY_DATABASE] === '1'
  return transaction(pool, async (client) => {
    await lockSchemaMigrations(client)
    const before = await recordedVersion(client)
    requireMigratable(before, migrations, allowEmptyDatabase)
    await client.query('CREATE TABLE IF NOT EXISTS schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
    let after = before
    for (const [version, body] of migrations) {
      if (!(await client.query(`SELECT version FROM schema_migrations WHERE version=${version}`)).rowCount) {
        const dataStep = PAYMENT_TOKEN_DATA_STEPS.find(({ marker }) => body.includes(marker))
        if (!dataStep) await client.query(body)
        else {
          const cut = body.indexOf(dataStep.marker)
          await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
          await client.query(body.slice(0, cut))
          await dataStep.run(client)
          await client.query(body.slice(cut + dataStep.marker.length))
          await client.query("SET LOCAL liwan.seal_payment_tokens = 'off'")
        }
        await client.query(`INSERT INTO schema_migrations(version) VALUES(${version})`)
        after = version
      }
    }
    return { before, after }
  })
}

/**
 * The migration command's own gate: it connects as the role that owns the database, never as a superuser. Objects that a
 * superuser creates belong to it, and the grants, default privileges and SECURITY DEFINER function of the schema would then
 * attach to the wrong role.
 */
export async function requireOwnerRole(pool: Pool): Promise<void> {
  const { rows } = await pool.query<{ role: string; database: string; superuser: boolean; owner: boolean }>(
    `SELECT r.rolname AS role, d.datname AS database, r.rolsuper AS superuser, d.datdba = r.oid AS owner
       FROM pg_roles r, pg_database d WHERE r.rolname = current_user AND d.datname = current_database()`)
  const session = rows[0]
  if (!session) throw new Error('the migration cannot identify its database role')
  if (session.superuser) throw new Error(`refusing to migrate as superuser role "${session.role}": the migration runs as the role that owns database "${session.database}"`)
  if (!session.owner) throw new Error(`refusing to migrate as role "${session.role}": it does not own database "${session.database}"`)
}

/**
 * The services run as the runtime role: not a superuser and not able to create databases, roles or replication, not
 * bypassing row security, owning no table of `public` and holding no `CREATE` on it. A session that can change the schema
 * or step around the row triggers (a superuser or owner URL) is refused at start, so there is no fallback to one.
 */
export async function requireRuntimeRole(pool: Pool): Promise<void> {
  const { rows } = await pool.query<{ role: string; superuser: boolean; createdb: boolean; createrole: boolean; replication: boolean; bypassrls: boolean; owns: boolean; creates: boolean }>(
    `SELECT r.rolname AS role, r.rolsuper AS superuser, r.rolcreatedb AS createdb, r.rolcreaterole AS createrole,
            r.rolreplication AS replication, r.rolbypassrls AS bypassrls,
            EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relowner = r.oid) AS owns,
            has_schema_privilege(r.oid, 'public', 'CREATE') AS creates
       FROM pg_roles r WHERE r.rolname = current_user`)
  const session = rows[0]
  if (!session) throw new Error('control database session role is unknown')
  const reasons = [
    session.superuser && 'superuser', session.createdb && 'createdb', session.createrole && 'createrole',
    session.replication && 'replication', session.bypassrls && 'bypassrls',
    session.owns && 'owns tables in public', session.creates && 'can create in public',
  ].filter(Boolean)
  if (reasons.length) throw new Error(`control database role "${session.role}" is not a runtime role (${reasons.join(', ')}): set CONTROL_DATABASE_URL to the runtime role, never the owner or a superuser`)
}

/**
 * Services require exactly this build's migration history. Unknown versions may have removed fields an older writer
 * still needs; holes are inconsistent history, not permission to replay old SQL. Only a clean older prefix gets migration instructions.
 */
export async function requireMigrated(pool: Pool | PoolClient): Promise<void> {
  const migrations = await loadMigrations()
  const present = (await pool.query<{ present: boolean }>(MIGRATIONS_TABLE_PRESENT)).rows[0]?.present
  const recorded = new Set(present ? (await pool.query<{ version: number }>('SELECT version FROM schema_migrations')).rows.map((row) => Number(row.version)) : [])
  const newest = Math.max(...migrations.keys())
  const unknown = [...recorded].filter((version) => !migrations.has(version)).sort((a, b) => a - b)
  if (unknown.length) {
    const subject = unknown.length === 1 ? `migration ${unknown[0]} is` : `migrations ${unknown.join(', ')} are`
    throw new Error(`refusing to serve control database: recorded ${subject} not in this build (newest ${newest}); use a matching build or restore its matching database snapshot`)
  }
  const at = recorded.size ? Math.max(...recorded) : 'empty'
  const missing = [...migrations.keys()].filter((version) => !recorded.has(version))
  const holes = missing.filter((version) => at !== 'empty' && version < at)
  if (holes.length) throw new Error(`refusing to serve control database at ${at}: missing recorded migrations ${holes.join(', ')}; restore a consistent matching database snapshot`)
  if (missing.length) throw new Error(`control database is at ${at}, this build needs ${newest}: run control-migrate`)
}

/** What every service entry point checks before it serves: the right role first, then a schema that fits this build. */
export async function requireServingDatabase(pool: Pool): Promise<void> {
  await requireRuntimeRole(pool)
  await requireMigrated(pool)
}

export function isScratchDeploymentExemption(result: Record<string, unknown>): boolean {
  return result.status === 'ok' && result.policy_verified === true && result.deployment_ready === false && result._control_lane === 'scratch'
}

export async function hasUnresolvedMutation(client: Pool | PoolClient, tenantId: string): Promise<boolean> {
  const result = await client.query(`SELECT 1 FROM operations
    WHERE tenant_id=$1 AND status='needs_intervention'
      AND type IN ('tenant.create','tenant.entitle','backup','upgrade','restore')
      AND NOT COALESCE(
        type='tenant.create' AND stage='deployment_incomplete'
        AND result->>'status'='ok' AND result->>'policy_verified'='true'
        AND jsonb_typeof(result->'deployment_ready')='boolean'
        AND result->'deployment_ready'='false'::jsonb
        AND result->>'_control_lane'='scratch',
        false
      )
    LIMIT 1`, [tenantId])
  return Boolean(result.rowCount)
}

export async function transaction<T>(pool: Pool, action: (client: PoolClient) => Promise<T>): Promise<T> {
  const client = await pool.connect()
  const checkout = guardCheckout(client)
  let destroy = false
  const work = async () => {
    await client.query('BEGIN')
    const result = await action(client)
    await client.query('COMMIT')
    return result
  }
  try {
    return await (checkout ? Promise.race([work(), checkout.failure]) : work())
  } catch (error) {
    if (!checkout?.error) {
      try { await client.query('ROLLBACK') }
      catch { destroy = true /* Retain the operation's original failure, discard the unsafe transaction. */ }
    }
    throw error
  } finally { client.release(destroy) }
}
