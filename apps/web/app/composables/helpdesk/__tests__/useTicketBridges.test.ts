import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

type Options = { mutationFn: (value?: unknown) => unknown; queryFn: (context: { signal: undefined }) => unknown; onSuccess?: (result: unknown, variables: unknown) => unknown; enabled?: Vue.ComputedRef<boolean>; queryKey?: Vue.ComputedRef<unknown> }
const options: Options[] = []
const invalidate = vi.fn()
const api = vi.fn()
const granted = new Set<string>()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (config: Options) => { options.push(config); return config },
  useMutation: (config: Options) => { options.push(config); return config },
  useQueryClient: () => ({ invalidateQueries: invalidate }),
}))
vi.stubGlobal('useApi', () => ({ $api: api }))
vi.stubGlobal('useAccess', () => ({ can: (capability: string) => granted.has(capability) }))

const { ticketBridgeErrorMessage, useCreateTicketQuotation, useCreateTicketTask, useTicketDocumentAccess, useTicketDocuments, useTicketQuotationAccess, useTicketQuotations, useTicketTaskAccess, useTicketTasks } = await import('../useTicketBridges')
const page = { limit: 50, offset: 0 }

beforeEach(() => {
  options.length = 0
  granted.clear()
  invalidate.mockClear()
  api.mockReset()
})

describe('ticket bridge access', () => {
  it.each([
    ['tasks', useTicketTaskAccess, 'tasks.tasks.read', 'tasks.tasks.create'],
    ['quotations', useTicketQuotationAccess, 'sales.read', 'sales.quotations.manage'],
    ['documents', useTicketDocumentAccess, 'documents.items.read', 'documents.items.manage'],
  ] as const)('%s need the right of both applications to read and to write', (_section, useSectionAccess, read, write) => {
    granted.add('helpdesk.tickets.read').add('helpdesk.tickets.write')
    expect(useSectionAccess().read.value).toBe(false)
    expect(useSectionAccess().write.value).toBe(false)
    granted.add(read).add(write)
    expect(useSectionAccess().read.value).toBe(true)
    expect(useSectionAccess().write.value).toBe(true)
    granted.delete('helpdesk.tickets.write')
    expect(useSectionAccess().write.value).toBe(false)
    granted.delete('helpdesk.tickets.read')
    expect(useSectionAccess().read.value).toBe(false)
  })
})

describe('ticket bridge lists', () => {
  it('read only while enabled and for a real ticket', () => {
    const enabled = Vue.ref(false)
    useTicketTasks(7, enabled)
    useTicketQuotations(0, true)
    useTicketDocuments(7, true)
    expect(options.map(option => option.enabled!.value)).toEqual([false, false, true])
    enabled.value = true
    expect(options[0]!.enabled!.value).toBe(true)
  })

  it('ask the bridge routes of the ticket, each under the ticket key', async () => {
    useTicketTasks(7, true)
    useTicketQuotations(7, true)
    await options[0]!.queryFn({ signal: undefined })
    await options[1]!.queryFn({ signal: undefined })
    expect(api).toHaveBeenNthCalledWith(1, '/api/v1/helpdesk/tickets/7/tasks', expect.objectContaining({ query: page }))
    expect(api).toHaveBeenNthCalledWith(2, '/api/v1/helpdesk/tickets/7/quotations', expect.objectContaining({ query: page }))
    expect(options[0]!.queryKey!.value).toEqual(['helpdesk', 'ticket', 7, 'tasks'])
    expect(options[1]!.queryKey!.value).toEqual(['helpdesk', 'ticket', 7, 'quotations'])
  })

  it('reads the documents from the library by the ticket context', async () => {
    useTicketDocuments(7, true)
    await options[0]!.queryFn({ signal: undefined })
    expect(api).toHaveBeenCalledWith('/api/v1/documents', expect.objectContaining({ query: { context_kind: 'helpdesk.ticket', context_id: 7, ...page } }))
    expect(options[0]!.queryKey!.value).toEqual(['helpdesk', 'ticket', 7, 'documents'])
  })
})

describe('ticket bridge writes', () => {
  it('posts a follow-up task and refreshes the list of the ticket it was sent for', async () => {
    useCreateTicketTask()
    const variables = { ticketId: 7, body: { name: 'اتصال', date_deadline: '2026-12-10' } }
    await options[0]!.mutationFn(variables)
    expect(api).toHaveBeenCalledWith('/api/v1/helpdesk/tickets/7/tasks', expect.objectContaining({ method: 'POST', body: variables.body }))
    options[0]!.onSuccess!({}, variables)
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['helpdesk', 'ticket', 7, 'tasks'] })
  })

  it('posts an empty quotation for the customer of the ticket', async () => {
    useCreateTicketQuotation()
    await options[0]!.mutationFn({ ticketId: 7 })
    expect(api).toHaveBeenCalledWith('/api/v1/helpdesk/tickets/7/quotations', expect.objectContaining({ method: 'POST', body: {} }))
    options[0]!.onSuccess!({}, { ticketId: 7 })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['helpdesk', 'ticket', 7, 'quotations'] })
  })
})

describe('ticketBridgeErrorMessage', () => {
  const t = (key: string) => key
  it('names the refusal', () => {
    expect(ticketBridgeErrorMessage({ status: 403 }, t)).toBe('helpdeskLinks.errors.forbidden')
    expect(ticketBridgeErrorMessage({ status: 422, field: 'ticket_id' }, t)).toBe('helpdeskLinks.errors.closed')
    expect(ticketBridgeErrorMessage({ status: 422, field: 'customer_id' }, t)).toBe('helpdeskLinks.errors.noCustomer')
    expect(ticketBridgeErrorMessage({ status: 422, field: 'assignees' }, t)).toBe('helpdeskLinks.errors.assignees')
    expect(ticketBridgeErrorMessage({ status: 404 }, t)).toBe('helpdeskLinks.errors.missing')
    expect(ticketBridgeErrorMessage(new Error('x'), t)).toBe('errors.generic')
  })
})
