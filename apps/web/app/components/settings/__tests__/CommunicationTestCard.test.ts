import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { IntegrationSenderSchema, type IntegrationMessagingTest, type IntegrationSender } from '@liwan/contracts'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared, pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationMessaging from '../../../utils/integrationMessaging'
import { providers, senders } from '../../../../stories/settings/integrationFixtures'

const filename = resolve(import.meta.dirname, '../CommunicationTestCard.vue')

const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
const form = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('form', attrs, slots.default?.()) } })
const control = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('div', attrs) } })
const stubs = {
  ...DEFAULT_STUBS,
  ...Object.fromEntries(['SharedRecordSection', 'SharedForbiddenState', 'SharedUnsavedChanges', 'UFormField', 'UInput', 'UTextarea'].map(name => [name, passthrough])),
  SharedPageState: pageStateStub,
  UForm: form,
  USelect: control,
  SharedSegmentedControl: control,
}

const byTestId = (root: HostNode, testId: string) => findNode(root, candidate => candidate.props['data-testid'] === testId)
const values = (items: unknown) => (items as { value: string }[]).map(item => item.value)

const twilioSender = senders.items[0]!
const unifonicSender = IntegrationSenderSchema.parse({
  id: 21, connection_id: 4, provider: 'unifonic', channel: 'sms', kind: 'alphanumeric', value: 'Liwan',
  is_default: true, active: true, created_at: '2030-01-14T08:00:00Z',
})

interface MountOptions {
  providersError?: unknown
  providersLoaded?: boolean
  sendersError?: unknown
  sendersLoaded?: boolean
}

async function mount(senderList: IntegrationSender[], options: MountOptions = {}) {
  const sentBodies: IntegrationMessagingTest[] = []
  let sendersRefetchCalls = 0
  let providersRefetchCalls = 0
  const providersData = (options.providersLoaded ?? !options.providersError) ? providers : undefined
  const sendersData = (options.sendersLoaded ?? !options.sendersError) ? { items: senderList, total: senderList.length } : undefined
  const component = loadShared(filename, {
    messages: {},
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDateTime: () => '' },
      '@/components/settings/CommunicationMessageStatus.vue': { __esModule: true, default: passthrough },
      '@/composables/useApi': { ApiError },
      '@/utils/integrationLabels': integrationLabels,
      '@/utils/integrationMessaging': integrationMessaging,
      '@/composables/useIntegrationProviders': {
        useIntegrationProviders: () => ({
          data: Vue.ref(providersData),
          isLoading: Vue.ref(false),
          error: Vue.ref(options.providersError ?? null),
          refetch: async () => { providersRefetchCalls += 1 },
        }),
      },
      '@/composables/useIntegrationCommunications': {
        useIntegrationSenderOptions: () => ({
          data: Vue.ref(sendersData),
          isLoading: Vue.ref(false),
          error: Vue.ref(options.sendersError ?? null),
          refetch: async () => { sendersRefetchCalls += 1 },
        }),
        useIntegrationMessageTemplates: () => ({ data: Vue.ref({ items: [{ sid: 'HX' + 'b'.repeat(32), name: 'Approved welcome', language: 'ar', variables: ['1'], types: ['twilio/text'] }], total: 1 }), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: async () => undefined }),
        useSendTestMessage: () => ({
          isPending: Vue.ref(false),
          mutateAsync: async (body: IntegrationMessagingTest) => {
            sentBodies.push(body)
            return { id: sentBodies.length }
          },
        }),
        useRetryMessage: () => ({ isPending: Vue.ref(false), mutateAsync: async () => ({ id: 1 }) }),
        useTestMessage: () => ({
          data: Vue.ref(undefined),
          isLoading: Vue.ref(false),
          isFetching: Vue.ref(false),
          error: Vue.ref(null),
          refetch: async () => undefined,
        }),
      },
    },
    globals: { useI18n: () => ({ t: (key: string) => key, te: () => false }) },
  })
  const app = hostRenderer.createApp(component, { canManage: true, canRetry: false })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  await Vue.nextTick()
  return {
    sentBodies,
    has: (testId: string) => byTestId(root, testId) !== undefined,
    modeItems: () => values(byTestId(root, 'communication-test-mode')!.props.items),
    mode: () => byTestId(root, 'communication-test-mode')?.props.modelValue,
    templateChoices: () => byTestId(root, 'communication-test-template-choice')?.props.items,
    pageError: () => byTestId(root, 'page-state-error')?.props.error,
    sendersRefetched: () => sendersRefetchCalls,
    providersRefetched: () => providersRefetchCalls,
    async choose(testId: string, value: unknown) {
      const update = byTestId(root, testId)!.props['onUpdate:modelValue'] as (next: unknown) => void
      update(value)
      await Vue.nextTick()
    },
    async submit() {
      const formNode = findNode(root, candidate => candidate.type === 'form')!
      const onSubmit = formNode.props.onSubmit as () => Promise<void>
      await onSubmit()
      await Vue.nextTick()
    },
    retryLoad() {
      const retry = byTestId(root, 'page-state-error')!.props.onRetry as () => void
      retry()
    },
  }
}

