import { createApp } from './http.js'
import { getConfig, requireInvoiceCutoff } from './config.js'
import { createPool, requireServingDatabase } from './db.js'
import { syncProviderFile } from './ai-provider/sync.js'
import { startServiceNoncePruning } from './service-nonces.js'
import { requireProductionAllowlist } from './platform/config.js'

const config = getConfig()
requireProductionAllowlist(config.platform, process.env)
if (config.billingSource) requireInvoiceCutoff(config.billingSource)
const pool = createPool(config.databaseUrl, { max: 10 })
await requireServingDatabase(pool)
await syncProviderFile(pool, config)
const server = createApp(pool, config)
let closing = false
let stopPruning: (() => void) | undefined
server.on('error', () => { console.error('[control-plane] HTTP server error') })
server.once('listening', () => { if (!closing) stopPruning = startServiceNoncePruning(pool) })
server.listen(config.port, config.host)
const shutdown = async () => {
  if (closing) return
  closing = true
  stopPruning?.()
  await new Promise<void>(resolve => server.close(() => resolve()))
  await pool.end()
}
process.once('SIGTERM', () => { void shutdown() })
process.once('SIGINT', () => { void shutdown() })
