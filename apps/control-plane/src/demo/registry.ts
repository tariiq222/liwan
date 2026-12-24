import { lstat, readdir, readFile, unlink } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { beginPublication, completePublication } from '../shared/registry-publisher.js'
import type { Config } from '../config.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { HANDOFF_TTL_MINUTES } from './settings.js'
import { setReference } from './transitions.js'

// The file that opens a demo host at the edge. It is always rebuilt from the rows, never edited, and only the holder of the engine's lease writes it.

/** Runs a transaction that starts by proving the caller still holds the engine's lease. */
export type LeasedTransaction = <T>(action: (client: PoolClient) => Promise<T>) => Promise<T>

/** The demos whose host may be open: running, and with a database that was seen since the last sign that it might be gone. */
const PUBLISHABLE = `(s.state = 'active' AND s.database_verified_at IS NOT NULL AND s.expires_at > now())`
/** Rows of one file never change while a demo lives: the edge drops a session whose revision moved. */
const TARGET_REVISION = 1

const targetSchema = z.strictObject({
  host: z.string(), tenantId: z.string(), database: z.string(), filestore: z.string(), enabled: z.literal(true), registryRevision: z.literal(TARGET_REVISION),
}).refine(({ host, tenantId, database, filestore }) => {
  const id = /^demo-([a-f0-9]{12})\.[a-z0-9-]+(\.[a-z0-9-]+)+$/.exec(host)?.[1]
  return id !== undefined && tenantId === `demo_${id}` && database === `liwan_demo_${id}` && filestore === database
})
const registrySchema = z.strictObject({ schemaVersion: z.literal(1), snapshotRevision: z.int().nonnegative(), targets: z.array(targetSchema) })
  .refine(({ snapshotRevision, targets }) => (snapshotRevision === 0) === (targets.length === 0))
type Target = z.infer<typeof targetSchema>

export const demoRegistryPath = (config: Pick<Config, 'demoRegistryPath'>, runtime: SharedRuntimeConfig): string =>
  config.demoRegistryPath ?? join(runtime.stateDir, 'demo-registry', 'registry.json')

const isMissing = (error: unknown): boolean => (error as NodeJS.ErrnoException | null)?.code === 'ENOENT'

async function exists(path: string): Promise<boolean> {
  try { await lstat(path); return true } catch (error) { if (isMissing(error)) return false; throw error }
}

/** The published targets; none when there is no file, null when the file is not a demo registry. */
async function readTargets(path: string): Promise<Target[] | null> {
  let text: string
  try { text = await readFile(path, 'utf8') } catch (error) { if (isMissing(error)) return []; throw error }
  let value: unknown
  try { value = JSON.parse(text) } catch { return null }
  const parsed = registrySchema.safeParse(value)
  return parsed.success ? parsed.data.targets : null
}

async function publishableTargets(pool: Pool): Promise<Target[]> {
  const { rows } = await pool.query<{ host: string; tenant_id: string; database_name: string }>(
    `SELECT s.host, s.tenant_id, s.database_name FROM demo_sessions s WHERE ${PUBLISHABLE} ORDER BY s.slug`)
  return rows.map(row => ({ host: row.host, tenantId: row.tenant_id, database: row.database_name, filestore: row.database_name, enabled: true, registryRevision: TARGET_REVISION }))
}

const isPublished = async (path: string, targets: Target[]): Promise<boolean> =>
  !await exists(`${path}.pending`) && isDeepStrictEqual(await readTargets(path), targets)

/** The file says something else than the rows, or a publication did not finish. */
export const registryIsStale = async (pool: Pool, path: string): Promise<boolean> => !await isPublished(path, await publishableTargets(pool))

/** A row whose host is not yet where it belongs, or an entry link that waits for its host. */
export async function publicationDue(pool: Pool): Promise<boolean> {
  const { rows } = await pool.query<{ due: boolean }>(
    `SELECT EXISTS (SELECT 1 FROM demo_sessions s WHERE s.dropped_at IS NULL AND (s.registry_published <> ${PUBLISHABLE}
       OR (${PUBLISHABLE} AND EXISTS (SELECT 1 FROM demo_handoffs h WHERE h.session_id = s.id AND h.state = 'sealed' AND h.status_expires_at > now())))) AS due`)
  return rows[0]!.due
}

/** What a publisher that died left beside the file. */
async function removeTemporaryFiles(path: string): Promise<void> {
  const prefix = `${basename(path)}.`
  for (const name of await readdir(dirname(path))) {
    if (name.startsWith(prefix) && /^[0-9a-f-]{36}\.tmp$/.test(name.slice(prefix.length))) await unlink(join(dirname(path), name))
  }
}

