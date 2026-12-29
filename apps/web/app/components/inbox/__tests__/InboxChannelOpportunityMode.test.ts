import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { InboxChannelPatchSchema } from '@liwan/contracts'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import * as connections from '../../../composables/inbox/inboxChannelConnection'
import { channelKindLabelKey } from '../../../composables/inbox/inboxChannelKind'
import { CHANNEL_STATE_TONE } from '../../../composables/inbox/inboxPresentation'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const filename = resolve(import.meta.dirname, '../InboxChannelOpportunityMode.vue')
const section = Vue.defineComponent({ inheritAttrs: false, props: ['title', 'description'], setup: (props, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [Vue.h('h2', props.title), Vue.h('p', props.description), slots.default?.()]) })
const radios = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'items', 'legend', 'disabled'],
  setup: props => () => Vue.h('fieldset', { 'data-testid': 'group', 'data-value': props.modelValue, 'data-disabled': String(!!props.disabled) }, [
    Vue.h('legend', props.legend),
    ...props.items.map((item: { value: string; label: string; description: string }) => Vue.h('label', { 'data-option': item.value }, `${item.label}|${item.description}`)),
  ]),
})

const messages = {
  'inbox.opportunity.mode.title': 'إنشاء الفرصة من المحادثة الجديدة',
  'inbox.opportunity.mode.hint': 'تلميح',
  'inbox.opportunity.mode.label': 'الوضع',
  'inbox.opportunity.mode.manual': 'يدويًا',
  'inbox.opportunity.mode.manualHint': 'وصف اليدوي',
  'inbox.opportunity.mode.auto_first_message': 'تلقائيًا',
  'inbox.opportunity.mode.autoHint': 'وصف التلقائي',
}

function render({ available = true, mode = 'manual' as string | null, pending = false } = {}) {
  const mutate = vi.fn()
  const html = renderShared(filename, { channelId: 4 }, {}, {
    hydrated: true,
    messages,
    globals: { useToast: () => ({ add: vi.fn() }) },
    modules: {
      '@/composables/useInboxChannelOpportunityMode': {
        useChannelOpportunityModeAccess: () => Vue.ref(available),
        useChannelOpportunityMode: () => ({
          data: Vue.ref(mode ? { channel_id: 4, opportunity_mode: mode } : undefined), error: Vue.ref(null), isPending: Vue.ref(pending), refetch: vi.fn(),
        }),
        usePatchChannelOpportunityMode: () => ({ mutate, isPending: Vue.ref(false) }),
      },
    },
    stubs: { SharedRecordSection: section, URadioGroup: radios },
  })
  return html.then(text => ({ text, mutate }))
}

describe('InboxChannelOpportunityMode', () => {
  it('shows both modes with their descriptions and the stored one selected', async () => {
    const { text } = await render({ mode: 'auto_first_message' })
    expect(text).toContain('إنشاء الفرصة من المحادثة الجديدة')
    expect(text).toContain('data-value="auto_first_message"')
    expect(text).toContain('يدويًا|وصف اليدوي')
    expect(text).toContain('تلقائيًا|وصف التلقائي')
  })

  it('is hidden when CRM is off or the user lacks a capability', async () => {
    expect((await render({ available: false })).text).not.toContain('inbox-channel-opportunity-mode')
  })

  it('waits for the stored value before offering a choice', async () => {
    const { text } = await render({ mode: null, pending: true })
    expect(text).not.toContain('data-testid="group"')
  })
})

function renderChannelPage(provider: 'meta' | 'tiktok' | 'twilio', metaState?: 'connected' | 'error', manage = true, view = manage, { locked = false, department = null as { id: number; name: string } | null, lastError = null as string | null } = {}) {
  const kind = provider === 'tiktok' ? 'tiktok' : 'whatsapp'
  const mutation = () => ({ mutate: vi.fn(), isPending: Vue.ref(false) })
  const query = () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })
  const empty = Vue.defineComponent({ render: () => null })
  const marker = (id: string) => Vue.defineComponent({ render: () => Vue.h('div', { 'data-testid': id }) })
  const recordPage = Vue.defineComponent({
    setup: (_, { slots }) => () => Vue.h('main', [slots.actions?.(), slots.default?.()]),
  })
  return renderShared(resolve(import.meta.dirname, '../../../pages/settings/apps/inbox/channels/[id]/index.vue'), {}, {}, {
    globals: {
      useRoute: () => ({ params: { id: '4' } }),
      useToast: () => ({ add: vi.fn() }),
      useAccess: () => ({
        can: (capability: string) => capability !== 'inbox.channels.manage' || manage,
        canView: (capability: string) => capability !== 'inbox.channels.manage' || view,
      }),
    },
    modules: {
      '@liwan/contracts': { InboxChannelPatchSchema },
      '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(locked), reason: Vue.ref(locked ? 'locked-reason' : undefined) }) },
      '@liwan/ui/app/utils/pageHeaderTag': { statusTag },
      '@/components/inbox/InboxChannelFailedDeliveries.vue': empty,
      '@/components/inbox/InboxTwilioWebhook.vue': empty,
      '@/components/inbox/InboxMetaLinkFields.vue': empty,
      '@/components/inbox/InboxChannelTabs.vue': empty,
      '@/composables/inbox/inboxProviderError': { useInboxProviderError: () => ({ providerText: (value: string) => `Meta: ${value}` }) },
      '@/composables/inbox/useInboxCatalog': { useInboxCatalogEnabled: () => Vue.ref(true) },
      '@/composables/inbox/inboxFeatures': { useInboxFlowsEnabled: () => Vue.ref(true), useInboxWhatsAppEnabled: () => Vue.ref(true), useInboxTeamWritable: () => Vue.ref(true), useInboxTeamEnabled: () => Vue.ref(true), useInboxChannelKindWritable: () => Vue.ref(true) },
      '@/composables/inbox/inboxChannelKind': { channelKindLabelKey },
      '@/composables/inbox/inboxPresentation': { CHANNEL_STATE_TONE },
      '@/composables/inbox/inboxChannelConnection': connections,
      '@/composables/inbox/inboxTikTok': { inboxTikTokErrorKey: vi.fn() },
      '@/composables/inbox/inboxTikTokShortcuts': { SHORTCUT_AUDIT_TONE: {} },
      '@/composables/inbox/useInboxSettings': {
        useInboxChannel: () => ({
          ...query(), isPending: Vue.ref(false), data: Vue.ref({
            id: 4, name: 'Support', kind, state: 'connected', department, last_error: lastError, connection: { id: 2, provider, state: 'connected' },
            meta_connection: metaState ? { id: 3, provider: 'meta', state: metaState } : null,
          }),
        }),
        useInboxChannelAccounts: query, useInboxDepartments: query,
        usePatchInboxChannel: mutation, useTestInboxChannel: mutation,
        useSyncInboxTemplates: mutation, useDeleteInboxChannel: mutation,
      },
    },
    stubs: {
      SharedRecordPage: recordPage, SharedRecordSection: section, SharedUnsavedChanges: empty,
      UAlert: Vue.defineComponent({ props: ['description'], setup: props => () => Vue.h('p', { 'data-testid': 'channel-error' }, props.description) }),
      UFormField: Vue.defineComponent({ props: ['description'], setup: (props, { slots }) => () => Vue.h('div', [props.description, slots.default?.()]) }),
      UInput: empty, USelect: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('select', { 'data-testid': attrs['data-testid'], disabled: attrs.disabled }) }),
      InboxChannelOpportunityMode: marker('inbox-channel-opportunity-mode'),
      InboxChannelCommerceSection: marker('inbox-channel-commerce'),
    },
  })
}

