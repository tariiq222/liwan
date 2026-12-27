import { describe, expect, it } from 'vitest'
import { InventoryProductPickListSchema } from '@liwan/contracts'
import { handleInventory } from '../../../../e2e/inventory-mock-routes.mjs'

// The inventory mock's variant pick list answers the contract, offers stock-tracked products only and needs the manage right.
async function pick(query = '', cookie = ''): Promise<{ status: number; body: unknown }> {
  let answer: { status: number; body: unknown } | undefined
  const url = new URL(`http://mock.example.test/api/v1/inventory/products/pick${query}`)
  const handled = await handleInventory(
    { method: 'GET', headers: { cookie } },
    {},
    url.pathname,
    url,
    { json: (_res: unknown, status: number, payload: unknown) => { answer = { status, body: payload } }, readBody: async () => '' },
  )
  expect(handled).toBe(true)
  return answer as { status: number; body: unknown }
}
const listOf = async (query?: string) => InventoryProductPickListSchema.parse((await pick(query)).body)

describe('inventory product pick mock', () => {
  it('lists the goods, searches them and pages them', async () => {
    const all = await listOf()
    expect(all.items.map(item => item.id)).toEqual([201, 202, 203, 204])
    expect((await listOf(`?q=${encodeURIComponent('عسل')}`)).items.map(item => item.id)).toEqual([202])
    const first = await listOf('?limit=1')
    expect([first.items.length, first.total]).toEqual([1, 4])
  })

  it('refuses a reader', async () => {
    expect((await pick('', 'mock_caps=reader')).status).toBe(403)
  })
})
