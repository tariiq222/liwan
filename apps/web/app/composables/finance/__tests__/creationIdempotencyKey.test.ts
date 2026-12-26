import { afterEach, expect, it, vi } from 'vitest'
import { useCreateFinanceBankStatement } from '../useFinanceBank'
import { useCreateJournalEntry } from '../useFinanceEntries'
import { useCreateFinanceInvoice } from '../useFinanceInvoices'

vi.mock('@tanstack/vue-query', async original => ({ ...await original<any>(), useMutation: (options: any) => options, useQueryClient: () => ({}) }))
afterEach(() => vi.unstubAllGlobals())

it.each([
  ['invoice', useCreateFinanceInvoice, '/api/v1/finance/invoices'],
  ['entry', useCreateJournalEntry, '/api/v1/finance/entries'],
  ['bank statement', useCreateFinanceBankStatement, '/api/v1/finance/bank-statements'],
] as const)('retries the same %s creation without duplicating it and rotates for revised intent or identity', async (_label, hook, path) => {
  const api = vi.fn().mockRejectedValue(new Error('response lost'))
  const identity = { value: { id: 7, company: { id: 3 } } }
  vi.stubGlobal('useMe', () => ({ me: identity }))
  vi.stubGlobal('useApi', () => ({ $api: api }))
  const mutation = hook() as any
  for (const body of [{ ref: 'original' }, { ref: 'original' }, { ref: 'revised' }]) await expect(mutation.mutationFn(body)).rejects.toThrow('response lost')
  identity.value = { id: 8, company: { id: 3 } }
  await expect(mutation.mutationFn({ ref: 'revised' })).rejects.toThrow('response lost')
  const calls = api.mock.calls
  expect(calls.map(([url]) => url)).toEqual([path, path, path, path])
  const keys = calls.map(([, options]) => options.headers?.['Idempotency-Key'])
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).toBe(keys[0])
  expect(keys[2]).not.toBe(keys[0])
  expect(keys[3]).not.toBe(keys[2])
  await expect((hook() as any).mutationFn({ ref: 'revised' })).rejects.toThrow('response lost')
  expect(api.mock.calls[4]![1].headers['Idempotency-Key']).not.toBe(keys[3])
})

it.each([useCreateFinanceInvoice, useCreateJournalEntry, useCreateFinanceBankStatement])('starts a new creation after a confirmed save', async (hook) => {
  const api = vi.fn().mockResolvedValue({ id: 9 })
  vi.stubGlobal('useMe', () => ({ me: { value: null } }))
  vi.stubGlobal('useApi', () => ({ $api: api }))
  const mutation = hook() as any
  await mutation.mutationFn({ ref: 'same' })
  await mutation.mutationFn({ ref: 'same' })
  const keys = api.mock.calls.map(([, options]) => options.headers?.['Idempotency-Key'])
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).not.toBe(keys[0])
})
