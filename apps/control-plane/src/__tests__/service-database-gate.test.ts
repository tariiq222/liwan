import { expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { loadMigrations, requireMigrated, requireOwnerRole, requireRuntimeRole, requireServingDatabase } from '../db.js'

const migrations = await loadMigrations()
const newest = Math.max(...migrations.keys())
const previous = Math.max(...[...migrations.keys()].filter(version => version < newest))

type Session = Partial<Record<'superuser' | 'createdb' | 'createrole' | 'replication' | 'bypassrls' | 'owns' | 'creates', boolean>>
const PLAIN = { role: 'liwan_control_app', superuser: false, createdb: false, createrole: false, replication: false, bypassrls: false, owns: false, creates: false }

/** A pool that answers the gates' catalog queries from fixed facts: the session role and the versions the database recorded. */
function database(session: Session | null, applied: number[] | 'no_table', owner: { superuser?: boolean; owner?: boolean } = {}) {
  const query = vi.fn(async (sql: string) => {
    if (sql.includes('to_regclass')) return { rows: [{ present: applied !== 'no_table' }] }
    if (sql === 'SELECT version FROM schema_migrations') return { rows: applied === 'no_table' ? [] : applied.map(version => ({ version })) }
    if (sql.includes('d.datdba = r.oid')) return { rows: [{ role: 'liwan_control_owner', database: 'liwan_control', superuser: false, owner: true, ...owner }] }
    return { rows: session ? [{ ...PLAIN, ...session }] : [] }
  })
  return { query, pool: { query } as unknown as Pool }
}
const all = [...migrations.keys()]

it('lets the runtime role through the role gate', async () => {
  await expect(requireRuntimeRole(database({}, all).pool)).resolves.toBeUndefined()
})

for (const [flag, label] of [['superuser', 'superuser'], ['createdb', 'createdb'], ['createrole', 'createrole'], ['replication', 'replication'], ['bypassrls', 'bypassrls'],
  ['owns', 'owns tables in public'], ['creates', 'can create in public']] as const) {
  it(`refuses a session that is ${label} and never prints a URL`, async () => {
    const error = await requireRuntimeRole(database({ [flag]: true }, all).pool).catch((reason: Error) => reason)
    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toBe(`control database role "liwan_control_app" is not a runtime role (${label}): set CONTROL_DATABASE_URL to the runtime role, never the owner or a superuser`)
  })
}

it('names every reason a session fails the role gate', async () => {
  await expect(requireRuntimeRole(database({ superuser: true, createdb: true }, all).pool)).rejects.toThrow('(superuser, createdb)')
})

it('refuses a session whose role the catalog does not know', async () => {
  await expect(requireRuntimeRole(database(null, all).pool)).rejects.toThrow('session role is unknown')
})

it('lets only the same complete schema through, including a same-schema handover', async () => {
  await expect(requireMigrated(database({}, all).pool)).resolves.toBeUndefined()
  await expect(requireServingDatabase(database({}, [...all].reverse()).pool)).resolves.toBeUndefined()
})

it('refuses a newer schema before an older build can serve or write', async () => {
  await expect(requireServingDatabase(database({}, [...all, newest + 1]).pool)).rejects.toThrow(
    `refusing to serve control database: recorded migration ${newest + 1} is not in this build (newest ${newest}); use a matching build or restore its matching database snapshot`,
  )
})

it('refuses unknown recorded migrations even when every known migration is present', async () => {
  await expect(requireMigrated(database({}, [...all, 40, 41]).pool)).rejects.toThrow(
    `refusing to serve control database: recorded migrations 40, 41 are not in this build (newest ${newest}); use a matching build or restore its matching database snapshot`,
  )
})

it('refuses holes without suggesting replaying historical migrations', async () => {
  await expect(requireMigrated(database({}, all.filter(version => version !== 2 && version !== 3)).pool)).rejects.toThrow(
    `refusing to serve control database at ${newest}: missing recorded migrations 2, 3; restore a consistent matching database snapshot`,
  )
})

it('reports holes before suggesting migration of an older incomplete history', async () => {
  await expect(requireMigrated(database({}, all.filter(version => version !== 2 && version < newest)).pool)).rejects.toThrow(
    `refusing to serve control database at ${previous}: missing recorded migrations 2; restore a consistent matching database snapshot`,
  )
})

it('refuses an empty database with the one line that says what to run', async () => {
  await expect(requireMigrated(database({}, 'no_table').pool)).rejects.toThrow(`control database is at empty, this build needs ${newest}: run control-migrate`)
  await expect(requireMigrated(database({}, []).pool)).rejects.toThrow(`control database is at empty, this build needs ${newest}: run control-migrate`)
})

it('refuses a database one migration behind', async () => {
  await expect(requireMigrated(database({}, all.filter(version => version <= previous)).pool)).rejects.toThrow(`control database is at ${previous}, this build needs ${newest}: run control-migrate`)
})

it('checks the role before it looks at the schema', async () => {
  const f = database({ superuser: true }, 'no_table')
  await expect(requireServingDatabase(f.pool)).rejects.toThrow('is not a runtime role')
  expect(f.query.mock.calls.some(([sql]) => String(sql).includes('to_regclass'))).toBe(false)
  await expect(requireServingDatabase(database({}, 'no_table').pool)).rejects.toThrow('run control-migrate')
})

it('lets the owner role migrate, and refuses a superuser or a role that does not own the database', async () => {
  await expect(requireOwnerRole(database({}, all).pool)).resolves.toBeUndefined()
  await expect(requireOwnerRole(database({}, all, { superuser: true }).pool)).rejects.toThrow('refusing to migrate as superuser role "liwan_control_owner"')
  await expect(requireOwnerRole(database({}, all, { owner: false }).pool)).rejects.toThrow('refusing to migrate as role "liwan_control_owner": it does not own database "liwan_control"')
})
