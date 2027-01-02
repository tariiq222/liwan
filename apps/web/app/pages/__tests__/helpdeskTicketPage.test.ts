import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

// The ticket page as the customer's supervisor and as vendor support: support assigns a ticket to the customer's people
// and is never offered to take it.
const SUPPORT_ID = 7
const empty = Vue.defineComponent({ setup: () => () => null })
const page = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('main', [slots.actions?.(), slots.aside?.(), slots.default?.()]) })
const section = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
const picker = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }) })
const rowActions = Vue.defineComponent({ props: ['actions'], setup: props => () => Vue.h('ul', props.actions.map((action: { label: string }) => Vue.h('li', action.label))) })

const ticket = {
  id: 4, number: 'HT00004', subject: 'الطابعة معطلة', description: '', priority: '1', assignee: null, team: null, category: null, type: null, channel: null,
  requester: { name: 'منى', kind: 'user' }, request_type: null, stage: { id: 1, name: 'جديد', closed: false }, sla: { state: 'none', deadline: null },
  first_response: { at: null, due: null }, created_at: '2026-12-01T08:00:00Z', closed_at: null, portal_link: null, related: [], attachments: [],
}

function render(mayDecide: boolean, { requesterId = SUPPORT_ID, grants, writable = true, demo = false }: { requesterId?: number; grants?: string[]; writable?: boolean; demo?: boolean } = {}) {
  const component = (name: string) => [`@/components/helpdesk/${name}.vue`, { __esModule: true, default: empty }]
  return renderShared(resolve(import.meta.dirname, '../helpdesk/[id].vue'), {}, {}, {
    globals: {
      useRoute: () => ({ path: '/helpdesk/4', params: { id: '4' }, query: {}, hash: '' }),
      useAccess: () => ({ can: (key: string) => !grants || grants.includes(key), mayDecide: Vue.ref(mayDecide) }),
      useMe: () => ({ me: Vue.ref({ id: SUPPORT_ID, platform: { is_demo: demo } }) }),
      useRecordListPaths: () => Vue.ref([]),
    },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate: (value: string) => value, formatDateTime: (value: string) => value },
      '@liwan/ui/app/utils/statusTone': { STATUS_COLOR: {} },
      '@/composables/helpdesk/useHelpdesk': {
        useHelpdeskAction: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
        useHelpdeskReference: () => ({ data: Vue.ref({ stages: [] }) }),
        useHelpdeskTicket: () => ({ data: Vue.ref({ ...ticket, requester: { kind: 'employee', id: requesterId, name: 'منى' } }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: vi.fn() }),
      },
      '@/composables/helpdesk/helpdeskKeys': { HELPDESK_LIST_PATH: '/helpdesk' },
      '@/components/helpdesk/helpdeskStatus': { HELPDESK_PRIORITY_TONE: {}, HELPDESK_SLA_TONE: {} },
      '@/modules/registry': { hasFeature: () => writable },
      '@/composables/useApi': { ApiError: class extends Error {} },
      '@/utils/recordListOrigin': { owningListBack: () => '/helpdesk', recordChildTo: (to: string) => to },
      '@/utils/routePath': { normalizedPath: (path: string) => path },
      ...Object.fromEntries(['HelpdeskMergeSection', 'HelpdeskOpportunityCard', 'HelpdeskTicketDocuments', 'HelpdeskTicketQuotations', 'HelpdeskTicketTasks'].map(component)),
      '@/components/helpdesk/HelpdeskThread.vue': { __esModule: true, default: Vue.defineComponent({ props: ['canRequest', 'canUpload', 'attachmentsReadonly'], setup: props => () => Vue.h('div', { 'data-can-request': props.canRequest, 'data-can-upload': props.canUpload, 'data-attachments-readonly': props.attachmentsReadonly }) }) },
    },
    stubs: {
      SharedRecordPage: page, SharedPropertiesPanel: empty, SharedRecordSection: section, SharedPersonPicker: picker, SharedRowActions: rowActions,
      SharedPropertyRow: empty, SharedRichText: empty, SharedInlineConfirm: empty, UInput: empty, USelect: empty, NuxtPage: empty,
    },
  })
}

describe('the helpdesk ticket page', () => {
  it('supplies demo attachment policy from its existing identity while keeping ordinary ticket permissions', async () => {
    const demo = await render(true, { demo: true, grants: ['helpdesk.tickets.write', 'helpdesk.requests.read', 'helpdesk.requests.create'] })
    expect(demo).toContain('data-attachments-readonly="true"')
    expect(demo).toContain('data-can-request="true"')
    expect(await render(true, { demo: false })).toContain('data-attachments-readonly="false"')
  })

  it('offers requester replies only on their own ticket and uploads only with create permission', async () => {
    const reader = ['helpdesk.requests.read']
    expect(await render(true, { grants: reader })).toContain('data-can-request="true"')
    expect(await render(true, { grants: reader })).toContain('data-can-upload="false"')
    expect(await render(true, { grants: reader, requesterId: 99 })).toContain('data-can-request="false"')
    expect(await render(true, { grants: [...reader, 'helpdesk.requests.create'] })).toContain('data-can-upload="true"')
    expect(await render(true, { grants: reader, writable: false })).toContain('data-can-request="false"')
  })

  it('offers the customer to take a ticket and to assign it', async () => {
    const html = await render(true)
    expect(html).toContain('helpdesk.record.take')
    expect(html).toContain('data-testid="helpdesk-assignee-picker"')
  })

  it('offers vendor support to assign the ticket and never to take it', async () => {
    const html = await render(false)
    expect(html).not.toContain('helpdesk.record.take')
    expect(html).toContain('data-testid="helpdesk-assignee-picker"')
  })
})
