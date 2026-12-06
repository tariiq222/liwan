import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = (name: string) => resolve(import.meta.dirname, `../${name}.vue`)
const link = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('a', { href: typeof attrs.to === 'string' ? attrs.to : JSON.stringify(attrs.to) }, slots.default?.()) })
const badge = Vue.defineComponent({ inheritAttrs: false, props: ['label'], setup: props => () => Vue.h('span', { 'data-badge': props.label }) })
const section = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [slots.actions?.(), slots.default?.()]) })
const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', { 'data-testid': attrs['data-testid'], 'data-to': attrs.to ? JSON.stringify(attrs.to) : undefined, disabled: attrs.disabled || undefined }, String(attrs.label)) })
const state = Vue.defineComponent({ props: ['empty', 'emptyText'], setup: (props, { slots }) => () => props.empty ? Vue.h('p', { 'data-empty': '' }, props.emptyText) : Vue.h('div', slots.default?.()) })
const form = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('form', { 'data-testid': attrs['data-testid'] }) })
const calendarDate = { formatCalendarDate: (value: string) => value.slice(0, 10) }
const stubs = { NuxtLink: link, SharedStatusBadge: badge, SharedRecordSection: section, UButton: button, SharedPageState: state, UForm: form }

interface Setup { read?: boolean; write?: boolean; items?: unknown[]; total?: number; error?: unknown; open?: boolean }
function render(name: string, props: Record<string, unknown>, { read = true, write = true, items = [], total = items.length, error = null, open = false }: Setup = {}) {
  const query = { data: Vue.ref({ items, total }), error: Vue.ref(error), isPending: Vue.ref(false), isFetching: Vue.ref(false), refetch: vi.fn() }
  const mutation = { mutateAsync: vi.fn(), isPending: Vue.ref(false) }
  const access = () => ({ read: Vue.ref(read), write: Vue.ref(write) })
  let refs = 0
  const ref = ((value: unknown) => Vue.ref(refs++ === 0 && open ? true : value)) as typeof Vue.ref
  const globals = { useToast: () => ({ add: vi.fn() }), useRoute: () => ({ path: '/helpdesk/4', fullPath: '/helpdesk/4?returnTo=%2Fhelpdesk%3Fstate%3Dclosed' }), navigateTo: vi.fn(), ref }
  // The tasks card is the layer's follow-up tasks card, compiled for real: its first `ref` is the `adding` flag.
  const followUpTasks = loadShared('FollowUpTasks', { globals: { ref }, modules: { '../../../composables/calendarDate': calendarDate } })
  return renderShared(file(name), props, {}, {
    globals: name === 'HelpdeskTicketTasks' ? { ...globals, ref: Vue.ref } : globals,
    modules: {
      '@/composables/helpdesk/useTicketBridges': {
        TICKET_DOCUMENT_CONTEXT: 'helpdesk.ticket',
        ticketBridgeErrorMessage: () => '',
        useTicketTaskAccess: access, useTicketQuotationAccess: access, useTicketDocumentAccess: access,
        useTicketTasks: () => query, useTicketQuotations: () => query, useTicketDocuments: () => query,
        useCreateTicketTask: () => mutation, useCreateTicketQuotation: () => mutation,
      },
      '@/utils/formatCurrency': { formatCurrency: (amount: number, currency: string) => `${amount} ${currency}` },
      '@liwan/ui/app/utils/safeReturnTo': { returnToQuery: (fullPath: string) => ({ returnTo: fullPath }) },
      '@liwan/ui/app/utils/formatDate': { formatDate: (value: string) => value.slice(0, 10) },
      '@liwan/ui/app/utils/followUpTask': { FOLLOW_UP_TASK_ADDED: 'followUpTasks.added' },
    },
    stubs: { ...stubs, SharedFollowUpTasks: followUpTasks },
  })
}

const task = { id: 3, name: 'اتصال بالعميل', state: 'open', priority: 'high', date_deadline: '2026-12-10T00:00:00Z', assignees: [{ id: 2, name: 'سارة' }], source: 'personal', project: null, href: '/my-tasks/3' }
const quotation = { id: 8, name: 'S00008', state: 'draft', amount_total: 1150, currency: 'SAR' }
const document = { id: 5, name: 'عقد الصيانة', file_count: 2, write_date: '2026-12-01T08:00:00Z' }

