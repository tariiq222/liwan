import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { PlatformAuditResult, PlatformCapability } from '@liwan/commercial-contracts/platform'

export type PlatformCall = {
  issuer: string; actor_subject: string; grant_id: string | null
  actor_user_id: number; capability: PlatformCapability
  method: string
  /** The route's name, never the URL. */
  route: string
  target: string | null; result: PlatformAuditResult
  /** Null for the `authorized` row, which is written before the action has an outcome. */
  status: number | null; code: string | null
}

/** One row for one authenticated platform call: what was done or refused, by whom, to which record. A caller that did not authenticate never gets here. */
export async function recordPlatformCall(db: Pool | PoolClient, call: PlatformCall): Promise<void> {
  await db.query('INSERT INTO platform_audit_events(id,actor_user_id,capability,method,route,target,result,status,code,issuer,actor_subject,grant_id) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)',
    [randomUUID(), call.actor_user_id, call.capability, call.method, call.route, call.target, call.result, call.status, call.code, call.issuer, call.actor_subject, call.grant_id])
}
