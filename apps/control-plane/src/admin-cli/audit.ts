import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { ParsedArgs } from './args.js'

export type CliAudit = { action: string; subject: string; metadata?: Record<string, unknown> }
type Who = Pick<ParsedArgs, 'operator' | 'reason' | 'dryRun'>

/** The one audit row of a break-glass action: the operator (`cli:<name>`), what was done to what, and why. */
export async function recordCliAudit(client: Pick<PoolClient, 'query'>, who: Pick<Who, 'operator' | 'reason'>, audit: CliAudit): Promise<void> {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), who.operator, audit.action, audit.subject, who.reason, JSON.stringify(audit.metadata ?? {})])
}

type Held = { client: PoolClient; query: PoolClient['query']; release: PoolClient['release']; committed: boolean; released: boolean; destroy: Parameters<PoolClient['release']>[0] }

/**
 * Runs a function that opens its own transaction (`transaction(pool, ...)`) on a pool handle that offers one connection and
 * one COMMIT. The COMMIT and the release of the connection are held back until the function returns; then the action's audit
 * row is written in that same transaction and it commits, so the change and its record stand or fall together. Nothing is
 * kept (ROLLBACK, no audit row) on a dry run, or when `changed` says the function's result is no change (it lost a race and
 * found the work already done). A function that fails has already rolled back; the connection is released either way.
 */
export async function runAudited<T>(pool: Pool, who: Who, audit: CliAudit, run: (handle: Pool) => Promise<T>, changed: (result: T) => boolean = () => true): Promise<T> {
  let held: Held | undefined
  const handle = { async connect() {
    if (held) throw new Error('an audited command opens exactly one transaction')
    const client = await pool.connect()
    const open: Held = held = { client, query: client.query, release: client.release, committed: false, released: false, destroy: undefined }
    client.query = ((...args: unknown[]) => {
      if (args[0] !== 'COMMIT') return Reflect.apply(open.query, client, args)
      if (open.committed) throw new Error('an audited command commits exactly once')
      open.committed = true
      return Promise.resolve()
    }) as PoolClient['query']
    client.release = ((destroy?: Parameters<PoolClient['release']>[0]) => { open.released = true; open.destroy = destroy }) as PoolClient['release']
    return client
  } } as unknown as Pool
  let outcome: { result: T } | { error: unknown }
  try { outcome = { result: await run(handle) } } catch (error) { outcome = { error } }
  const connection = held
  if (!connection) {
    if ('error' in outcome) throw outcome.error
    throw new Error('the audited command opened no transaction')
  }
  const { client } = connection
  client.query = connection.query
  client.release = connection.release
  let destroy = connection.destroy
  try {
    if ('error' in outcome) throw outcome.error
    if (!connection.committed || !connection.released) throw new Error('the audited command did not finish its transaction')
    if (who.dryRun || !changed(outcome.result)) await client.query('ROLLBACK')
    else {
      await recordCliAudit(client, who, audit)
      await client.query('COMMIT')
    }
    return outcome.result
  } catch (error) {
    try { await client.query('ROLLBACK') } catch { destroy = true /* Keep the original failure; the unsafe session is discarded. */ }
    throw error
  } finally { client.release(destroy) }
}
