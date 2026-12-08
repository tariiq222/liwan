import { Pool } from 'pg'
import { getConfig } from './config.js'
import { migrate } from './db.js'

const config = getConfig()
const pool = new Pool({ connectionString: config.databaseUrl })
try {
  const { before, after } = await migrate(pool, { paymentTokenKeyring: config.paymentTokenKeyring })
  // Standard error: the callers of the control plane read standard output as the command's result (an enrollment link,
  // JSON), and only this command reports the database version at all.
  console.error(`[control-plane] schema_migrations ${before ?? 'empty'} -> ${after ?? 'empty'}`)
} catch (error) {
  // A refused database (empty, unknown or newer) is reported as the one line it is, not as a stack trace.
  console.error(`control-migrate: ${error instanceof Error ? error.message : String(error)}`)
  process.exitCode = 1
} finally { await pool.end() }
