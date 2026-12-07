import { Pool } from 'pg'
import { getConfig } from './config.js'
import { migrate } from './db.js'

const pool = new Pool({ connectionString: getConfig().databaseUrl })
try { await migrate(pool) } catch (error) {
  // A refused database (empty, unknown or newer) is reported as the one line it is, not as a stack trace.
  console.error(`control-migrate: ${error instanceof Error ? error.message : String(error)}`)
  process.exitCode = 1
} finally { await pool.end() }
