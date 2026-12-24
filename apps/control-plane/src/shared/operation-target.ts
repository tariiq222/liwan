import type { Pool } from 'pg'

export type OperationTarget =
  | { kind: 'legacy' }
  | { kind: 'shared'; id: string; tenantId: string; operation: string | null; state: string }

/** Finds the operation an id names: a legacy `operations` row first, then a `shared_jobs` row. Null when neither has it. */
export async function findOperation(pool: Pool, id: string): Promise<OperationTarget | null> {
  if ((await pool.query('SELECT 1 FROM operations WHERE id=$1', [id])).rowCount) return { kind: 'legacy' }
  const shared = (await pool.query("SELECT control_tenant_id,payload->>'operation' AS operation,state FROM shared_jobs WHERE id=$1", [id])).rows[0]
  if (shared) return { kind: 'shared', id, tenantId: shared.control_tenant_id, operation: shared.operation, state: shared.state }
  return null
}