/** Takes demos off the file until an effect has seen their database. */
const awaitProbe = (client: Pick<PoolClient, 'query'>, sessionIds: string[]) => client.query(
  "UPDATE demo_sessions SET database_verified_at=NULL, next_attempt_at=now() WHERE id = ANY($1::uuid[]) AND state='active'", [sessionIds])

/**
 * A host that was recorded as published and is no longer in the file was taken out by somebody else: a release drain resets the file and
 * drops the databases. A demo whose own publication did not finish is not recorded yet, so it is not one of these.
 */
async function withdrawVanished(client: PoolClient, hosts: string[]): Promise<void> {
  const { rows } = await client.query<{ id: string }>(
    `SELECT id FROM demo_sessions WHERE state='active' AND registry_published AND database_verified_at IS NOT NULL AND host <> ALL($1::text[])
      ORDER BY slug FOR UPDATE`, [hosts])
  if (rows.length) await awaitProbe(client, rows.map(row => row.id))
}

/**
 * Makes the file say what the rows say, reads it back, then records it. When this returns, a host that is not in the rows' set is not in the
 * file either; when it throws, no entry link became ready and the caller must not drop a database.
 */
export async function publishRegistry(pool: Pool, path: string, leased: LeasedTransaction): Promise<void> {
  // One reading for both decisions: a host is written again only when this same file still showed it or a probe has seen its database.
  const published = await readTargets(path)
  await leased(client => withdrawVanished(client, (published ?? []).map(target => target.host)))
  const targets = await publishableTargets(pool)
  if (await exists(`${path}.pending`) || !isDeepStrictEqual(published, targets)) {
    const revision = await leased(async client => Number(
      (await client.query<{ revision: string }>('UPDATE demo_registry_state SET revision = revision + 1 RETURNING revision')).rows[0]!.revision))
    await removeTemporaryFiles(path)
    // A dead publisher's barrier stays: removing it would show readers the old file, which may still open a host that must be closed.
    if (!await exists(`${path}.pending`)) await beginPublication(path, revision)
    await completePublication(path, { schemaVersion: 1, snapshotRevision: targets.length ? revision : 0, targets })
    if (!await isPublished(path, targets)) throw Object.assign(new Error('demo_registry_mismatch'), { code: 'demo_registry_mismatch' })
  }
  await leased(client => recordPublication(client, targets.map(target => target.host)))
}

async function recordPublication(client: PoolClient, hosts: string[]): Promise<void> {
  await client.query('SELECT 1 FROM demo_sessions WHERE dropped_at IS NULL ORDER BY slug FOR UPDATE')
  await client.query('UPDATE demo_sessions SET registry_published = (host = ANY($1)) WHERE dropped_at IS NULL AND registry_published <> (host = ANY($1))', [hosts])
  await client.query(
    `UPDATE demo_handoffs h SET state='ready', expires_at = now() + make_interval(mins => $2) FROM demo_sessions s
      WHERE s.id = h.session_id AND s.state='active' AND s.host = ANY($1) AND h.state='sealed' AND h.status_expires_at > now()`, [hosts, HANDOFF_TTL_MINUTES])
  const opened = await client.query<{ request_id: string }>(
    `SELECT s.request_id FROM demo_sessions s JOIN demo_requests r ON r.id = s.request_id
      WHERE s.state='active' AND s.host = ANY($1) AND r.reference_state IS DISTINCT FROM 'active' ORDER BY s.request_id`, [hosts])
  for (const { request_id } of opened.rows) await setReference(client, request_id, 'active')
}

/**
 * Looks for running demos whose classification file, which goes with the database, is missing. Such a demo is taken off the file until an
 * effect has seen its database. The other sign, a host that left the file, is read by every publication.
 */
export async function findMissingDatabases(pool: Pool, stateDir: string, mayAskAgain: (sessionId: string) => boolean): Promise<void> {
  const { rows } = await pool.query<{ id: string; database_name: string }>(
    "SELECT id, database_name FROM demo_sessions WHERE state='active' AND database_verified_at IS NOT NULL")
  const suspects: string[] = []
  for (const row of rows) if (await classificationIsGone(stateDir, row.database_name) && mayAskAgain(row.id)) suspects.push(row.id)
  if (suspects.length) await awaitProbe(pool, suspects)
}

async function classificationIsGone(stateDir: string, database: string): Promise<boolean> {
  try { return !await exists(join(stateDir, 'classifications', `${database}.json`)) }
  catch (error) {
    // A directory this account may not read says nothing about the database.
    if ((error as NodeJS.ErrnoException | null)?.code === 'EACCES') return false
    throw error
  }
}
