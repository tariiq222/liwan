import { expect, it, vi } from 'vitest'
import { useCreateFinanceAsset, useDisposeFinanceAsset } from '../useFinanceAssets'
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
