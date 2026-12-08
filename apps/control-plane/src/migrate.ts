import { Pool } from 'pg'
import { migrate, requireOwnerRole } from './db.js'

// The one command that changes the schema. It reads its own variable and nothing else of the service configuration: the
// services hold the runtime role's URL and never see this one (getConfig refuses to start if they do).
const MIGRATION_URL = 'CONTROL_MIGRATION_DATABASE_URL'

const databaseUrl = process.env[MIGRATION_URL]
if (!databaseUrl) {
  console.error(`control-migrate: ${MIGRATION_URL} is required`)
  process.exit(1)
}
const pool = new Pool({ connectionString: databaseUrl })
try {
  await requireOwnerRole(pool)
  // The payment ring (PAYMENT_TOKEN_KEYS, PAYMENT_TOKEN_KEY_ID) is the one other input, and the payment-token data step of
  // schema_088 reads it from this environment itself, only when the database holds a text token to seal.
  const { before, after } = await migrate(pool)
  // Standard error: the callers of the control plane read standard output as the command's result (an enrollment link,
  // JSON), and only this command reports the database version at all.
  console.error(`[control-plane] schema_migrations ${before ?? 'empty'} -> ${after ?? 'empty'}`)
} catch (error) {
  // A refused database (empty, unknown or newer) is reported as the one line it is, not as a stack trace.
  console.error(`control-migrate: ${error instanceof Error ? error.message : String(error)}`)
  process.exitCode = 1
} finally { await pool.end() }
