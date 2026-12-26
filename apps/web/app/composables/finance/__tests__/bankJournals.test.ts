import { afterEach, expect, it, vi } from 'vitest'
import { useFinanceBankJournals } from '../useFinanceBank'
vi.mock('@tanstack/vue-query', async original => ({ ...await original<any>(), useQuery: (options: any) => options }))
afterEach(() => vi.unstubAllGlobals())

it('offers both bank and cash journals without unrelated ledger types and retains later pages', async () => {
  const api = vi.fn(async (_path, { query }) => {
    if (query.type === 'cash') return { items: [{ id: 9, type: 'cash' }], total: 1 }
    return query.offset ? { items: [{ id: 8, type: 'bank' }], total: 201 } : { items: Array.from({ length: 200 }, (_, id) => ({ id: id + 10, type: 'bank' })), total: 201 }
  })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  const query = useFinanceBankJournals() as any
  const result = await query.queryFn({ signal: new AbortController().signal })
  expect(result.items.some((journal: any) => journal.id === 9 && journal.type === 'cash')).toBe(true)
  expect(result.items.some((journal: any) => journal.id === 8)).toBe(true)
  expect(result.items).toHaveLength(202)
  expect(result.total).toBe(202)
})