describe('the channel page', () => {
  it.each(['twilio', 'tiktok', 'meta'] as const)('attributes channel errors to %s', async (provider) => {
    const message = 'Unable to configure the incoming webhook.'
    const html = await renderChannelPage(provider, undefined, true, true, { lastError: message })
    expect(html).toContain(provider === 'meta' ? `Meta: ${message}` : message)
    if (provider !== 'meta') expect(html).not.toContain(`Meta: ${message}`)
  })

  it.each([
    { provider: 'meta', metaState: undefined, whatsapp: true, advanced: true },
    { provider: 'tiktok', metaState: undefined, whatsapp: false, advanced: false },
    { provider: 'twilio', metaState: undefined, whatsapp: true, advanced: false },
    { provider: 'twilio', metaState: 'connected', whatsapp: true, advanced: true },
    { provider: 'twilio', metaState: 'error', whatsapp: true, advanced: false },
  ] as const)('offers the supported actions for $provider (linked Meta state $metaState)', async ({ provider, metaState, whatsapp, advanced }) => {
    const html = await renderChannelPage(provider, metaState)
    expect(html).toContain('data-testid="inbox-channel-test"')
    expect(html).toContain('data-testid="inbox-channel-opportunity-mode"')
    for (const action of ['templates', 'automation', 'sync']) {
      expect(html.includes(`data-testid="inbox-channel-${action}"`)).toBe(whatsapp)
    }
    for (const action of ['flows', 'commerce']) {
      expect(html.includes(`data-testid="inbox-channel-${action}"`)).toBe(advanced)
    }
  })

  it.each([
    { locked: true, department: { id: 7, name: 'Care' }, fenced: true },
    { locked: true, department: null, fenced: false },
    { locked: false, department: { id: 7, name: 'Care' }, fenced: false },
  ])('fences the held department and the delete while support is locked ($locked, $department)', async ({ fenced, ...state }) => {
    const html = await renderChannelPage('meta', undefined, true, true, state)
    const disabled = (id: string) => new RegExp(' disabled[ =>]').test(html.match(new RegExp(`<[a-z]+[^>]*data-testid="${id}"[^>]*>`))![0])
    expect(disabled('inbox-channel-edit-department')).toBe(fenced)
    expect(disabled('inbox-channel-delete')).toBe(fenced)
    expect(disabled('inbox-channel-toggle')).toBe(false)
    expect(html.includes('locked-reason')).toBe(fenced)
  })

  // Only a Twilio page reads the parsed body while rendering; that body is what a save sends.
  it.each([true, false])('leaves the held department out of the saved body only while support is locked (%s)', async (locked) => {
    const safeParse = vi.spyOn(InboxChannelPatchSchema, 'safeParse')
    await renderChannelPage('twilio', undefined, true, true, { locked, department: { id: 7, name: 'Care' } })
    expect(safeParse).toHaveBeenLastCalledWith(locked ? { name: 'Support' } : { name: 'Support', department_id: 7 })
    safeParse.mockRestore()
  })

  it('keeps the management actions hidden without channel management permission', async () => {
    const html = await renderChannelPage('meta', undefined, false)
    expect(html).not.toContain('data-testid="inbox-channel-test"')
    expect(html).not.toContain('data-testid="inbox-channel-opportunity-mode"')
  })

  it('keeps the navigation of a read-only inbox and offers no change', async () => {
    const html = await renderChannelPage('meta', undefined, false, true)
    for (const action of ['templates', 'flows', 'commerce']) expect(html).toContain(`data-testid="inbox-channel-${action}"`)
    for (const action of ['test', 'opportunity-mode', 'toggle', 'delete']) expect(html).not.toContain(`data-testid="inbox-channel-${action}"`)
  })
})
