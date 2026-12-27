import { afterEach, expect, it, vi } from 'vitest'
import { useEligibleDepositCheques } from '../useFinanceCheques'
vi.mock('@tanstack/vue-query', async original => ({ ...await original<any>(), useQuery: (options: unknown) => options }))
afterEach(() => vi.unstubAllGlobals())

it('loads every eligible cheque page with one captured journal and date', async () => {
  const params = { journal_id: 3, deposit_date: '2026-12-01' }
  const api = vi.fn(async (_url: string, options: { query: { offset?: number; limit?: number; journal_id: number; deposit_date: string }; signal: AbortSignal }) => {
    const offset = options.query.offset ?? 0
    const limit = options.query.limit ?? 50
    params.journal_id = 9
    return { items: Array.from({ length: Math.min(limit, 205 - offset) }, (_, index) => ({ id: offset + index + 1 })), total: 205 }
  })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  const query = useEligibleDepositCheques(params) as any
  const signal = new AbortController().signal
  const result = await query.queryFn({ queryKey: query.queryKey.value, signal })
  expect(result.items).toHaveLength(205)
  expect(result.total).toBe(205)
  expect(api.mock.calls.length).toBeGreaterThan(1)
  expect(api.mock.calls.every(([, options]) => options.query.journal_id === 3 && options.query.deposit_date === '2026-12-01' && options.signal === signal)).toBe(true)
  expect(result.items.at(-1)?.id).toBe(205)
})
