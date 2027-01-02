import type { Pool } from 'pg'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createDemoCrmReadiness, CRM_PROBE_EVERY_MS, demoCrmBinding, demoCrmReady } from '../crm-readiness.js'
import type { CrmReadiness } from '../crm-client.js'
import { settings } from './support-surface.js'

const running = new AbortController().signal
const registration: CrmReadiness = { company_id: 1, intake_id: 1, submission_purpose: 'registration' }
const quote: CrmReadiness = { company_id: 1, intake_id: 2, submission_purpose: 'quote' }
function database() {
  let owner: unknown, binding: Buffer | null = null, expires = 0
  const query = vi.fn(async (sql: string, values: unknown[] = []) => {
    let rowCount = 0
    if (sql.includes('INSERT INTO demo_crm_readiness')) { owner = values[0]; binding = null; expires = 0; rowCount = 1 }
    else if (sql.includes('UPDATE demo_crm_readiness') && owner === values[0]) {
      binding = sql.includes('binding_hash=NULL') ? null : values[1] as Buffer
      expires = binding ? performance.now() + Number(values[2]) * 1000 : 0
      rowCount = 1
    } else if (sql.includes('SELECT 1 FROM demo_crm_readiness')) {
      rowCount = binding?.equals(values[0] as Buffer) && expires > performance.now() && (!values[1] || values[1] === owner) ? 1 : 0
    }
    return { rows: rowCount ? [{}] : [], rowCount }
  })
  return { pool: { query } as unknown as Pool, query, expire: () => { expires = 0 } }
}
afterEach(() => vi.restoreAllMocks())

describe('worker CRM pair admission evidence', () => {
  it('refuses missing evidence, binds the valid pair to only its URL and registration key, and rate limits probes', async () => {
    const db = database()
    const crm = { readiness: vi.fn(async (key: string) => key === settings.crmKey ? registration : quote) }
    expect(await demoCrmReady(db.pool, settings)).toBe(false)
    const worker = createDemoCrmReadiness({ pool: db.pool, settings, crm })
    expect(await worker.verify(running)).toBe(true)
    expect(await worker.verify(running)).toBe(true)
    expect(crm.readiness).toHaveBeenCalledTimes(2)
    const apiSettings = { ...settings, crmQuoteKey: undefined }
    expect(await demoCrmReady(db.pool, apiSettings)).toBe(true)
    expect(await demoCrmReady(db.pool, { ...settings, crmKey: 'changed' })).toBe(false)
    expect(await demoCrmReady(db.pool, { ...settings, crmUrl: 'https://elsewhere.example.test' })).toBe(false)
    const writes = db.query.mock.calls.filter(([sql]) => !sql.startsWith('SELECT'))
    for (const secret of [settings.crmKey, settings.crmQuoteKey!]) expect(JSON.stringify(writes)).not.toContain(secret)
    expect(demoCrmBinding(settings)).toHaveLength(32)
    db.expire()
    expect(await worker.verify(running)).toBe(false)
  })

  it.each([
    ['absent', { ...settings, crmQuoteKey: undefined }, registration, quote],
    ['same key', { ...settings, crmQuoteKey: settings.crmKey }, registration, quote],
    ['same intake', settings, registration, { ...quote, intake_id: 1 }],
    ['different company', settings, registration, { ...quote, company_id: 2 }],
    ['reversed roles', settings, quote, registration],
    ['wrong registration', settings, { ...registration, submission_purpose: 'quote' as const }, quote],
  ])('refuses %s without publishing evidence', async (_name, configured, first, second) => {
    const db = database(), crm = { readiness: vi.fn(async (key: string) => key === configured.crmKey ? first : second) }
    expect(await createDemoCrmReadiness({ pool: db.pool, settings: configured, crm }).verify(running)).toBe(false)
    expect(await demoCrmReady(db.pool, configured)).toBe(false)
    if (!configured.crmQuoteKey || configured.crmQuoteKey === configured.crmKey) expect(crm.readiness).not.toHaveBeenCalled()
  })

  it('renews without flapping and invalidates immediately on outage; a new boot revokes old worker proof', async () => {
    let clock = 100
    vi.spyOn(performance, 'now').mockImplementation(() => clock)
    const db = database()
    const crm = { readiness: vi.fn(async (key: string) => key === settings.crmKey ? registration : quote) }
    const worker = createDemoCrmReadiness({ pool: db.pool, settings, crm })
    expect(await worker.verify(running)).toBe(true)
    clock += CRM_PROBE_EVERY_MS
    crm.readiness.mockImplementation(async key => {
      expect(await demoCrmReady(db.pool, settings)).toBe(true)
      return key === settings.crmKey ? registration : quote
    })
    expect(await worker.verify(running)).toBe(true)
    clock += CRM_PROBE_EVERY_MS
    crm.readiness.mockRejectedValue(new Error(`private ${settings.crmQuoteKey}`))
    expect(await worker.verify(running)).toBe(false)
    expect(await demoCrmReady(db.pool, settings)).toBe(false)
    const replacement = createDemoCrmReadiness({ pool: db.pool, settings, crm: { readiness: async key => key === settings.crmKey ? registration : quote } })
    expect(await replacement.verify(running)).toBe(true)
    expect(await worker.verify(running)).toBe(false)
    await replacement.clear()
    expect(await demoCrmReady(db.pool, settings)).toBe(false)
  })

  it('never uses a replacement generation proof from the old worker cache', async () => {
    const db = database()
    const crm = { readiness: vi.fn(async (key: string) => key === settings.crmKey ? registration : quote) }
    const oldWorker = createDemoCrmReadiness({ pool: db.pool, settings, crm })
    expect(await oldWorker.verify(running)).toBe(true)
    const replacement = createDemoCrmReadiness({ pool: db.pool, settings, crm })
    expect(await replacement.verify(running)).toBe(true)
    expect(await demoCrmReady(db.pool, settings)).toBe(true)
    expect(await oldWorker.verify(running)).toBe(false)
    expect(crm.readiness).toHaveBeenCalledTimes(4)
  })

  it('disabled demos clear previous readiness without stopping unrelated work', async () => {
    const db = database(), crm = { readiness: async (key: string) => key === settings.crmKey ? registration : quote }
    expect(await createDemoCrmReadiness({ pool: db.pool, settings, crm }).verify(running)).toBe(true)
    expect(await createDemoCrmReadiness({ pool: db.pool }).verify(running)).toBe(false)
    expect(await demoCrmReady(db.pool, settings)).toBe(false)
  })
})
