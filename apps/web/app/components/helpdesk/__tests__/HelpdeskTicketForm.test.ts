import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
const empty = Vue.defineComponent({ setup: () => () => null })
const select = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('select', { 'data-testid': attrs['data-testid'], disabled: attrs.disabled || undefined }) })
const referenceTicket = vi.fn()
function render(editing: boolean, assign: boolean) {
  const mutation = { mutateAsync: vi.fn(), isPending: Vue.ref(false) }
  return renderShared(resolve(import.meta.dirname, '../HelpdeskTicketForm.vue'), {
    backTo: '/helpdesk', ticket: editing ? { id: 4, subject: 'Printer', description: '<p>Broken</p>', priority: 'medium', team: { id: 1, name: 'Support' } } : undefined,
  }, {}, {
    hydrated: true,
    globals: { useAccess: () => ({ can: (key: string) => key !== 'helpdesk.tickets.assign' || assign }), useRouter: () => ({ replace: vi.fn() }) },
    modules: {
      '@liwan/ui/app/utils/formErrors': { focusFormField: vi.fn() },
      '@/utils/meetingMinutesForm': { plainTextFromHtml: () => 'Broken' },
      '@/composables/helpdesk/helpdeskKeys': { initialTicketTeam: () => 1 },
      '@/composables/helpdesk/useHelpdesk': {
        useHelpdeskReference: (ticketId?: Vue.MaybeRefOrGetter<number | null>) => {
          referenceTicket(Vue.toValue(ticketId))
          return { data: Vue.ref({ teams: [{ id: 1, name: 'Support' }], categories: [], types: [], channels: [] }), isLoading: Vue.ref(false), error: Vue.ref(null) }
        },
        useCreateHelpdeskTicket: () => mutation, useUpdateHelpdeskTicket: () => mutation,
      },
    },
    stubs: { SharedUnsavedChanges: empty, SharedErrorSummary: empty, SharedFormSection: section, SharedFormField: section, SharedFormActions: section, SharedCustomerPicker: empty, UInput: empty, UTextarea: empty, USelect: select },
  })
}

describe('helpdesk team assignment', () => {
  it('disables team reassignment on edit without the assign capability', async () => {
    expect(await render(true, false)).toContain('data-testid="helpdesk-team-select" disabled')
    expect(await render(true, true)).not.toContain('data-testid="helpdesk-team-select" disabled')
    expect(await render(false, false)).not.toContain('data-testid="helpdesk-team-select" disabled')
  })
})

describe('helpdesk form reference lists', () => {
  it('asks for the lists of the edited ticket, and for the working company\'s on create', async () => {
    await render(true, true)
    expect(referenceTicket).toHaveBeenLastCalledWith(4)
    await render(false, true)
    expect(referenceTicket).toHaveBeenLastCalledWith(null)
  })
})
