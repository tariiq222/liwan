import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// Same recorder as the template query tests: what is asserted is the request each hook makes and the cache it refreshes.
type Options = { queryKey?: unknown; enabled?: unknown; queryFn?: () => unknown; mutationFn?: (input: never) => unknown; onSuccess?: (data: unknown, input: unknown) => unknown; onSettled?: () => unknown }
const seen: Options[] = []
const queryClient = { invalidateQueries: vi.fn(async () => {}), setQueryData: vi.fn(), getQueryData: vi.fn() }
vi.mock('@tanstack/vue-query', () => ({
  keepPreviousData: undefined,
  useQuery: (options: Options) => { seen.push(options); return {} },
  useMutation: (options: Options) => { seen.push(options); return {} },
  useQueryClient: () => queryClient,
}))
const $api = vi.fn(async (_path: string, _options?: unknown): Promise<unknown> => ({ items: [], total: 0 }))
vi.stubGlobal('useApi', () => ({ $api }))
vi.stubGlobal('computed', Vue.computed)
vi.stubGlobal('toValue', Vue.toValue)

const hooks = await import('../useInboxAutomation')
const last = () => seen.at(-1)!

beforeEach(() => {
  seen.length = 0
  $api.mockClear()
  Object.values(queryClient).forEach(fn => fn.mockClear())
})

const HOURS = { timezone: 'Asia/Riyadh', days: [], holidays: [] }

