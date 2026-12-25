import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Pool } from 'pg'
import { describe, expect, it } from 'vitest'
import type { Config } from '../../config.js'
import { eventHandlers } from '../../events/handlers.js'
import { MAPPING } from './support.js'

const NAME = 'LIWAN_BILLING_SOURCE_INVOICES_FROM'
const ROOT = fileURLToPath(new URL('../../..', import.meta.url))
const MAPPING_FILE = fileURLToPath(new URL('../../../../../deploy/control-plane/billing-source-mapping.example.json', import.meta.url))
const secret = () => randomBytes(32).toString('hex')

/** An entry point with the billing source mapped, a database nothing listens on, the given variables and nothing inherited from this shell. */
function startEntry(entry: string, extra: Record<string, string> = {}): Promise<{ code: number | null; stderr: string }> {
  const env = {
    PATH: process.env.PATH, HOME: process.env.HOME, CONTROL_INSTALLATION_ID: 'vendor-cutoff-test', CONTROL_SERVICE_KEY: secret(), PAYMENT_TOKEN_KEYS: `p1:${secret()}`, PAYMENT_TOKEN_KEY_ID: 'p1',
    LIWAN_CLI_INVENTORY: '/tmp/inventory.json', LIWAN_CLI_STATE_DIR: '/tmp/state', LIWAN_REPOSITORY_ROOT: '/tmp/repository', CONTROL_DATABASE_URL: 'postgres://liwan@127.0.0.1:1/unused',
    LIWAN_SOURCE_URL: 'https://liwan.example.com', LIWAN_EVENTS_SECRET: `whsec_${'s'.repeat(43)}`, LIWAN_BILLING_SOURCE_MAPPING: MAPPING_FILE, ...extra,
  }
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--import', 'tsx', entry], { cwd: ROOT, env: env as NodeJS.ProcessEnv, stdio: ['ignore', 'ignore', 'pipe'], timeout: 90_000 })
    let stderr = ''
    child.stderr.on('data', data => { stderr += data })
    child.on('error', reject)
    child.on('close', code => resolve({ code, stderr }))
  })
}

describe('the paid-invoices cutoff at process start', () => {
  it('stops the control API before it reaches the database when the mapping is set without it, naming the variable', async () => {
    const { code, stderr } = await startEntry('src/main.ts')
    expect(stderr).toContain(`${NAME} is required`)
    expect(stderr).not.toContain('ECONNREFUSED')
    expect(code).toBe(1)
  }, 120_000)

  it('lets the control API past its configuration to the database once it is set', async () => {
    const { stderr } = await startEntry('src/main.ts', { [NAME]: '2026-12-24T00:00:00Z' })
    expect(stderr).toContain('ECONNREFUSED')
    expect(stderr).not.toContain(NAME)
  }, 120_000)

  it('stops the shared worker right after its configuration when it has the key without it, naming the variable and no value', async () => {
    const scratch = mkdtempSync(join(tmpdir(), 'liwan-cutoff-start-'))
    try {
      const permit = join(scratch, 'worker-permit')
      writeFileSync(permit, JSON.stringify({ commit: 'a'.repeat(40), state: 'committed', at: '2026-12-05T11:00:00Z' }))
      const { code, stderr } = await startEntry('src/shared-worker-main.ts', { LIWAN_LOCAL_WORKER_PERMIT: permit, LIWAN_BILLING_SOURCE_KEY: `liwan_sk_${randomBytes(32).toString('base64url')}` })
      expect(stderr).toContain(`${NAME} is required`)
      expect(stderr).not.toMatch(/liwan_sk_|whsec_|[0-9a-f]{64}|liwan\.example\.com/)
      expect(code).toBe(1)
    } finally { rmSync(scratch, { recursive: true, force: true }) }
  }, 120_000)

  it('lets the control-admin CLI past its configuration to the database without it', async () => {
    const { code, stderr } = await startEntry('src/admin.ts')
    expect(stderr).toContain('ECONNREFUSED')
    expect(stderr).not.toContain(NAME)
    expect(code).toBe(1)
  }, 120_000)

  it('refuses to build the event handlers without it', () => {
    const billingSource = { sourceUrl: 'https://liwan.example.com', mapping: MAPPING, pullIntervalMs: 300_000, alertAfterMs: 1_800_000 }
    const handlersWith = (source: Config['billingSource']) => () => eventHandlers({ pool: {} as Pool, config: { billingSource: source } as Config })
    expect(handlersWith(billingSource)).toThrow(`${NAME} is required`)
    expect(handlersWith({ ...billingSource, invoicesFrom: new Date('2026-12-24T00:00:00Z') })()).toHaveLength(4)
  })
})