describe('HelpdeskTicketTasks', () => {
  it('lists the tasks with state, priority and assignees, linking to the task page, and offers the add action', async () => {
    const html = await render('HelpdeskTicketTasks', { ticketId: 4, closed: false }, { items: [task] })
    expect(html).toContain('href="/my-tasks/3"')
    expect(html).toContain('اتصال بالعميل')
    expect(html).toContain('data-badge="followUpTasks.state.open"')
    expect(html).toContain('followUpTasks.priority.high')
    expect(html).toContain('سارة')
    expect(html).toContain('data-testid="helpdesk-task-add"')
    expect(html).not.toContain('helpdesk-task-form')
  })

  it('opens the form in place of the add action', async () => {
    const html = await render('HelpdeskTicketTasks', { ticketId: 4, closed: false }, { open: true })
    expect(html).toContain('data-testid="helpdesk-task-form"')
    expect(html).not.toContain('helpdesk-task-add')
  })

  it('offers no add action on a closed ticket or to a reader, and says when the list is cut', async () => {
    expect(await render('HelpdeskTicketTasks', { ticketId: 4, closed: true }, { items: [task] })).not.toContain('helpdesk-task-add')
    const html = await render('HelpdeskTicketTasks', { ticketId: 4, closed: false }, { write: false, items: [task], total: 60 })
    expect(html).not.toContain('helpdesk-task-add')
    expect(html).toContain('followUpTasks.count')
  })

  it('shows the empty text, and nothing without both read rights or after a refusal', async () => {
    expect(await render('HelpdeskTicketTasks', { ticketId: 4, closed: false })).toContain('helpdeskLinks.tasks.empty')
    expect(await render('HelpdeskTicketTasks', { ticketId: 4, closed: false }, { read: false })).not.toContain('helpdesk-tasks')
    expect(await render('HelpdeskTicketTasks', { ticketId: 4, closed: false }, { error: { status: 403 } })).not.toContain('helpdesk-tasks')
  })
})

describe('HelpdeskTicketQuotations', () => {
  const props = { ticketId: 4, closed: false, hasCustomer: true }

  it('lists the quotations with state and total, linking to Sales with the way back, and offers a new one', async () => {
    const html = await render('HelpdeskTicketQuotations', props, { items: [quotation] })
    expect(html).toContain('S00008')
    expect(html).toContain('/sales/8')
    expect(html).toContain('/helpdesk/4')
    expect(html).toContain('data-badge="helpdeskLinks.quotations.state.draft"')
    expect(html).toContain('1150 SAR')
    expect(html).toContain('data-testid="helpdesk-quotation-add"')
    expect(html).not.toContain('helpdesk-quotations-blocked')
  })

  it.each([
    ['closed', { ...props, closed: true }],
    ['noCustomer', { ...props, hasCustomer: false }],
  ])('explains a %s ticket instead of offering a quotation', async (reason, blocked) => {
    const html = await render('HelpdeskTicketQuotations', blocked)
    expect(html).toContain(`helpdeskLinks.quotations.blocked.${reason}`)
    expect(html).not.toContain('helpdesk-quotation-add')
  })

  it('gives a reader the list alone, and nothing without both read rights or after a refusal', async () => {
    const html = await render('HelpdeskTicketQuotations', { ...props, closed: true }, { write: false, items: [quotation] })
    expect(html).toContain('S00008')
    expect(html).not.toContain('<button')
    expect(html).not.toContain('helpdesk-quotations-blocked')
    expect(await render('HelpdeskTicketQuotations', props, { read: false })).not.toContain('helpdesk-quotations')
    expect(await render('HelpdeskTicketQuotations', props, { error: { status: 403 } })).not.toContain('helpdesk-quotations')
  })
})

describe('HelpdeskTicketDocuments', () => {
  it('lists the documents linking to the library and opens the create page on this ticket', async () => {
    const html = await render('HelpdeskTicketDocuments', { ticketId: 4 }, { items: [document] })
    expect(html).toContain('/documents/5')
    // The ticket travels with its own way back, so the filtered queue survives the trip through the library.
    expect(html.match(/&quot;returnTo&quot;:&quot;\/helpdesk\/4\?returnTo=%2Fhelpdesk%3Fstate%3Dclosed&quot;/g)).toHaveLength(2)
    expect(html).toContain('عقد الصيانة')
    expect(html).toContain('helpdeskLinks.documents.files')
    expect(html).toContain('/documents/new')
    expect(html).toContain('helpdesk.ticket')
    expect(html).toContain('&quot;context_id&quot;:&quot;4&quot;')
  })

  it('gives a reader the list alone, and nothing without both read rights or after a refusal', async () => {
    const html = await render('HelpdeskTicketDocuments', { ticketId: 4 }, { write: false })
    expect(html).toContain('helpdeskLinks.documents.empty')
    expect(html).not.toContain('helpdesk-document-add')
    expect(await render('HelpdeskTicketDocuments', { ticketId: 4 }, { read: false })).not.toContain('helpdesk-documents')
    expect(await render('HelpdeskTicketDocuments', { ticketId: 4 }, { error: { status: 403 } })).not.toContain('helpdesk-documents')
  })
})