describe('CommunicationTestCard template mode by provider capability', () => {
  it('offers no template mode for a Unifonic sender', async () => {
    const card = await mount([unifonicSender])
    expect(card.has('communication-test-mode')).toBe(false)
    expect(card.has('communication-test-template')).toBe(false)
    expect(card.has('communication-test-variables')).toBe(false)
    expect(card.has('communication-test-text-hint')).toBe(true)
  })

  it('offers text and template modes for a Twilio sender', async () => {
    const card = await mount([twilioSender])
    expect(card.has('communication-test-mode')).toBe(true)
    expect(card.modeItems()).toEqual(['text', 'template'])
    expect(card.mode()).toBe('text')
    expect(card.has('communication-test-text-hint')).toBe(true)
    await card.choose('communication-test-mode', 'template')
    expect(card.has('communication-test-template')).toBe(true)
    expect(card.has('communication-test-variables')).toBe(true)
    expect(card.has('communication-test-text-hint')).toBe(false)
  })

  it('returns to free text when the sender changes to Unifonic while template mode is active', async () => {
    const card = await mount([twilioSender, unifonicSender])
    await card.choose('communication-test-sender', twilioSender.id)
    await card.choose('communication-test-mode', 'template')
    expect(card.has('communication-test-template')).toBe(true)
    await card.choose('communication-test-sender', unifonicSender.id)
    expect(card.has('communication-test-mode')).toBe(false)
    expect(card.has('communication-test-template')).toBe(false)
    expect(card.has('communication-test-text-hint')).toBe(true)
    await card.choose('communication-test-sender', twilioSender.id)
    expect(card.has('communication-test-mode')).toBe(true)
    expect(card.mode()).toBe('text')
    expect(card.has('communication-test-template')).toBe(false)
  })

  it('offers template mode before a sender is chosen and sends content_sid only for Twilio', async () => {
    const templateSid = `HX${'a'.repeat(32)}`
    const card = await mount([twilioSender, unifonicSender])
    expect(card.has('communication-test-mode')).toBe(true)
    expect(card.modeItems()).toEqual(['text', 'template'])
    await card.choose('communication-test-mode', 'template')
    await card.choose('communication-test-to', '+966555000001')
    await card.choose('communication-test-template', templateSid)
    await card.choose('communication-test-sender', twilioSender.id)
    await card.submit()
    expect(card.sentBodies[0]).toEqual({ sender_id: twilioSender.id, to: '+966555000001', content_sid: templateSid })
    await card.choose('communication-test-sender', unifonicSender.id)
    await card.submit()
    expect(card.sentBodies[1]).toEqual({ sender_id: unifonicSender.id, to: '+966555000001' })
    expect('content_sid' in card.sentBodies[1]!).toBe(false)
  })

  it('shows the error state and refetches both reads when loading providers fails', async () => {
    const error = new ApiError(500, 'server_error', 'providers failed')
    const card = await mount([twilioSender], { providersError: error })
    expect(card.pageError()).toBe(error)
    expect(card.has('communication-test-sender')).toBe(false)
    card.retryLoad()
    expect(card.sendersRefetched()).toBe(1)
    expect(card.providersRefetched()).toBe(1)
  })

  it('shows the error state when loading senders fails without prior data', async () => {
    const error = new ApiError(500, 'server_error', 'senders failed')
    const card = await mount([twilioSender], { sendersError: error })
    expect(card.pageError()).toBe(error)
    expect(card.has('communication-test-sender')).toBe(false)
  })

  it('keeps the form when a background providers refetch fails after data loaded', async () => {
    const error = new ApiError(500, 'server_error', 'providers refetch failed')
    const card = await mount([twilioSender], { providersError: error, providersLoaded: true })
    expect(card.pageError()).toBeUndefined()
    expect(card.has('communication-test-sender')).toBe(true)
    expect(card.has('communication-test-mode')).toBe(true)
  })

  it('keeps the form when a background senders refetch fails after data loaded', async () => {
    const error = new ApiError(500, 'server_error', 'senders refetch failed')
    const card = await mount([twilioSender], { sendersError: error, sendersLoaded: true })
    expect(card.pageError()).toBeUndefined()
    expect(card.has('communication-test-sender')).toBe(true)
    expect(card.has('communication-test-mode')).toBe(true)
  })
})

it('offers provider account templates inside the existing template test mode', async () => {
  const view = await mount([twilioSender])
  await view.choose('communication-test-mode', 'template')
  expect(view.templateChoices()).toEqual([{ value: 'HX' + 'b'.repeat(32), label: 'Approved welcome · ar' }])
})
