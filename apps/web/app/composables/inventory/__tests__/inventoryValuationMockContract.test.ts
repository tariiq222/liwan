import { beforeEach, describe, expect, it } from 'vitest'
import {
  InventoryClosingPostSchema, InventoryClosingPreviewSchema, InventorySettingsPresetListSchema, InventorySettingsSchema,
  InventoryStockAccountsMissingDetailsSchema, InventoryValuationInUseDetailsSchema, InventoryValuationStateSchema,
} from '@liwan/contracts'
import { handleInventory } from '../../../../e2e/inventory-mock-routes.mjs'

// The inventory mock answers the shapes of the contracts and follows the server's valuation rules, so it cannot drift.
async function call(method: string, path: string, body?: object, cookie = ''): Promise<{ status: number; body: unknown }> {
  let answer: { status: number; body: unknown } | undefined
  const url = new URL(`http://mock.example.test${path}`)
  const handled = await handleInventory(
    { method, headers: { cookie } },
    {},
    url.pathname,
    url,
    { json: (_res: unknown, status: number, payload: unknown) => { answer = { status, body: payload } }, readBody: async () => JSON.stringify(body ?? {}) },
  )
  expect(handled).toBe(true)
  return answer as { status: number; body: unknown }
}
const closing = (digest: string, date?: string) => call('POST', '/api/v1/inventory/valuation/closing', { digest, ...(date ? { date } : {}) })
const previewOf = async () => InventoryClosingPreviewSchema.parse((await call('GET', '/api/v1/inventory/valuation/closing-preview')).body)

describe('inventory valuation mock', () => {
  beforeEach(async () => {
    await call('POST', '/api/v1/__mock/reset-inventory')
  })

  it('carries the valuation keys on the settings and the presets, and drops them without Finance', async () => {
    const settings = InventorySettingsSchema.parse((await call('GET', '/api/v1/inventory/settings')).body)
    expect(settings).toMatchObject({ valuation: 'periodic', cost_method: 'standard', can_manage_valuation: true })
    const plain = InventorySettingsSchema.parse((await call('GET', '/api/v1/inventory/settings', undefined, 'mock_feature_off=finance.enabled')).body)
    expect(plain).not.toHaveProperty('valuation')
    const presets = InventorySettingsPresetListSchema.parse((await call('GET', '/api/v1/inventory/settings/presets')).body)
    expect(presets.items.find(item => item.key === 'trading')?.values).toEqual({ negative_stock: 'block', valuation: 'real_time', cost_method: 'average' })
    expect(InventorySettingsPresetListSchema.parse((await call('GET', '/api/v1/inventory/settings/presets', undefined, 'mock_feature_off=finance.enabled')).body).items[0]?.values).toEqual({ negative_stock: 'block' })
  })

  it('reads the state: what holds stock, the closing due, and that deliveries are off', async () => {
    const state = InventoryValuationStateSchema.parse((await call('GET', '/api/v1/inventory/valuation')).body)
    expect(state).toMatchObject({ valuation: 'periodic', deliveries_enabled: false, can_close: true, in_use: { stock_on_hand: 4, open_period_moves: 1 } })
    expect(state.closing).toMatchObject({ last_date: null, due: true, lines: 2, total_debit: 890 })
    expect(InventoryValuationStateSchema.parse((await call('GET', '/api/v1/inventory/valuation', undefined, 'mock_caps=reader')).body).can_close).toBe(false)
    expect((await call('GET', '/api/v1/inventory/valuation', undefined, 'mock_feature_off=finance.enabled')).status).toBe(403)
  })

  it('previews the gap between stock and the books, and names what blocks the post', async () => {
    const preview = await previewOf()
    expect(preview.totals).toEqual({ debit: 890, credit: 890 })
    expect(preview.lines.map(line => line.account.code)).toEqual(['131100', '131200'])
    expect(preview.blockers).toEqual([])
    const locked = InventoryClosingPreviewSchema.parse((await call('GET', '/api/v1/inventory/valuation/closing-preview?date=2026-10-15')).body)
    expect(locked.blockers).toContain('period_locked')
    const future = InventoryClosingPreviewSchema.parse((await call('GET', '/api/v1/inventory/valuation/closing-preview?date=2999-01-01')).body)
    expect(future.blockers).toContain('date_in_future')
    const missing = InventoryClosingPreviewSchema.parse((await call('GET', '/api/v1/inventory/valuation/closing-preview', undefined, 'mock_stock_accounts=missing')).body)
    expect(missing.blockers).toContain('stock_accounts_missing')
  })

  it('refuses a switch while stock is held and the books are open, and allows it after the closing', async () => {
    const refused = await call('PATCH', '/api/v1/inventory/settings', { valuation: 'real_time', revision: 1 })
    expect(refused).toMatchObject({ status: 422, body: { code: 'valuation_in_use', field: 'valuation' } })
    expect(InventoryValuationInUseDetailsSchema.parse((refused.body as { details: unknown }).details)).toMatchObject({ stock_on_hand: 4, unclosed_companies: 1 })
    expect((await call('GET', '/api/v1/inventory/settings')).body).toMatchObject({ valuation: 'periodic', revision: 1 })
    const posted = InventoryClosingPostSchema.parse((await closing((await previewOf()).digest)).body)
    expect(posted.entry.name).toBe('STJ/2026/00001')
    expect(await call('PATCH', '/api/v1/inventory/settings', { valuation: 'real_time', revision: 1 })).toMatchObject({ status: 200, body: { valuation: 'real_time', revision: 2 } })
  })

  it('refuses real time while the stock accounts are unset, and an unknown choice', async () => {
    await closing((await previewOf()).digest)
    const missing = await call('PATCH', '/api/v1/inventory/settings', { valuation: 'real_time', revision: 1 }, 'mock_stock_accounts=missing')
    expect(missing).toMatchObject({ status: 422, body: { code: 'stock_accounts_missing' } })
    expect(InventoryStockAccountsMissingDetailsSchema.parse((missing.body as { details: unknown }).details).missing).toContain('stock_journal')
    expect(await call('PATCH', '/api/v1/inventory/settings', { cost_method: 'lifo', revision: 1 })).toMatchObject({ status: 422, body: { code: 'invalid', field: 'cost_method' } })
  })

  it('posts only the digest it previewed and answers 409 when stock moved since', async () => {
    const preview = await previewOf()
    expect(await closing('stale')).toMatchObject({ status: 409, body: { code: 'closing_changed' } })
    expect(await call('POST', '/api/v1/inventory/valuation/closing', { digest: preview.digest }, 'mock_caps=reader')).toMatchObject({ status: 403 })
    expect(await closing(preview.digest, '2026-10-15')).toMatchObject({ status: 409 })
    expect((await closing(preview.digest)).status).toBe(200)
  })

  it('answers nothing_to_close to a repeat and reports the closing done', async () => {
    await closing((await previewOf()).digest)
    expect(await closing('any')).toMatchObject({ status: 422, body: { code: 'nothing_to_close' } })
    expect((await previewOf()).blockers).toEqual(['nothing_to_close'])
    expect(InventoryValuationStateSchema.parse((await call('GET', '/api/v1/inventory/valuation')).body).closing).toMatchObject({ due: false, lines: 0, last_date: expect.any(String) })
  })
})
