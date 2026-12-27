import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as interactive from '../../../composables/inbox/inboxInteractive'
import * as template from '../../../composables/inbox/inboxTemplate'
import * as automation from '../../../composables/inbox/inboxAutomation'
import * as endpointLabels from '../../../utils/integrationEndpoints'
import * as voiceLabels from '../../../utils/integrationVoice'
import * as messageLabels from '../../../utils/integrationMessaging'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as commerce from '../../../composables/inbox/inboxCommerce'
import * as chatState from '../../../utils/chatState'
import { ApiError } from '../../../composables/useApi'

// Run the real setup with a mounted Vue instance, so model refs and watchers have their actual lifecycle.
function setup(file: string, props: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  const filename = resolve(import.meta.dirname, '../../', file)
  const source = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'messaging-regression' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const query = () => ({ data: Vue.ref({ items: [], total: 0 }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: vi.fn() })
  const globals = {
    _defineComponent: Vue.defineComponent, _useModel: Vue.useModel, _mergeModels: Vue.mergeModels, computed: Vue.computed, reactive: Vue.reactive, ref: Vue.ref, watch: Vue.watch,
    onBeforeUnmount: Vue.onBeforeUnmount, useId: () => 'regression', nextTick: Vue.nextTick, refDebounced: (value: unknown) => value,
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }), useHydrated: () => Vue.ref(true), useAccess: () => ({ can: () => false }),
    useMe: () => ({ me: Vue.ref({ id: 1, tz: 'Asia/Riyadh' }) }), useApi: () => ({ $api: vi.fn() }),
    useQueryClient: () => ({ invalidateQueries: vi.fn(), setQueryData: vi.fn() }), useQuery: query,
    useInboxFlow: () => ({ data: Vue.ref(null) }), useInboxFlowsEnabled: () => Vue.ref(false), ...interactive, ...template, ...automation,
    ...endpointLabels, ...voiceLabels, ...messageLabels, ...integrationLabels,
    formatDateTime: () => '', CommunicationMessageStatus: {}, CommunicationCallStatus: {},
    useToast: () => ({ add: vi.fn() }), InboxFlowBubble: {}, InboxFlowPicker: {}, ApiError, ...extra,
  }
  const component = new Function(...Object.keys(globals), code)(...Object.values(globals))
  let state: any
  const app = Vue.createSSRApp({ ...component, setup(p: unknown, ctx: unknown) { state = component.setup(p, ctx); return () => null } }, props)
  return import('@vue/server-renderer').then(async ({ renderToString }) => { await renderToString(app); return state })
}

describe('remaining messaging capability and feature guards', () => {
  it('does not offer interactive forms when inbox.flows is unavailable', async () => {
    const state = await setup('inbox/InboxInteractiveBuilder.vue', { modelValue: interactive.emptyInteractiveDraft(), kind: 'whatsapp', formsAvailable: true })
    expect(state.types.value).not.toContain('flow')
  })
  it('does not offer a template form button without inbox.flows', async () => {
    const state = await setup('inbox/InboxTemplateButtonsEditor.vue', { modelValue: [] })
    expect(Vue.unref(state.KINDS)).not.toContain('flow')
    state.add('flow')
    expect(state.buttons.value).toEqual([])
  })
  it('offers only active queues when creating a scheduled report', async () => {
    const state = await setup('telephony/TelephonyReportScheduleForm.vue', { backTo: '/' }, {
      useQuery: (options: any) => ({ data: Vue.ref({ items: options.queryKey[1] === 'queues' ? [{ id: 2, name: 'Active', active: true }, { id: 3, name: 'Inactive', active: false }] : [] }) }),
    })
    expect(state.queueItems.value.map((item: any) => item.value)).toEqual(['all', '2'])
  })
})


