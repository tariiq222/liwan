import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import { Pool } from 'pg'
import { loadMigrations, requireMigrated, requireOwnerRole, requireRuntimeRole, requireServingDatabase } from '../db.js'
import { OWNER_ROLE, RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'

const superuserUrl = process.env.CONTROL_TEST_DATABASE_URL
const root = fileURLToPath(new URL('../..', import.meta.url))
const SERVED = 'liwan_control_scratch_rolecheck'
const EMPTY = 'liwan_control_scratch_roleempty'
const newest = Math.max(...(await loadMigrations()).keys())

type Outcome = { code: number | null; stdout: string; stderr: string }

/** A service entry point or the migration command, run as the production images run them (`node --import tsx`). */
function run(entry: string, env: Record<string, string>, onChild?: (child: ChildProcess) => void): Promise<Outcome> {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--import', 'tsx', entry], { cwd: root, env: { PATH: process.env.PATH, HOME: process.env.HOME, ...env } as NodeJS.ProcessEnv })
    let stdout = ''; let stderr = ''
    child.stdout.on('data', (d) => { stdout += d }); child.stderr.on('data', (d) => { stderr += d })
    child.on('error', reject)
    child.on('close', (code) => resolve({ code, stdout, stderr }))
    onChild?.(child)
  })
}

function onDatabase(url: string, database: string): string {
  const copy = new URL(url)
  copy.pathname = `/${database}`
  return copy.href
}

async function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer()
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => { const { port } = server.address() as { port: number }; server.close(() => resolve(port)) })
  })
}

