import { expect, it, vi } from 'vitest'
import { useCorrectFinanceAsset, useCreateFinanceAsset, useDisposeFinanceAsset, useResetFinanceAssetToDraft, useReverseFinanceAssetLine } from '../useFinanceAssets'
const state = vi.hoisted(() => ({ qc: null as any }))
vi.mock('@tanstack/vue-query', async original => ({ ...await original<any>(), useMutation: (options: any) => options, useQueryClient: () => state.qc }))

function harness() {
  const api = vi.fn(async () => ({ id: 7 }))
  vi.stubGlobal('useMe', () => ({ me: { value: null } }))
  vi.stubGlobal('useApi', () => ({ $api: api }))
  return api
}

type Call = [string, { method: string; headers: Record<string, string> }]

/** Every request a form sends carries one key, so a retry replays the first answer instead of repeating the write. */
it.each([
  ['create', useCreateFinanceAsset, '/api/v1/finance/assets'],
  ['dispose', useDisposeFinanceAsset, '/api/v1/finance/assets/5/dispose'],
] as const)('sends one Idempotency-Key on every asset %s request', async (_label, hook, path) => {
  const api = harness()
  const mutation = hook() as any
  await mutation.mutationFn({ id: 5, body: {} })
  await mutation.mutationFn({ id: 5, body: {} })
  const calls = api.mock.calls as unknown as Call[]
  expect(calls.map(call => call[0])).toEqual([path, path])
  const [first, second] = calls.map(call => call[1].headers['Idempotency-Key'])
  expect(first).toBeTruthy()
  expect(second).toBe(first)
  expect(calls.every(call => call[1].method === 'POST')).toBe(true)
})

it.each([
  ['correct', useCorrectFinanceAsset, '/api/v1/finance/assets/5/correct', false],
  ['reverse', useReverseFinanceAssetLine, '/api/v1/finance/assets/5/lines/8/reverse', true],
] as const)('replays the same %s request but rotates keys for a revised request', async (_label, hook, path, entriesChanged) => {
  const api = harness()
  api.mockRejectedValueOnce(new Error('response lost')).mockRejectedValueOnce(new Error('response lost')).mockResolvedValueOnce({ id: 5 })
  const keyClient = { invalidateQueries: vi.fn(), setQueryData: vi.fn() }
  state.qc = keyClient
  const mutation = hook() as any
  const original = { id: 5, lineId: 8, body: { reason: 'First' } }
  await expect(mutation.mutationFn(original)).rejects.toThrow('response lost')
  await expect(mutation.mutationFn({ ...original, body: { ...original.body } })).rejects.toThrow('response lost')
  const result = await mutation.mutationFn({ ...original, body: { reason: 'Revised' } })
  const calls = api.mock.calls as unknown as Call[]
  expect(calls.map(call => call[0])).toEqual([path, path, path])
  const [first, same, revised] = calls.map(call => call[1].headers['Idempotency-Key'])
  expect(first).toBeTruthy()
  expect(same).toBe(first)
  expect(revised).not.toBe(first)
  await mutation.onSuccess(result, original)
  expect(keyClient.setQueryData).toHaveBeenCalledWith(['finance', 'assets', 'record', 5], result)
  expect(keyClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['finance', 'assets'] })
  expect(keyClient.invalidateQueries).toHaveBeenCalledTimes(entriesChanged ? 2 : 1)
  if (entriesChanged) expect(keyClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['finance', 'entries'] })
})

it('resets with an empty POST and refreshes the asset cache', async () => {
  const api = harness()
  state.qc = { invalidateQueries: vi.fn(), setQueryData: vi.fn() }
  const mutation = useResetFinanceAssetToDraft() as any
  const result = await mutation.mutationFn(5)
  expect(api).toHaveBeenCalledWith('/api/v1/finance/assets/5/reset-to-draft', expect.objectContaining({ method: 'POST', body: {} }))
  await mutation.onSuccess(result, 5)
  expect(state.qc.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['finance', 'assets'] })
})

it.each([
  ['create', useCreateFinanceAsset],
  ['dispose', useDisposeFinanceAsset],
] as const)('gives two asset %s forms different keys', async (_label, hook) => {
  const api = harness()
  await (hook() as any).mutationFn({ id: 5, body: {} })
  await (hook() as any).mutationFn({ id: 5, body: {} })
  const keys = (api.mock.calls as unknown as Call[]).map(call => call[1].headers['Idempotency-Key'])
  expect(keys[0]).toBeTruthy()
  expect(keys[0]).not.toBe(keys[1])
})
