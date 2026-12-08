import { readdir, readFile } from 'node:fs/promises'
import type { Pool, PoolClient } from 'pg'
import { paymentTokenKeyring } from './config.js'
import type { Keyring } from './shared/keyring.js'
import { decodeTokenDeletionBox, sealPaymentToken, sealTokenDeletion, TOKEN_DELETE_KIND } from './commercial/payment-token.js'

export function isTransientDatabaseError(error: unknown): boolean {
  if (!(error instanceof Error)) return false
  const candidate = error as Error & { code?: unknown }
  const stack = error.stack ?? ''
  if (candidate.code === undefined && error.constructor === Error && !('cause' in error) && error.message === 'Connection terminated unexpectedly' && stack.split('\n').some((line) => line.includes('at Connection.<anonymous>') && (line.includes('/pg/lib/client.js:') || line.includes('\\pg\\lib\\client.js:')))) return true
  return typeof candidate.code === 'string' && (
    /^08[0-9A-Z]{3}$/.test(candidate.code) ||
    ['57P01', '57P02', '57P03', 'ECONNRESET', 'ECONNREFUSED', 'EPIPE', 'ETIMEDOUT'].includes(candidate.code)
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
  paymentTokenKeyring?: Keyring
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
async function sealExistingPaymentTokens(client: PoolClient, ring?: Keyring): Promise<void> {
  type LegacyToken = { id: string; provider_token: string }
  let after: string | null = null
  for (;;) {
    const params: [string | null] = [after]
    const { rows } = await client.query<LegacyToken>(
      `SELECT id,provider_token FROM payment_methods
       WHERE provider_token IS NOT NULL AND ($1::uuid IS NULL OR id > $1) ORDER BY id LIMIT 500`, params)
    if (!rows.length) return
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

async function sealExistingTokenDeletions(client: PoolClient, ring?: Keyring): Promise<void> {
  type LegacyToken = { id: string; token: unknown }
  let after: string | null = null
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
 * migration command reports them: the API, the workers and the admin CLI migrate silently, on stdout and stderr both.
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
          await dataStep.run(client, options.paymentTokenKeyring)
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
  try {
    await client.query('BEGIN')
    const result = await action(client)
    await client.query('COMMIT')
    return result
  } catch (error) {
    try { await client.query('ROLLBACK') } catch { /* retain the operation's original failure */ }
    throw error
  } finally { client.release() }
}
