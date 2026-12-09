import { getConfig } from './config.js'
import { createPool, requireServingDatabase } from './db.js'
import { resealAll } from './reseal.js'

const check = process.argv.slice(2).includes('--check')
const config = getConfig()
const pool = createPool(config.databaseUrl)
try {
  await requireServingDatabase(pool)
  const { census, ok } = await resealAll(pool, { admin: config.admin?.keyring, paymentTokens: config.paymentTokenKeyring }, check)
  console.log(JSON.stringify(census))
  if (!ok) process.exitCode = 1
} catch (error) {
  console.error(`reseal: ${error instanceof Error ? error.message : 'command failed'}`)
  process.exitCode = 1
} finally { await pool.end() }
