import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { mountScript } from './scriptHarness'

const filename = resolve(import.meta.dirname, '../InboxOpportunityHeaderAction.vue')
const fileUrl = new URL('../InboxOpportunityHeaderAction.vue', import.meta.url)

const tooltip = Vue.defineComponent({ inheritAttrs: false, props: ['text'], setup: (props, { slots }) => () => Vue.h('span', { 'data-tooltip': props.text }, slots.default?.()) })
const dropdown = Vue.defineComponent({ inheritAttrs: false, props: ['items'], setup: (props, { slots }) => () => Vue.h('div', { 'data-menu-count': (props.items as unknown[][])?.[0]?.length ?? 0 }, slots.default?.()) })
const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h(attrs.to ? 'a' : 'button', { 'data-testid': attrs['data-testid'], href: attrs.to, 'aria-label': attrs['aria-label'], disabled: attrs.disabled || undefined }) })

interface Setup { read?: boolean; write?: boolean; create?: boolean; data: unknown; error?: unknown }
function render({ read = true, write = true, create = true, data, error = null }: Setup, props: Record<string, unknown> = {}) {
  const query = { data: Vue.ref(data), error: Vue.ref(error), isSuccess: Vue.ref(!error) }
  const mutation = { mutateAsync: vi.fn(), isPending: Vue.ref(false) }
  return renderShared(filename, { conversationId: 3, contactPhone: '+966500000001', canReply: true, infoTo: '/inbox/3/info', ...props }, {}, {
    hydrated: true,
    messages: { 'inbox.opportunity.open': 'فتح الفرصة', 'inbox.opportunity.title': 'الفرصة', 'inbox.opportunity.create': 'إنشاء فرصة', 'inbox.opportunity.link': 'ربط فرصة' },
    globals: { useToast: () => ({ add: vi.fn() }), useRouter: () => ({ push: vi.fn() }) },
    modules: {
      '@/composables/inbox/inboxOpportunityErrors': { inboxOpportunityErrorMessage: () => 'ERR' },
      '@/composables/useInboxOpportunity': {
        useInboxOpportunityAccess: () => ({ read: Vue.ref(read), write: Vue.ref(write), create: Vue.ref(create), createManualOnly: Vue.ref(!create), createPending: Vue.ref(false) }),
        useConversationOpportunity: () => query,
        useCreateConversationOpportunity: () => mutation,
      },
    },
    stubs: { UTooltip: tooltip, UDropdownMenu: dropdown, UButton: button },
  })
}

function mountLogic({ read = true, write = true, create = true, data = { opportunity: null, hidden: false }, error = null, mutateAsync = vi.fn(async () => ({})) }: Partial<Setup> & { mutateAsync?: ReturnType<typeof vi.fn> } = {}, props: Record<string, unknown> = {}) {
  const toast = vi.fn()
  const push = vi.fn()
  const { state } = mountScript(fileUrl, {
    useToast: () => ({ add: toast }),
    useRouter: () => ({ push }),
    inboxOpportunityErrorMessage: () => 'ERR',
    useInboxOpportunityAccess: () => ({ read: Vue.ref(read), write: Vue.ref(write), create: Vue.ref(create), createManualOnly: Vue.ref(!create), createPending: Vue.ref(false) }),
    useConversationOpportunity: () => ({ data: Vue.ref(data), error: Vue.ref(error), isSuccess: Vue.ref(!error) }),
    useCreateConversationOpportunity: () => ({ mutateAsync, isPending: Vue.ref(false) }),
  }, { conversationId: 3, contactPhone: '+966500000001', canReply: true, infoTo: '/inbox/3/info', ...props })
  return { state, toast, push, mutateAsync }
}

const none = { opportunity: null, hidden: false }
const linked = { id: 9, contact_name: 'منى العتيبي', stage: { id: 1, name: 'جديد' }, status: 'pending', active: true }

describe('InboxOpportunityHeaderAction', () => {
  it('renders a direct soft primary link button when an opportunity is linked', async () => {
    const html = await render({ data: { opportunity: linked, hidden: false } })
    expect(html).toContain('data-tooltip="فتح الفرصة · منى العتيبي"')
    expect(html).toMatch(/<a data-testid="inbox-header-opportunity-open" href="\/crm\/opportunities\/9"/)
    expect(html).not.toContain('inbox-header-opportunity-menu')
  })

  it('offers create and link actions in the dropdown menu when no opportunity is linked', async () => {
    const html = await render({ data: none })
    expect(html).toContain('data-testid="inbox-header-opportunity-menu"')
    expect(html).toContain('data-menu-count="2"')
    expect(html).not.toContain('inbox-header-opportunity-open')

    const { state } = mountLogic()
    const [items] = state.menuItems as Array<Array<{ label: string; disabled?: boolean; to?: string }>>
    expect(items).toHaveLength(2)
    expect(items![0]).toMatchObject({ label: 'inbox.opportunity.create', disabled: false })
    expect(items![1]).toMatchObject({ label: 'inbox.opportunity.link', to: '/inbox/3/info' })
  })

  it('omits create without a contact phone and disables create when CRM creation is disallowed', () => {
    const noPhone = mountLogic({}, { contactPhone: null })
    const [noPhoneItems] = noPhone.state.menuItems as Array<Array<{ label: string }>>
    expect(noPhoneItems!.map(item => item.label)).toEqual(['inbox.opportunity.link'])

    const manualOnly = mountLogic({ create: false })
    const [manualItems] = manualOnly.state.menuItems as Array<Array<{ label: string; disabled?: boolean }>>
    expect(manualItems![0]).toMatchObject({ label: 'inbox.opportunity.create', disabled: true })
  })

  it('hides when read is denied, refused, hidden, or when no opportunity and no write/create action exist', async () => {
    expect(await render({ read: false, data: none })).not.toContain('inbox-header-opportunity')
    expect(await render({ data: undefined, error: { status: 403 } })).not.toContain('inbox-header-opportunity')
    expect(await render({ data: { opportunity: null, hidden: true } })).not.toContain('inbox-header-opportunity')
    expect(await render({ data: none, write: false, create: false })).not.toContain('inbox-header-opportunity')
    expect(await render({ data: none }, { canReply: false })).not.toContain('inbox-header-opportunity')
  })

  it('creates an opportunity from the contact, toasts on success, and opens the info panel on duplicate_phone', async () => {
    const ok = mountLogic()
    await ok.state.createFromContact()
    expect(ok.mutateAsync).toHaveBeenCalledWith(3)
    expect(ok.toast).toHaveBeenCalledWith({ title: 'inbox.opportunity.created', color: 'success' })
    expect(ok.push).not.toHaveBeenCalled()

    const dup = mountLogic({ mutateAsync: vi.fn(async () => { throw { details: { reason: 'duplicate_phone' } } }) })
    await dup.state.createFromContact()
    expect(dup.toast).toHaveBeenCalledWith({ title: 'ERR', color: 'error' })
    expect(dup.push).toHaveBeenCalledWith('/inbox/3/info')
  })
})
