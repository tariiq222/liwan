import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { transaction } from '../db.js'

export type OperationTarget =
  | { kind: 'legacy'; id: string; tenantId: string; type: string; status: string }
  | { kind: 'shared'; id: string; tenantId: string; operation: string | null; state: string }

/** Finds the operation an id names: a legacy `operations` row first, then a `shared_jobs` row. Null when neither has it. */
export async function findOperation(pool: Pool, id: string): Promise<OperationTarget | null> {
  const legacy = (await pool.query('SELECT tenant_id,type,status FROM operations WHERE id=$1', [id])).rows[0]
  if (legacy) return { kind: 'legacy', id, tenantId: legacy.tenant_id, type: legacy.type, status: legacy.status }
  const shared = (await pool.query("SELECT control_tenant_id,payload->>'operation' AS operation,state FROM shared_jobs WHERE id=$1", [id])).rows[0]
  if (shared) return { kind: 'shared', id, tenantId: shared.control_tenant_id, operation: shared.operation, state: shared.state }
  return null
}

/** The command's own audit row: who at the host asked for what, on which operation, and why. */
export async function recordCliAudit(pool: Pool, input: { operator: string; action: string; subject: string; reason: string }): Promise<void> {
  await transaction(pool, client => client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(), input.operator, input.action, input.subject, input.reason]))
}
