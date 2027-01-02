import type { Pool } from 'pg'

export const LAB_DATABASE = 'liwan_control_scratch_ovh_only'
export const LAB_ROLE = 'trial_only'
export const LAB_TABLES = [
  'commercial_outbox', 'demo_claims', 'demo_codes', 'demo_crm_readiness', 'demo_deliveries', 'demo_handoffs',
  'demo_quotes', 'demo_registry_state', 'demo_requests', 'demo_sessions', 'service_nonces',
] as const
export const MAX_VISITORS = 10
export const MAX_HELD = 1

/** No normal control-plane configuration, provider secrets or alternate PostgreSQL destination is accepted. */
export function labConnection(env: NodeJS.ProcessEnv): string {
  if (env.LAB_DEMO_ENABLED !== 'isolated-ovh-only') throw new Error('lab_switch_required')
  if (Object.keys(env).some(key => /^(?:CONTROL_|LIWAN_|PG|SMTP_|CRM_|SMS_|TWILIO_|MOYASAR_|STRIPE_|TURNSTILE_)/.test(key))) throw new Error('non_lab_configuration_refused')
  let url: URL
  try { url = new URL(env.DATABASE_URL ?? '') } catch { throw new Error('lab_database_required') }
  if (url.protocol !== 'postgresql:' || url.hostname !== 'db' || url.port !== '5432' || url.username !== LAB_ROLE ||
      url.pathname !== `/${LAB_DATABASE}` || !/^[a-f0-9]{32,128}$/.test(url.password) || url.search || url.hash) throw new Error('lab_database_refused')
  return url.href
}

export function trialInput(value: unknown): { hold: boolean } {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).some(key => key !== 'hold') ||
      ('hold' in value && typeof value.hold !== 'boolean')) throw new Error('invalid_lab_request')
  return { hold: 'hold' in value && value.hold === true }
}

/** Check actual connected identity and a closed table allowlist before the handler or worker can query anything. */
export async function assertLabDatabase(pool: Pool): Promise<void> {
  const identity = (await pool.query<{ db: string; role: string; session_role: string; elevated: boolean }>(
    `SELECT current_database() AS db,current_user AS role,session_user AS session_role,
      (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR rolreplication OR
       EXISTS (SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)) AS elevated
      FROM pg_roles WHERE rolname=current_user`)).rows[0]
  if (!identity || identity.db !== LAB_DATABASE || identity.role !== LAB_ROLE || identity.session_role !== LAB_ROLE || identity.elevated) throw new Error('lab_identity_refused')
  const tables = (await pool.query<{ schemaname: string; tablename: string }>(
    "SELECT schemaname,tablename FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%' ORDER BY schemaname,tablename")).rows
  if (tables.length !== LAB_TABLES.length || tables.some((table, index) => table.schemaname !== 'public' || table.tablename !== LAB_TABLES[index])) throw new Error('lab_schema_refused')
}
