import type { PoolClient } from 'pg'
import { tenantRetiringSql } from '../commercial/tenant-deletion-read.js'

type Queryable = Pick<PoolClient, 'query'>
/**
 * The status Odoo holds. `entitlement_state.status` may also be `ended` (terminal, enforced by the database; the delivery
 * engine refuses to deliver to an ended tenant). Ended is pushed once Odoo has a read-only ended reason (C2): until then
 * every scan below excludes it, so an ended tenant has nothing to push.
 */
export type TenantStatus = 'active' | 'suspended'
/**
 * Why a tenant is suspended: `non_payment` keeps sign-in and reads open in Odoo and refuses every write until the
 * invoice is paid; `vendor` (a manual suspension) is the full lockout.
 */
export type SuspensionReason = 'non_payment' | 'vendor'
export type StatusToPush = { wanted: TenantStatus; reason: SuspensionReason | null; pushed: TenantStatus | null; pushed_reason: SuspensionReason | null }

/**
 * True while Odoo has not confirmed the wanted status and reason (a reason change alone is a change to push). An ended
 * tenant is excluded here (ended is pushed once Odoo has a read-only ended reason; C2). Wrapped in
 * CASE so PostgreSQL matches the partial index and extended statistics of schema_098 even without a SQL LIMIT.
 */
export const statusUndeliveredSql = (alias: string) => `(CASE WHEN (${alias}.status<>'ended' AND (${alias}.status_pushed IS DISTINCT FROM ${alias}.status OR ${alias}.suspension_reason_pushed IS DISTINCT FROM ${alias}.suspension_reason)) THEN true ELSE false END)`

/** Tenants whose status waits for a push and whose backoff has passed: vendor suspensions first. Rows: tenant_id, wanted. */
export const PENDING_STATUS_SQL = `SELECT st.control_tenant_id AS tenant_id,st.status AS wanted FROM entitlement_state st
    JOIN shared_registry_bindings b ON b.control_tenant_id=st.control_tenant_id AND b.enabled=true AND NOT b.retired
    LEFT JOIN customers c ON c.tenant_id=st.control_tenant_id
    WHERE ${statusUndeliveredSql('st')} AND NOT ${tenantRetiringSql('c.id')}
      AND (st.status_next_at IS NULL OR st.status_next_at <= now())
    ORDER BY (st.suspension_reason IS NOT DISTINCT FROM 'vendor') DESC, st.status_next_at NULLS FIRST, st.control_tenant_id`

/** The wanted and the confirmed status of one tenant, or undefined when it has nothing to push (no row, or ended). */
export async function statusToPush(client: Queryable, tenantId: string): Promise<StatusToPush | undefined> {
  return (await client.query(`SELECT status AS wanted,suspension_reason AS reason,status_pushed AS pushed,suspension_reason_pushed AS pushed_reason
    FROM entitlement_state WHERE control_tenant_id=$1 AND status<>'ended'`, [tenantId])).rows[0]
}

/** Odoo confirmed this status and reason. */
export async function recordStatusPushed(client: Queryable, tenantId: string, status: TenantStatus, reason: SuspensionReason | null): Promise<void> {
  await client.query('UPDATE entitlement_state SET status_pushed=$2,suspension_reason_pushed=$3,status_failures=0,status_next_at=NULL WHERE control_tenant_id=$1', [tenantId, status, reason])
}

/** Backoff after a failed push, while the status is still undelivered: 1, 2, 4 ... 60 minutes. */
export async function recordStatusPushFailure(client: Queryable, tenantId: string): Promise<void> {
  await client.query(`UPDATE entitlement_state SET status_failures=status_failures+1,
    status_next_at=now() + LEAST(power(2, status_failures), 60) * interval '1 minute'
    WHERE control_tenant_id=$1 AND ${statusUndeliveredSql('entitlement_state')}`, [tenantId])
}

/** The tenant's database may hold any status (provisioned or restored): the status is asserted again. */
export async function forgetPushedStatus(client: Queryable, tenantId: string): Promise<void> {
  await client.query('UPDATE entitlement_state SET status_pushed=NULL,status_failures=0,status_next_at=NULL WHERE control_tenant_id=$1', [tenantId])
}
