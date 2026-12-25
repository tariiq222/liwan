// The one definition of an open workspace maintenance, for every query that must know of it. This module imports nothing, so any layer may use it.

/** `alias.column` (never this fragment's own alias) or a `$n` placeholder: a bare column would resolve to the subquery's own and match every tenant. */
const TENANT_REFERENCE = /^(?:(?!open_maintenance\.)[A-Za-z_]\w*\.[A-Za-z_]\w*|\$\d+)$/

/** SQL: the tenant named by `tenantRef` is closed for maintenance (`workspace-maintenance --on`). */
export function maintenanceOpenSql(tenantRef: string): string {
  if (!TENANT_REFERENCE.test(tenantRef)) throw new Error(`The tenant reference must be alias.column or a $n placeholder, got "${tenantRef}"`)
  return `EXISTS (SELECT 1 FROM workspace_maintenance open_maintenance WHERE open_maintenance.control_tenant_id=${tenantRef} AND open_maintenance.closed_at IS NULL)`
}

/**
 * SQL: the binding row `alias` still names the workspace's address. Its route is enabled, or closed for maintenance and coming back at the same host.
 * For what only names the address (a link in a mail, a payment's return); whatever acts on the workspace requires an enabled binding.
 */
export const routeStandsSql = (alias: string): string => `(${alias}.enabled OR ${maintenanceOpenSql(`${alias}.control_tenant_id`)})`
