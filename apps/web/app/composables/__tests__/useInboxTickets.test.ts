import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

type Variables = { conversationId: number; body: { subject: string } }
type Mutation = { mutationFn: (variables: Variables) => unknown; onSuccess: (ticket: unknown, variables: Variables) => unknown; onError: (error: unknown, variables: Variables) => unknown }
const options: Mutation[] = []
const invalidate = vi.fn()
const api = vi.fn()
const held = new Set<string>()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (config: unknown) => config,
  useMutation: (config: Mutation) => { options.push(config); return config },
  useQueryClient: () => ({ invalidateQueries: invalidate }),
}))
vi.stubGlobal('useApi', () => ({ $api: api }))
vi.stubGlobal('useAccess', () => ({ can: (capability: string) => held.has(capability) }))
const writable = Vue.ref(true)
vi.stubGlobal('computed', Vue.computed)
vi.mock('../inbox/inboxFeatures', () => ({ useInboxWritable: () => writable }))
vi.stubGlobal('toValue', Vue.toValue)

const { useInboxTicketsAccess, useConversationTickets, useCreateConversationTicket } = await import('../useInboxTickets')

beforeEach(() => {
  options.length = 0
  held.clear()
  writable.value = true
  invalidate.mockClear()
})

describe('conversation tickets access', () => {
  it('reads with both read capabilities and creates with the helpdesk write capability', () => {
    held.add('inbox.conversations.read')
    expect(useInboxTicketsAccess().read.value).toBe(false)
    held.add('helpdesk.tickets.read')
    expect(useInboxTicketsAccess().read.value).toBe(true)
    expect(useInboxTicketsAccess().create.value).toBe(false)
    held.add('helpdesk.tickets.write')
    expect(useInboxTicketsAccess().create.value).toBe(true)
  })

  it('reads but cannot create while the inbox is read-only', () => {
    for (const capability of ['inbox.conversations.read', 'helpdesk.tickets.read', 'helpdesk.tickets.write']) held.add(capability)
    writable.value = false
    expect(useInboxTicketsAccess().read.value).toBe(true)
    expect(useInboxTicketsAccess().create.value).toBe(false)
  })

  it('cannot create without the inbox read capability', () => {
    held.add('helpdesk.tickets.write')
    expect(useInboxTicketsAccess().create.value).toBe(false)
  })
})

describe('conversation tickets queries', () => {
  it('reads only when enabled and a conversation is given', () => {
    const query = useConversationTickets(3, false) as unknown as { enabled: { value: boolean } }
    expect(query.enabled.value).toBe(false)
    expect((useConversationTickets(0, true) as unknown as { enabled: { value: boolean } }).enabled.value).toBe(false)
    expect((useConversationTickets(3, true) as unknown as { enabled: { value: boolean } }).enabled.value).toBe(true)
  })

  it('raises in the conversation it was sent for', async () => {
    useCreateConversationTicket()
    await options[0]!.mutationFn({ conversationId: 3, body: { subject: 'x' } })
    expect(api).toHaveBeenCalledWith('/api/v1/inbox/conversations/3/tickets', expect.objectContaining({ method: 'POST', body: { subject: 'x' } }))
  })

  it('refreshes the list after a ticket is raised and after a refused raise', () => {
    useCreateConversationTicket()
    const variables = { conversationId: 3, body: { subject: 'x' } }
    options[0]!.onSuccess({}, variables)
    options[0]!.onError(new Error('x'), variables)
    const keys = invalidate.mock.calls.map(([filters]) => (filters as { queryKey: unknown }).queryKey)
    expect(keys).toEqual([['inbox', 'conversation-tickets', 3], ['inbox', 'conversation-tickets', 3]])
  })

  it('refreshes the conversation the ticket was raised in, never the one the card shows now', () => {
    useCreateConversationTicket()
    options[0]!.onSuccess({}, { conversationId: 3, body: { subject: 'x' } })
    const keys = invalidate.mock.calls.map(([filters]) => (filters as { queryKey: unknown }).queryKey)
    expect(keys).toEqual([['inbox', 'conversation-tickets', 3]])
  })
})