it('searches eligible chat recipients and preserves their chosen names', async () => {
  const calls: Vue.MaybeRefOrGetter<string>[] = []
  const state = await setup('../pages/chat/new.vue', {}, {
    ConversationList: {}, ApiError, avatarProps: () => ({}), ...chatState,
    useRoute: () => ({ query: {}, hash: '' }), useRouter: () => ({ resolve: () => ({ fullPath: '/chat' }) }),
    useRecordListPaths: () => Vue.ref(['/chat']), owningListBack: () => '/chat',
    useCreateConversation: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
    useChatRecipients: (q: Vue.MaybeRefOrGetter<string>) => { calls.push(q); return { data: Vue.ref({ items: [{ id: 8, name: 'Eligible colleague' }], total: 1 }), error: Vue.ref(null), isFetching: Vue.ref(false) } },
  })
  expect(calls).toHaveLength(1)
  state.recipientSearch.value = 'Eligible'
  expect(Vue.toValue(calls[0]!)).toBe('Eligible')
  state.selectRecipients(8)
  expect(state.selected.value).toEqual([{ id: 8, name: 'Eligible colleague' }])
})


it('does not send checkout or a pay link when payments is unavailable', async () => {
  const checkout = vi.fn()
  const state = await setup('inbox/InboxOrderActions.vue', { orderId: 1, state: 'cart', paymentStatus: null, conversationId: 1, channelId: 1, windowOpen: true }, {
    ...commerce, InboxOrderCustomerStep: {}, InboxOrderEditor: {}, InboxTemplatePicker: {}, hasFeature: () => false,
    useAccess: () => ({ can: () => true }), useInboxOrder: () => ({ data: Vue.ref(null) }),
    useCheckoutInboxOrder: () => ({ mutateAsync: checkout, isPending: Vue.ref(false) }), useCancelInboxOrder: () => ({ mutate: vi.fn(), isPending: Vue.ref(false) }),
  })
  await state.submitCheckout()
  expect(checkout).not.toHaveBeenCalled()
})


it.each(['CommunicationLogCard.vue', 'CommunicationCallLogCard.vue'])('does not read privileged sender choices for a log-only reader in %s', async (file) => {
  let enabled: Vue.MaybeRefOrGetter<boolean> = true
  const query = () => ({ data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null) })
  await setup(`settings/${file}`, { canRetry: false }, {
    COMMUNICATION_PAGE_SIZE: 20, useIntegrationMessages: query, useIntegrationCalls: query,
    useRetryMessage: () => ({ isPending: Vue.ref(false) }),
    useIntegrationSenderOptions: (_filters: unknown, gate: Vue.MaybeRefOrGetter<boolean> = true) => { enabled = gate; return query() },
  })
  expect(Vue.toValue(enabled)).toBe(false)
})
it('does not read endpoint configuration for a log-only delivery reader', async () => {
  let enabled: Vue.MaybeRefOrGetter<boolean> = true
  const query = () => ({ data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null) })
  await setup('settings/IntegrationDeliveriesCard.vue', { canRedeliver: false }, {
    DELIVERY_PAGE_SIZE: 20, useIntegrationDeliveries: query, useRedeliverIntegrationDelivery: () => ({ isPending: Vue.ref(false) }),
    useIntegrationEndpoints: (gate: Vue.MaybeRefOrGetter<boolean> = true) => { enabled = gate; return query() },
  })
  expect(Vue.toValue(enabled)).toBe(false)
})

it('preserves an inactive scheduled queue label and requires a valid replacement before saving', async () => {
  const state = await setup('telephony/TelephonyReportScheduleForm.vue', { backTo: '/', schedule: { name: 'Daily', frequency: 'daily', time: '08:00', timezone: 'Asia/Riyadh', queue: { id: 3, name: 'Retired' }, recipients: [{ id: 1, name: 'Owner' }], active: true } }, {
    useQuery: (options: any) => ({ data: Vue.ref({ items: options.queryKey[1] === 'queues' ? [{ id: 3, name: 'Retired', active: false }] : [] }) }),
  })
  expect(state.queueItems.value.find((item: any) => item.value === '3')?.disabled).toBe(true)
  expect(state.validate().queueId).toBe('telephony.schedules.queueInactive')
})
