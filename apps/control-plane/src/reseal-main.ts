import { Pool } from 'pg'
import { getConfig } from './config.js'
import { resealAll } from './reseal.js'

const check = process.argv.slice(2).includes('--check')
const config = getConfig()
const pool = new Pool({ connectionString: config.databaseUrl })
try {
  const { census, ok } = await resealAll(pool, { admin: config.admin?.keyring, paymentTokens: config.paymentTokenKeyring }, check)
  console.log(JSON.stringify(census))
  if (!ok) process.exitCode = 1
} finally { await pool.end() }
