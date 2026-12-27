import { computed, ref, type ComputedRef } from 'vue'
import { describe, expect, it, vi } from 'vitest'

const options: { queryKey: ComputedRef<unknown>; queryFn: () => unknown }[] = []
const api = vi.fn()
const invalidate = vi.fn()
const mutations: { onSuccess: (saved: { id: number }) => Promise<void> }[] = []
vi.mock('@tanstack/vue-query', () => ({
  keepPreviousData: vi.fn(), useQuery: (config: typeof options[number]) => { options.push(config); return config },
  useMutation: (config: typeof mutations[number]) => { mutations.push(config); return config },
  useQueryClient: () => ({ invalidateQueries: invalidate, setQueryData: vi.fn() }),
}))
vi.stubGlobal('useApi', () => ({ $api: api }))
vi.stubGlobal('useMe', () => ({ me: ref({ company: { id: 2 } }) }))
const { useHelpdeskReference, useUpdateHelpdeskTicket } = await import('../useHelpdesk')

describe('ticket-specific helpdesk reference', () => {
  it('refreshes applicable stages after a ticket is reassigned to another team', async () => {
    useUpdateHelpdeskTicket()
    await mutations[0]!.onSuccess({ id: 4 })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['helpdesk', 'reference'] })
  })

  it('asks for the current ticket stages and keeps its cache separate from generic form references', async () => {
    const id = ref(4)
    useHelpdeskReference(computed(() => id.value))
    useHelpdeskReference()
    await options[0]!.queryFn()
    expect(api).toHaveBeenLastCalledWith('/api/v1/helpdesk/reference', expect.objectContaining({ query: { ticket_id: 4 } }))
    expect(options[0]!.queryKey.value).not.toEqual(options[1]!.queryKey.value)
    id.value = 5
    await options[0]!.queryFn()
    expect(api).toHaveBeenLastCalledWith('/api/v1/helpdesk/reference', expect.objectContaining({ query: { ticket_id: 5 } }))
    await options[1]!.queryFn()
    expect(api).toHaveBeenLastCalledWith('/api/v1/helpdesk/reference', expect.objectContaining({ query: undefined }))
  })

  it('shares one cache entry between a caller that names no ticket and one that passes null', () => {
    options.length = 0
    useHelpdeskReference()
    useHelpdeskReference(() => null)
    // The query client hashes a key as JSON, where null is kept and undefined is dropped.
    expect(JSON.stringify(options[1]!.queryKey.value)).toBe(JSON.stringify(options[0]!.queryKey.value))
  })
})
