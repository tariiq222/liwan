import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import type { AuditAction } from '@liwan/commercial-contracts'
import { actorLabel } from '../admin-auth/grants.js'

export type CommercialActor = { issuer: string; actorUid: number }
/** The audit row of something a vendor account did, in the caller's transaction. */
export async function audit(client: PoolClient, actor: CommercialActor, action: AuditAction, subject: string, reason: string, metadata: unknown) {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), actorLabel(actor), action, subject, reason, JSON.stringify(metadata)])
}
