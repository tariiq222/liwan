import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  DocumentListSchema,
  MyTaskListPageSchema,
  PersonalTaskSchema,
  SalesOrderSchema,
  TicketQuotationListSchema,
  type FollowUpTaskCreate,
} from '@liwan/contracts'
import { helpdeskKeys } from './helpdeskKeys'

// The follow-up tasks, the quotations and the documents of one ticket, served by the desk's bridges to those
// applications. A section is shown and written only while the user holds both applications' capabilities, since its
// rows link into the other application. The server asks for the same pairs, except that it lists a ticket's quotations
// to either reader (`match='any'`) and reads documents by the library's own right; a refusal (403) hides the section.

/** Rows per section; the bridges page the same way as the applications' own lists. */
export const TICKET_BRIDGE_LIMIT = 50
/** The document library's context kind of a ticket (odoo-addons/liwan_helpdesk_documents). */
export const TICKET_DOCUMENT_CONTEXT = 'helpdesk.ticket'

const sectionKey = (ticketId: number, section: 'tasks' | 'quotations' | 'documents') => [...helpdeskKeys.detail(ticketId), section] as const
const sectionUrl = (ticketId: number, section: 'tasks' | 'quotations') => `/api/v1/helpdesk/tickets/${ticketId}/${section}`
const page = { limit: TICKET_BRIDGE_LIMIT, offset: 0 }

type Translate = (key: string) => string
interface Refusal { status?: number; field?: string }

export function useTicketTaskAccess() {
  const { can } = useAccess()
  return {
    read: computed(() => can('helpdesk.tickets.read') && can('tasks.tasks.read')),
    write: computed(() => can('helpdesk.tickets.write') && can('tasks.tasks.create')),
  }
}

export function useTicketQuotationAccess() {
  const { can } = useAccess()
  return {
    read: computed(() => can('helpdesk.tickets.read') && can('sales.read')),
    write: computed(() => can('helpdesk.tickets.write') && can('sales.quotations.manage')),
  }
}

export function useTicketDocumentAccess() {
  const { can } = useAccess()
  return {
    read: computed(() => can('helpdesk.tickets.read') && can('documents.items.read')),
    write: computed(() => can('helpdesk.tickets.write') && can('documents.items.manage')),
  }
}

export function useTicketTasks(ticketId: MaybeRefOrGetter<number>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => sectionKey(toValue(ticketId), 'tasks')),
    enabled: computed(() => toValue(ticketId) > 0 && toValue(enabled)),
    retry: false,
    queryFn: ({ signal }) => $api(sectionUrl(toValue(ticketId), 'tasks'), { query: page, signal, schema: MyTaskListPageSchema }),
  })
}

/** The ticket travels with the call so a card reused for another ticket never refreshes the wrong list. */
export function useCreateTicketTask() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ ticketId, body }: { ticketId: number; body: FollowUpTaskCreate }) => $api(sectionUrl(ticketId, 'tasks'), { method: 'POST', body, schema: PersonalTaskSchema }),
    onSuccess: (_task, { ticketId }) => qc.invalidateQueries({ queryKey: sectionKey(ticketId, 'tasks') }),
  })
}

// Rows the caller cannot read in Sales are neither listed nor counted. A new quotation takes the ticket's customer and
// starts with no line; the card then opens it in Sales to fill in.
export function useTicketQuotations(ticketId: MaybeRefOrGetter<number>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => sectionKey(toValue(ticketId), 'quotations')),
    enabled: computed(() => toValue(ticketId) > 0 && toValue(enabled)),
    retry: false,
    queryFn: ({ signal }) => $api(sectionUrl(toValue(ticketId), 'quotations'), { query: page, signal, schema: TicketQuotationListSchema }),
  })
}

export function useCreateTicketQuotation() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ ticketId }: { ticketId: number }) => $api(sectionUrl(ticketId, 'quotations'), { method: 'POST', body: {}, schema: SalesOrderSchema }),
    onSuccess: (_order, { ticketId }) => qc.invalidateQueries({ queryKey: sectionKey(ticketId, 'quotations') }),
  })
}

/** The documents filed against the ticket: the library's own list, filtered by the ticket context. The bridge adds no route. */
export function useTicketDocuments(ticketId: MaybeRefOrGetter<number>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => sectionKey(toValue(ticketId), 'documents')),
    enabled: computed(() => toValue(ticketId) > 0 && toValue(enabled)),
    retry: false,
    queryFn: ({ signal }) => $api('/api/v1/documents', { query: { context_kind: TICKET_DOCUMENT_CONTEXT, context_id: toValue(ticketId), ...page }, signal, schema: DocumentListSchema }),
  })
}

/** What a refused task or quotation says: 403 lacks a right, 422 on `ticket_id` is a closed ticket, on `customer_id` a ticket with no customer and on `assignees` someone who takes no task, 404 a ticket the user cannot see. */
export function ticketBridgeErrorMessage(error: unknown, t: Translate): string {
  const failure = (error ?? {}) as Refusal
  if (failure.status === 403) return t('helpdeskLinks.errors.forbidden')
  if (failure.status === 422 && failure.field === 'ticket_id') return t('helpdeskLinks.errors.closed')
  if (failure.status === 422 && failure.field === 'customer_id') return t('helpdeskLinks.errors.noCustomer')
  if (failure.status === 422 && failure.field === 'assignees') return t('helpdeskLinks.errors.assignees')
  if (failure.status === 404) return t('helpdeskLinks.errors.missing')
  return t('errors.generic')
}
