import { beforeEach, describe, expect, it, vi } from 'vitest'
import { FinanceInvoiceDetailSchema, FinanceInvoicePostSchema } from '@liwan/contracts'

const setQueryData = vi.fn()
const invalidateQueries = vi.fn()
const cancelQueries = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries, cancelQueries }),
  keepPreviousData: 'keep',
}))

const $api = vi.fn()
const { useFinanceInvoiceTransition, financeInvoiceKeys } = await import('../useFinanceInvoices')

type Options = {
  mutationFn: (input: { id: number; action: 'post' | 'cancel' | 'reset-to-draft' }) => Promise<unknown>
  onSuccess: (answer: unknown, input: unknown, owner?: string) => void
}

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  cancelQueries.mockReset()
  vi.stubGlobal('useApi', () => ({ $api }))
  vi.stubGlobal('useMe', () => ({ me: { value: { id: 2, company: { id: 1 } } } }))
})

describe('invoice action warnings', () => {
  it('parses posting with the action-only warnings schema and other moves with the plain detail schema', async () => {
    await (useFinanceInvoiceTransition() as unknown as Options).mutationFn({ id: 9, action: 'post' })
    expect($api).toHaveBeenLastCalledWith('/api/v1/finance/invoices/9/post', { method: 'POST', body: {}, schema: FinanceInvoicePostSchema })
    await (useFinanceInvoiceTransition() as unknown as Options).mutationFn({ id: 9, action: 'cancel' })
    expect($api).toHaveBeenLastCalledWith('/api/v1/finance/invoices/9/cancel', { method: 'POST', body: {}, schema: FinanceInvoiceDetailSchema })
  })

  it('returns the warnings to the caller while caching only the invoice detail', async () => {
    const post = useFinanceInvoiceTransition() as unknown as Options
    const answer = { id: 9, name: 'INV/9', warnings: ['credit_limit_exceeded'] }
    const input = { id: 9, action: 'post' as const }
    const owner = '1:2'
    post.onSuccess(answer, input, owner)
    expect(setQueryData).toHaveBeenCalledWith(financeInvoiceKeys.record(9), { id: 9, name: 'INV/9' })
    const cached = setQueryData.mock.calls[0]![1] as Record<string, unknown>
    expect(cached).not.toHaveProperty('warnings')
    expect(cancelQueries).toHaveBeenCalledWith({ queryKey: financeInvoiceKeys.record(9) })
  })

  it('keeps the warnings off the cached record when the answer is returned to the record page', async () => {
    const post = useFinanceInvoiceTransition() as unknown as Options
    const input = { id: 9, action: 'post' as const }
    $api.mockResolvedValueOnce({ id: 9, name: 'INV/9', warnings: ['credit_limit_exceeded'] })
    const answer = await post.mutationFn(input) as { warnings: string[] }
    expect(answer.warnings).toEqual(['credit_limit_exceeded'])
    // A cancel/reset answer gets an empty warnings list so the record page can read it uniformly.
    $api.mockResolvedValueOnce({ id: 9, name: 'INV/9' })
    const cancelled = await post.mutationFn({ id: 9, action: 'cancel' }) as { warnings: string[] }
    expect(cancelled.warnings).toEqual([])
  })
})