describe('working hours hooks', () => {
  it('reads and writes the company hours with PUT and keeps the answer in the cache', async () => {
    hooks.useInboxWorkingHours()
    await last().queryFn!()
    expect($api).toHaveBeenCalledWith('/api/v1/inbox/working-hours', expect.objectContaining({ schema: expect.anything() }))
    hooks.useSaveInboxWorkingHours()
    await last().mutationFn!(HOURS as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/working-hours', expect.objectContaining({ method: 'PUT', body: HOURS }))
    last().onSuccess!(HOURS, HOURS)
    expect(queryClient.setQueryData).toHaveBeenCalledWith(hooks.inboxAutomationKeys.hours, HOURS)
  })

  it('reads a team\'s hours only with an id, and saves null to follow the company', async () => {
    hooks.useInboxTeamWorkingHours(null)
    expect(Vue.toValue(last().enabled as never)).toBe(false)
    hooks.useInboxTeamWorkingHours(3)
    expect(Vue.toValue(last().enabled as never)).toBe(true)
    await last().queryFn!()
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/teams/3/working-hours', expect.anything())
    hooks.useSaveInboxTeamWorkingHours(3)
    await last().mutationFn!(null as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/teams/3/working-hours', expect.objectContaining({ method: 'PUT', body: { working_hours: null } }))
  })
})

describe('channel automation hooks', () => {
  it('lists the channels an automation manager may pick from the automation route, not the channel-admin one', async () => {
    hooks.useInboxAutomationChannels()
    await last().queryFn!()
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/automation/channels', expect.objectContaining({ schema: expect.anything() }))
  })

  it('reads and patches one channel\'s automatic messages', async () => {
    hooks.useInboxChannelAutomation(5)
    expect(Vue.toValue(last().queryKey as never)).toEqual(['inbox', 'automation', 5])
    await last().queryFn!()
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/channels/5/automation', expect.anything())
    hooks.useSaveInboxChannelAutomation(5)
    await last().mutationFn!({ csat: {} } as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/channels/5/automation', expect.objectContaining({ method: 'PATCH' }))
    const saved = { channel_id: 5 }
    await last().onSuccess!(saved, {})
    expect(queryClient.setQueryData).toHaveBeenCalledWith(['inbox', 'automation', 5], saved)
    // TikTok may have refused what was switched on: the channel is what says so.
    expect(queryClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['inbox', 'channel', 5] })
  })
})

describe('rule hooks', () => {
  it('loads the whole ordered collection, up to the reorder cap', async () => {
    hooks.useInboxRules()
    await last().queryFn!()
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/rules', expect.objectContaining({ query: { limit: hooks.INBOX_RULES_LIMIT } }))
    expect(hooks.INBOX_RULES_LIMIT).toBe(500)
  })

  const listed = (...ids: number[]) => ({ items: ids.map(id => ({ id, name: `rule ${id}` })), total: ids.length })
  /** The list the cache holds after the last write to it. */
  const cached = (before: unknown) => {
    const next = queryClient.setQueryData.mock.lastCall![1]
    return typeof next === 'function' ? next(before) : next
  }

  it('edits a rule, tells the form before the list changes, and shows the answer', async () => {
    const order: string[] = []
    queryClient.setQueryData.mockImplementationOnce(() => { order.push('list') })
    hooks.useSaveInboxRule(() => order.push('form'))
    const answer = await last().mutationFn!({ id: 7, body: { active: false } } as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/rules/7', expect.objectContaining({ method: 'PATCH', body: { active: false } }))
    expect(answer).toBeDefined()
    last().onSuccess!({ id: 7, name: 'new' }, {})
    expect(order).toEqual(['form', 'list'])
    expect(cached(listed(6, 7))).toEqual({ items: [{ id: 6, name: 'rule 6' }, { id: 7, name: 'new' }], total: 2 })
    expect(cached(undefined)).toBeUndefined()
    last().onSettled!()
    expect(queryClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: hooks.inboxAutomationKeys.rules })
  })

  it('adds a rule and then puts it after the named one, hidden rules included', async () => {
    queryClient.getQueryData.mockReturnValue(listed(1, 2, 3))
    $api.mockResolvedValueOnce({ id: 9 }).mockResolvedValueOnce(listed(1, 9, 2, 3))
    hooks.useAddInboxRule()
    const added = await last().mutationFn!({ body: { name: 'a' }, after: 1 } as never)
    expect($api.mock.calls.map(([path, options]) => [path, (options as { body: unknown }).body])).toEqual([
      ['/api/v1/inbox/rules', { name: 'a' }], ['/api/v1/inbox/rules/reorder', { ids: [1, 9, 2, 3] }],
    ])
    expect(added).toEqual({ rule: { id: 9 }, list: listed(1, 9, 2, 3), refusal: null })
    last().onSuccess!(added, {})
    expect(cached(undefined)).toEqual(listed(1, 9, 2, 3))
  })

  it('keeps an added rule last, where the server put it, when its place is refused', async () => {
    const refusal = new Error('ids must list every rule exactly once')
    queryClient.getQueryData.mockReturnValue(listed(1, 2))
    $api.mockResolvedValueOnce({ id: 9, name: 'rule 9' }).mockRejectedValueOnce(refusal)
    hooks.useAddInboxRule()
    const added = await last().mutationFn!({ body: { name: 'a' }, after: null } as never)
    expect(added).toEqual({ rule: { id: 9, name: 'rule 9' }, list: listed(1, 2, 9), refusal })
    last().onSettled!()
    expect(queryClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: hooks.inboxAutomationKeys.rules })
  })

  it('fails when the rule itself is refused, and asks for no place', async () => {
    $api.mockRejectedValueOnce(new Error('no'))
    hooks.useAddInboxRule()
    await expect(last().mutationFn!({ body: { name: 'a' }, after: null } as never)).rejects.toThrow('no')
    expect($api).toHaveBeenCalledOnce()
  })

  it('deletes a rule, tells the form first, and reloads the list', async () => {
    const order: string[] = []
    queryClient.invalidateQueries.mockImplementationOnce(async () => { order.push('list') })
    hooks.useDeleteInboxRule(() => order.push('form'))
    await last().mutationFn!(7 as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/rules/7', { method: 'DELETE' })
    await last().onSuccess!(undefined, 7)
    await last().onSettled!()
    expect(order).toEqual(['form', 'list'])
  })

  it('posts the new order, reloads whatever the answer, and runs the dry run without a cache write', async () => {
    hooks.useReorderInboxRules()
    await last().mutationFn!([2, 1] as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/rules/reorder', expect.objectContaining({ method: 'POST', body: { ids: [2, 1] } }))
    last().onSuccess!({ items: [], total: 0 }, [2, 1])
    expect(queryClient.setQueryData).toHaveBeenCalledWith(hooks.inboxAutomationKeys.rules, { items: [], total: 0 })
    queryClient.setQueryData.mockClear()
    await last().onSettled!()
    expect(queryClient.invalidateQueries).toHaveBeenCalledWith({ queryKey: hooks.inboxAutomationKeys.rules })
    hooks.useTestInboxRules()
    await last().mutationFn!({ channel_id: 1, text: 'مرحبا', option_id: null, at: null } as never)
    expect($api).toHaveBeenLastCalledWith('/api/v1/inbox/rules/test', expect.objectContaining({ method: 'POST', body: { channel_id: 1, text: 'مرحبا', option_id: null, at: null } }))
    expect(queryClient.setQueryData).not.toHaveBeenCalled()
  })
})
