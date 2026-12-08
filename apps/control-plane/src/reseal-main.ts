import { getConfig } from './config.js'
import { createPool, requireServingDatabase } from './db.js'
import { resealAll } from './reseal.js'

const check = process.argv.slice(2).includes('--check')
const config = getConfig()
if (!config.admin) {
  console.error('reseal: ADMIN_SECRET_KEYS and ADMIN_SECRET_KEY_ID are required')
  process.exit(2)
}
const pool = createPool(config.databaseUrl)
try {
  await requireServingDatabase(pool)
  const { census, ok } = await resealAll(pool, config.admin.keyring, check)
  console.log(JSON.stringify(census))
  if (!ok) process.exitCode = 1
} catch (error) {
  console.error(`reseal: ${error instanceof Error ? error.message : 'command failed'}`)
  process.exitCode = 1
} finally { await pool.end() }
