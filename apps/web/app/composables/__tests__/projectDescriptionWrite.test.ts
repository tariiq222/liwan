import { afterEach, expect, it, vi } from 'vitest'
import { useCreateProject, useUpdateProject } from '../useProjects'

const state = vi.hoisted(() => ({ cached: undefined as unknown }))
vi.mock('@tanstack/vue-query', async importOriginal => ({
  ...await importOriginal<object>(),
  useQueryClient: () => ({ cancelQueries: async () => {}, getQueryData: () => ({ id: 1 }), setQueryData: (_: unknown, value: unknown) => { state.cached = value } }),
  useMutation: (options: unknown) => options,
}))
afterEach(() => vi.unstubAllGlobals())

it('encodes the plain-text description on every project write, including the optimistic one', async () => {
  const $api = vi.fn(async () => ({}))
  vi.stubGlobal('useApi', () => ({ $api }))
  const create = useCreateProject() as unknown as { mutationFn: (body: object) => Promise<unknown> }
  const update = useUpdateProject() as unknown as { mutationFn: (input: object) => Promise<unknown>, onMutate: (input: object) => Promise<unknown> }
  await create.mutationFn({ name: 'A', description: 'a < b\nc' })
  await update.mutationFn({ id: 1, patch: { description: 'a < b\nc' } })
  await update.mutationFn({ id: 1, patch: { name: 'B' } })
  await update.onMutate({ id: 1, patch: { description: 'x\ny' } })
  expect($api.mock.calls.map(call => (call as unknown as [string, { body: object }])[1].body)).toEqual([
    { name: 'A', description: 'a &lt; b<br>c' }, { description: 'a &lt; b<br>c' }, { name: 'B' },
  ])
  expect(state.cached).toEqual({ id: 1, description_html: 'x<br>y' })
})
