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

/**
 * A pool handle for a function that opens its own transaction (`transaction(pool, ...)`) and returns when it commits. The
 * action's audit row is written inside that transaction just before its COMMIT, so the change and its record stand or fall
 * together. A dry run turns the COMMIT into a ROLLBACK: the function runs every check and every write, and nothing is kept.
 * Only `connect` is offered; the function must open exactly one transaction.
 */
export function auditedTransactionPool(pool: Pool, who: Who, audit: CliAudit): Pool {
  return { async connect() {
    const client = await pool.connect()
    const query = client.query
    client.query = ((...args: unknown[]) => {
      if (args[0] !== 'COMMIT') return Reflect.apply(query, client, args)
      return (async () => {
        if (who.dryRun) return Reflect.apply(query, client, ['ROLLBACK'])
        await recordCliAudit(client, who, audit)
        return Reflect.apply(query, client, ['COMMIT'])
      })()
    }) as PoolClient['query']
    return client
  } } as unknown as Pool
}
