import { randomBytes } from 'node:crypto'
import { Pool } from 'pg'

/** The roles of the control database (deploy/control-plane/control-roles.sql); the CI and local scripts create them with ensure-roles.sh before any suite runs. */
export const OWNER_ROLE = 'liwan_control_owner'
export const RUNTIME_ROLE = 'liwan_control_app'

/**
 * The test cluster's URL for one of those roles on `database` (default: the one the superuser URL names). The role gets a
 * fresh password through the superuser connection, so the URL works whatever the cluster's authentication.
 */
export async function roleUrl(superuserUrl: string, role: typeof OWNER_ROLE | typeof RUNTIME_ROLE, database?: string): Promise<string> {
  const credential = randomBytes(24).toString('hex')
  const admin = new Pool({ connectionString: superuserUrl, max: 1 })
  try { await admin.query(`ALTER ROLE ${role} PASSWORD '${credential}'`) } finally { await admin.end() }
  const base = new URL(superuserUrl)
  return `postgresql://${role}:${credential}@${base.host}/${database ?? base.pathname.slice(1)}`
}
