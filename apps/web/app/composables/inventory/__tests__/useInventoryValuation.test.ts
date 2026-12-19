import { beforeEach, describe, expect, it, vi } from 'vitest'
import { InventoryClosingPostSchema, InventoryClosingPreviewSchema, InventorySettingsSchema, InventoryValuationStateSchema } from '@liwan/contracts'

// vue-query is replaced by the options each composable hands it, so the request each one sends can be read and run.
const invalidateQueries = vi.fn()
const setQueryData = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries }),
}))

const $api = vi.fn()
const { useInventoryClosingPreview, usePostInventoryClosing, useInventoryValuationState } = await import('../useInventoryValuation')
const { useSaveInventorySettings } = await import('../useInventorySettings')

type Options = { queryFn: () => Promise<unknown>; queryKey: { value: readonly unknown[] }; enabled: { value: boolean }; mutationFn: (args: unknown) => Promise<unknown> }
const as = (value: unknown) => value as Options

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  vi.stubGlobal('useApi', () => ({ $api }))
  vi.stubGlobal('useMe', () => ({ me: { value: { company: { id: 4 } } } }))
})

describe('inventory valuation reads', () => {
  it('reads the state of the working company under the contract schema', async () => {
    const query = as(useInventoryValuationState())
    await query.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/inventory/valuation', { schema: InventoryValuationStateSchema })
    expect(query.queryKey.value).toEqual(['inventory', 'valuation', 'state', { companyId: 4 }])
  })

  it('previews the closing of one day and keeps each day under its own key', async () => {
    const query = as(useInventoryClosingPreview('2026-12-19', false))
    await query.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/inventory/valuation/closing-preview', { query: { date: '2026-12-19' }, schema: InventoryClosingPreviewSchema })
    expect(query.queryKey.value).toEqual(['inventory', 'valuation', 'preview', { companyId: 4, date: '2026-12-19' }])
    expect(query.enabled.value).toBe(false)
  })
})

describe('inventory valuation writes', () => {
  it('posts the previewed digest and day, then reads every valuation query again', async () => {
    const order: string[] = []
    $api.mockImplementation(async () => { order.push('post'); return { entry: { id: 1 } } })
    invalidateQueries.mockImplementation(async () => { order.push('invalidate') })
    await as(usePostInventoryClosing()).mutationFn({ date: '2026-12-19', digest: 'abc' })
    expect($api).toHaveBeenCalledWith('/api/v1/inventory/valuation/closing', { method: 'POST', body: { date: '2026-12-19', digest: 'abc' }, schema: InventoryClosingPostSchema })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['inventory', 'valuation'] })
    expect(order).toEqual(['post', 'invalidate'])
  })

  it('refreshes the valuation state after a settings save, which can switch the valuation', async () => {
    $api.mockResolvedValue({ negative_stock: 'block', revision: 2, can_manage: true })
    await as(useSaveInventorySettings()).mutationFn({ valuation: 'real_time', revision: 1 })
    expect($api).toHaveBeenCalledWith('/api/v1/inventory/settings', { method: 'PATCH', body: { valuation: 'real_time', revision: 1 }, schema: InventorySettingsSchema })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['inventory', 'valuation'] })
  })
})
