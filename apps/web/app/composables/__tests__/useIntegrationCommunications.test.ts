import { beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, ref, toValue } from 'vue'
import { IntegrationMessageTemplateListSchema, IntegrationSenderListSchema } from '@liwan/contracts'
vi.mock('@tanstack/vue-query', () => ({ useQuery: (options: unknown) => options, useMutation: (options: unknown) => options, useQueryClient: () => ({}) }))
import * as communications from '../useIntegrationCommunications'
const api = vi.fn()
beforeEach(() => {
  api.mockReset()
  vi.stubGlobal('computed', computed); vi.stubGlobal('ref', ref); vi.stubGlobal('toValue', toValue)
  vi.stubGlobal('useApi', () => ({ $api: api }))
})
type Query = { queryFn: (context: { signal: AbortSignal }) => Promise<any>; enabled: () => boolean }
describe('communication choices', () => {
  it('reads every sender page, keeps a repeated sender once and propagates a later-page refusal', async () => {
    const read = (communications as any).useIntegrationSenderOptions
    expect(read).toBeTypeOf('function')
    const query = read({ active: true }) as Query
    const signal = new AbortController().signal
    api.mockResolvedValueOnce({ items: Array.from({ length: 200 }, (_, id) => ({ id })), total: 201 }).mockResolvedValueOnce({ items: [{ id: 199 }, { id: 200 }], total: 202 })
    expect((await query.queryFn({ signal })).items).toHaveLength(201)
    expect(api.mock.calls.map(call => call[1].query.offset)).toEqual([0, 200])
    expect(api).toHaveBeenLastCalledWith('/api/v1/integrations/senders', { query: { active: true, limit: 200, offset: 200 }, schema: IntegrationSenderListSchema, signal })
    api.mockReset(); api.mockResolvedValueOnce({ items: [{ id: 1 }], total: 2 }).mockRejectedValueOnce(new Error('forbidden'))
    await expect(query.queryFn({ signal })).rejects.toThrow('forbidden')
  })
  it('loads account templates only for an enabled sender connection', async () => {
    const read = (communications as any).useIntegrationMessageTemplates
    expect(read).toBeTypeOf('function')
    const connection = ref<number | null>(null)
    const query = read(connection, true) as Query
    expect(query.enabled()).toBe(false)
    connection.value = 7
    expect(query.enabled()).toBe(true)
    const signal = new AbortController().signal
    await query.queryFn({ signal })
    expect(api).toHaveBeenCalledWith('/api/v1/integrations/messaging/templates', { query: { connection_id: 7 }, schema: IntegrationMessageTemplateListSchema, signal })
  })
})