async function healthy(port: number): Promise<boolean> {
  for (let attempt = 0; attempt < 60; attempt++) {
    try { if ((await fetch(`http://127.0.0.1:${port}/healthz`)).status === 200) return true } catch { /* not listening yet */ }
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
  return false
}

if (!superuserUrl) describe.skip('control database roles (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('control database roles', () => {
  const admin = new Pool({ connectionString: superuserUrl })
  let ownerUrl: string, runtimeUrl: string, emptyRuntimeUrl: string
  let runtime: Pool, owner: Pool, served: Pool

  beforeAll(async () => {
    for (const database of [SERVED, EMPTY]) {
      await admin.query(`DROP DATABASE IF EXISTS ${database}`)
      await admin.query(`CREATE DATABASE ${database} OWNER ${OWNER_ROLE}`)
    }
    ownerUrl = await roleUrl(superuserUrl, OWNER_ROLE, SERVED)
    runtimeUrl = await roleUrl(superuserUrl, RUNTIME_ROLE, SERVED)
    emptyRuntimeUrl = await roleUrl(superuserUrl, RUNTIME_ROLE, EMPTY)
    // A database the way a release builds it: created for the owner role, migrated by control-migrate as that role.
    const migrated = await run('src/migrate.ts', { CONTROL_MIGRATION_DATABASE_URL: ownerUrl, CONTROL_ALLOW_EMPTY_DATABASE: '1' })
    expect(migrated.stderr).toContain(`schema_migrations empty -> ${newest}`)
    expect(migrated.code).toBe(0)
    runtime = new Pool({ connectionString: runtimeUrl, max: 2 })
    owner = new Pool({ connectionString: ownerUrl, max: 2 })
    served = new Pool({ connectionString: onDatabase(superuserUrl, SERVED), max: 1 })
  }, 120_000)
  afterAll(async () => {
    await runtime?.end(); await owner?.end(); await served?.end()
    for (const database of [SERVED, EMPTY]) await admin.query(`DROP DATABASE IF EXISTS ${database}`)
    await admin.end()
  })

  describe('the migration command', () => {
    it('refuses a superuser and the runtime role, and needs its own URL', async () => {
      const asSuperuser = await run('src/migrate.ts', { CONTROL_MIGRATION_DATABASE_URL: onDatabase(superuserUrl, SERVED) })
      expect(asSuperuser.code).toBe(1)
      expect(asSuperuser.stderr).toContain('control-migrate: refusing to migrate as superuser role')
      const asRuntime = await run('src/migrate.ts', { CONTROL_MIGRATION_DATABASE_URL: runtimeUrl })
      expect(asRuntime.code).toBe(1)
      expect(asRuntime.stderr).toContain(`refusing to migrate as role "${RUNTIME_ROLE}": it does not own database "${SERVED}"`)
      const withoutUrl = await run('src/migrate.ts', { CONTROL_DATABASE_URL: runtimeUrl })
      expect(withoutUrl.code).toBe(1)
      expect(withoutUrl.stderr).toContain('CONTROL_MIGRATION_DATABASE_URL is required')
    }, 60_000)

    it('leaves a migrated database alone', async () => {
      const again = await run('src/migrate.ts', { CONTROL_MIGRATION_DATABASE_URL: ownerUrl })
      expect(again.code).toBe(0)
      expect(again.stderr).toContain(`schema_migrations ${newest} -> ${newest}`)
    }, 60_000)

    it('accepts the owner and the gates tell the roles apart', async () => {
      await expect(requireOwnerRole(owner)).resolves.toBeUndefined()
      await expect(requireOwnerRole(runtime)).rejects.toThrow('does not own database')
      await expect(requireOwnerRole(admin)).rejects.toThrow('refusing to migrate as superuser')
      await expect(requireRuntimeRole(runtime)).resolves.toBeUndefined()
      await expect(requireRuntimeRole(owner)).rejects.toThrow('owns tables in public')
      await expect(requireRuntimeRole(admin)).rejects.toThrow('superuser')
    })
  })

  describe('the runtime role', () => {
    const refused = /permission denied|must be owner/
    it('cannot change the schema', async () => {
      const { rows: [trigger] } = await served.query<{ tgname: string; relation: string; function: string }>(`
        SELECT t.tgname, t.tgrelid::regclass::text AS relation, t.tgfoid::regproc::text AS function
          FROM pg_trigger t WHERE NOT t.tgisinternal AND t.tgrelid = 'shared_job_events'::regclass LIMIT 1`)
      if (!trigger) throw new Error('shared_job_events carries no trigger to test against')
      for (const statement of [
        'CREATE TABLE intruder(id integer)',
        'ALTER TABLE operation_events DISABLE TRIGGER ALL',
        `ALTER TABLE ${trigger.relation} DISABLE TRIGGER ${trigger.tgname}`,
        `DROP TRIGGER ${trigger.tgname} ON ${trigger.relation}`,
        `CREATE OR REPLACE FUNCTION ${trigger.function}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$`,
        'DROP TABLE operation_events',
        'TRUNCATE operation_events',
        "INSERT INTO schema_migrations(version) VALUES (100000)",
        'UPDATE schema_migrations SET version = version',
        'DELETE FROM schema_migrations',
        `ALTER TABLE operation_events OWNER TO ${RUNTIME_ROLE}`,
        `SET ROLE ${OWNER_ROLE}`,
        'SET session_replication_role = replica',
      ]) await expect(runtime.query(statement), statement).rejects.toThrow(refused)
    })

    it('reads and writes rows, draws numbers and reads the health states', async () => {
      await runtime.query("INSERT INTO service_heartbeats(component, beat_at, started_at) VALUES ('role_check', now(), now())")
      await runtime.query("UPDATE service_heartbeats SET beat_at = now() WHERE component = 'role_check'")
      expect((await runtime.query("SELECT 1 FROM service_heartbeats WHERE component = 'role_check'")).rowCount).toBe(1)
      await runtime.query("DELETE FROM service_heartbeats WHERE component = 'role_check'")
      expect(Number((await runtime.query("SELECT nextval('invoice_number_seq') AS n")).rows[0].n)).toBeGreaterThan(0)
      expect((await runtime.query('SELECT component FROM service_health_states(now())')).rowCount).toBeGreaterThan(0)
      expect(Number((await runtime.query('SELECT max(version) AS version FROM schema_migrations')).rows[0].version)).toBe(newest)
    })

    it('holds exactly the four row grants on every table and read-only access to the migration record', async () => {
      const { rows } = await owner.query<{ name: string; owned: boolean; app: Record<string, boolean>; health: boolean }>(`
        SELECT c.relname AS name, c.relowner = to_regrole('${OWNER_ROLE}') AS owned,
               jsonb_object_agg(p, has_table_privilege('${RUNTIME_ROLE}', c.oid, p)) AS app,
               has_table_privilege('liwan_control_health', c.oid, 'SELECT') AS health
          FROM pg_class c, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
         WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') GROUP BY c.oid, c.relname`)
      expect(rows.length).toBeGreaterThan(50)
      for (const table of rows) {
        const readOnly = table.name === 'schema_migrations'
        expect(table.owned, `${table.name} owner`).toBe(true)
        expect(table.app, table.name).toEqual({ SELECT: true, INSERT: !readOnly, UPDATE: !readOnly, DELETE: !readOnly, TRUNCATE: false, REFERENCES: false, TRIGGER: false })
        expect(table.health, `${table.name} for the health role`).toBe(false)
      }
      const sequences = (await owner.query<{ name: string; usage: boolean; update: boolean }>(`
        SELECT c.relname AS name, has_sequence_privilege('${RUNTIME_ROLE}', c.oid, 'USAGE') AS usage, has_sequence_privilege('${RUNTIME_ROLE}', c.oid, 'UPDATE') AS update
          FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'S'`)).rows
      expect(sequences.length).toBeGreaterThan(0)
      for (const sequence of sequences) expect(sequence, sequence.name).toMatchObject({ usage: true, update: false })
    })

    it('has no function that PUBLIC can execute, and the one SECURITY DEFINER function is pinned', async () => {
      const exposed = await owner.query(`
        SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
           AND (p.proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'))`)
      expect(exposed.rows).toEqual([])
      // Every SECURITY DEFINER function of the database, by name: a new one is a reviewed addition to this list.
      const definers = await owner.query<{ name: string; config: string[] | null; owner: string; health: boolean }>(`
        SELECT p.proname AS name, p.proconfig AS config, pg_get_userbyid(p.proowner) AS owner,
               has_function_privilege('liwan_control_health', p.oid, 'EXECUTE') AS health
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog', 'information_schema')`)
      expect(definers.rows.map((row) => row.name)).toEqual(['service_health_states'])
      const [definer] = definers.rows
      expect(definer?.owner).toBe(OWNER_ROLE)
      expect(definer?.health).toBe(true)
      const searchPath = (definer?.config ?? []).find((setting) => setting.startsWith('search_path='))?.slice('search_path='.length).split(',').map((part) => part.trim())
      expect(searchPath?.at(-1)).toBe('pg_temp')
      const executable = await owner.query(`SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
         AND has_function_privilege('liwan_control_health', p.oid, 'EXECUTE') AND p.proname <> 'service_health_states'`)
      expect(executable.rows).toEqual([])
    })

    it('gets the same grants on an object a later migration creates', async () => {
      try {
        await owner.query('CREATE TABLE grant_probe(id serial PRIMARY KEY)')
        await owner.query('CREATE FUNCTION grant_probe_fn() RETURNS integer LANGUAGE sql AS $$ SELECT 1 $$')
        await runtime.query('INSERT INTO grant_probe DEFAULT VALUES')
        await expect(runtime.query('SELECT grant_probe_fn() AS one')).resolves.toMatchObject({ rows: [{ one: 1 }] })
        await expect(runtime.query('TRUNCATE grant_probe')).rejects.toThrow(refused)
        const exposed = await owner.query("SELECT 1 FROM pg_proc p WHERE p.proname = 'grant_probe_fn' AND (p.proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0))")
        expect(exposed.rowCount).toBe(0)
      } finally {
        await owner.query('DROP FUNCTION IF EXISTS grant_probe_fn()')
        await owner.query('DROP TABLE IF EXISTS grant_probe')
      }
    })
  })

  describe('the start-up gates', () => {
    it('let the runtime role start on a migrated database', async () => {
      await expect(requireServingDatabase(runtime)).resolves.toBeUndefined()
    })

    it('refuse an unmigrated database and an N-1 one with the line that says what to run', async () => {
      const empty = new Pool({ connectionString: emptyRuntimeUrl, max: 1 })
      try { await expect(requireMigrated(empty)).rejects.toThrow(`control database is at empty, this build needs ${newest}: run control-migrate`) } finally { await empty.end() }
      const versions = [...(await loadMigrations()).keys()]
      const previous = Math.max(...versions.filter((version) => version < newest))
      const client = await owner.connect()
      try {
        await client.query('BEGIN')
        await client.query('DELETE FROM schema_migrations WHERE version = $1', [newest])
        await expect(requireMigrated(client)).rejects.toThrow(`control database is at ${previous}, this build needs ${newest}: run control-migrate`)
      } finally {
        await client.query('ROLLBACK')
        client.release()
      }
    })

    it('refuses future and foreign schema history without suggesting an older migrator', async () => {
      for (const version of [newest + 1, 40]) {
        const client = await owner.connect()
        try {
          await client.query('BEGIN')
          await client.query('INSERT INTO schema_migrations(version) VALUES ($1)', [version])
          await expect(requireMigrated(client)).rejects.toThrow(
            `refusing to serve control database: recorded migration ${version} is not in this build (newest ${newest}); use a matching build or restore its matching database snapshot`,
          )
        } finally {
          await client.query('ROLLBACK')
          client.release()
        }
      }
    })

    it('refuses a gap in an otherwise current schema history', async () => {
      const client = await owner.connect()
      try {
        await client.query('BEGIN')
        await client.query('DELETE FROM schema_migrations WHERE version = 2')
        await expect(requireMigrated(client)).rejects.toThrow(
          `refusing to serve control database at ${newest}: missing recorded migrations 2; restore a consistent matching database snapshot`,
        )
      } finally {
        await client.query('ROLLBACK')
        client.release()
      }
    })

    it('start the API against a migrated database and refuse to start on an empty one', async () => {
      // The API needs the payment ring (config.ts): the one ci-test.sh or test-local.sh exported for this run.
      const paymentTokenKeys = process.env.PAYMENT_TOKEN_KEYS
      const paymentTokenKeyId = process.env.PAYMENT_TOKEN_KEY_ID
      if (!paymentTokenKeys || !paymentTokenKeyId) throw new Error('PAYMENT_TOKEN_KEYS and PAYMENT_TOKEN_KEY_ID are required for this check')
      const environment = (databaseUrl: string, port: number) => ({
        NODE_ENV: 'development', CONTROL_DATABASE_URL: databaseUrl, CONTROL_INSTALLATION_ID: 'runtime-role-test', CONTROL_SERVICE_KEY: 'k'.repeat(40),
        PAYMENT_TOKEN_KEYS: paymentTokenKeys, PAYMENT_TOKEN_KEY_ID: paymentTokenKeyId,
        CONTROL_HOST: '127.0.0.1', CONTROL_PORT: String(port),
        LIWAN_CLI_INVENTORY: '/tmp/liwan-cli-test/inventory.json', LIWAN_CLI_STATE_DIR: '/tmp/liwan-cli-test/state', LIWAN_REPOSITORY_ROOT: '/tmp/liwan-cli-test/repo',
      })
      const refusedEmpty = await run('src/main.ts', environment(emptyRuntimeUrl, await freePort()))
      expect(refusedEmpty.code).toBe(1)
      expect(refusedEmpty.stderr).toContain(`control database is at empty, this build needs ${newest}: run control-migrate`)
      const asSuperuser = await run('src/main.ts', environment(onDatabase(superuserUrl, SERVED), await freePort()))
      expect(asSuperuser.code).toBe(1)
      expect(asSuperuser.stderr).toContain('is not a runtime role (superuser,')
      const port = await freePort()
      let child: ChildProcess | undefined
      const serving = run('src/main.ts', environment(runtimeUrl, port), (started) => { child = started })
      try { expect(await healthy(port)).toBe(true) } finally { child?.kill('SIGTERM') }
      await serving
    }, 120_000)
  })
})
