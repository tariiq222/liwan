import { randomBytes } from 'node:crypto'
import { Pool } from 'pg'

/** The roles of the control database (deploy/control-plane/control-roles.sql); the CI and local scripts create them with ensure-roles.sh before any suite runs. */
export const OWNER_ROLE = 'liwan_control_owner'
export const RUNTIME_ROLE = 'liwan_control_app'

/** The password this process gave each role: a role has one, so every URL for it stays valid however often it is asked for. */
const credentials = new Map<string, string>()

/**
 * The test cluster's URL for one of those roles on `database` (default: the one the superuser URL names). The first request
 * for a role gives it a fresh password through the superuser connection and later ones reuse it, so every URL stays valid
 * whatever the cluster's authentication.
 */
export async function roleUrl(superuserUrl: string, role: typeof OWNER_ROLE | typeof RUNTIME_ROLE, database?: string): Promise<string> {
  const base = new URL(superuserUrl)
  const key = `${base.host}/${role}`
  let credential = credentials.get(key)
  if (!credential) {
    credential = randomBytes(24).toString('hex')
    const admin = new Pool({ connectionString: superuserUrl, max: 1 })
    try { await admin.query(`ALTER ROLE ${role} PASSWORD '${credential}'`) } finally { await admin.end() }
    credentials.set(key, credential)
  }
  return `postgresql://${role}:${credential}@${base.host}/${database ?? base.pathname.slice(1)}`
}
