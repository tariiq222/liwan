import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as contracts from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationMessaging from '../../../utils/integrationMessaging'
import { providers, twilio, unifonic } from '../../../../stories/settings/integrationFixtures'

const filename = resolve(import.meta.dirname, '../CommunicationSenderForm.vue')

type Node = { type: string; props: Record<string, any>; children: Node[]; parent: Node | null; text?: string }
const node = (type = 'root'): Node => ({ type, props: {}, children: [], parent: null })
const renderer = Vue.createRenderer<Node, Node>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(el, parent) { el.parent = parent; parent.children.push(el) },
  remove(el) { if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1) },
  createElement: node, createText: text => ({ ...node('text'), text }), createComment: text => ({ ...node('comment'), text }),
  setText: (el, text) => { el.text = text }, setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})

const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
// A select keeps what the form hands it (items, model value) and lets a test choose an option.
const select = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('select', attrs) } })
const stubs = {
  ...DEFAULT_STUBS,
  ...Object.fromEntries(['UForm', 'UFormField', 'UInput', 'USwitch', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedFormActions'].map(name => [name, passthrough])),
  USelect: select,
}

const find = (root: Node, testId: string): Node | undefined =>
  root.props['data-testid'] === testId ? root : root.children.map(child => find(child, testId)).find(Boolean)
const values = (items: { value: string }[]) => items.map(item => item.value)

async function mount(accounts: unknown[]) {
  const component = loadShared(filename, {
    messages: {},
    modules: {
      '@liwan/contracts': contracts,
      '@/composables/useApi': { ApiError },
      '@/utils/integrationLabels': integrationLabels,
      '@/utils/integrationMessaging': integrationMessaging,
      '@/composables/useIntegrationConnections': { useIntegrationConnections: () => ({ data: Vue.ref({ items: accounts, total: accounts.length }) }) },
      '@/composables/useIntegrationProviders': { useIntegrationProviders: () => ({ data: Vue.ref(providers) }) },
      '@/composables/useIntegrationCommunications': {
        useAvailableNumbers: () => ({ data: Vue.ref({ items: [] }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => undefined }),
        useCreateIntegrationSender: () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined }),
      },
    },
    globals: { useI18n: () => ({ t: (key: string) => key, te: () => false }) },
  })
  const app = renderer.createApp(component, { backTo: '/settings/apps/integrations' })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = node()
  app.mount(root)
  await Vue.nextTick()
  return {
    channels: () => values(find(root, 'communication-sender-channel')!.props.items),
    kinds: () => values(find(root, 'communication-sender-kind')!.props.items),
    channel: () => find(root, 'communication-sender-channel')!.props.modelValue,
    kind: () => find(root, 'communication-sender-kind')!.props.modelValue,
    async choose(testId: string, value: unknown) {
      find(root, testId)!.props['onUpdate:modelValue'](value)
      await Vue.nextTick()
    },
  }
}

describe('CommunicationSenderForm sender options by provider', () => {
  it('offers a Unifonic account only SMS and the sender name', async () => {
    const form = await mount([unifonic])
    expect(form.channels()).toEqual(['sms'])
    expect(form.kinds()).toEqual(['alphanumeric'])
    expect(form.channel()).toBe('sms')
    expect(form.kind()).toBe('alphanumeric')
  })

  it('offers a Twilio account every channel and the kinds of the chosen one', async () => {
    const form = await mount([twilio])
    expect(form.channels()).toEqual(['sms', 'whatsapp', 'voice'])
    expect(form.kinds()).toEqual(['alphanumeric', 'number', 'service'])
    expect(form.kind()).toBe('number')
    await form.choose('communication-sender-channel', 'whatsapp')
    expect(form.kinds()).toEqual(['number', 'service'])
    await form.choose('communication-sender-channel', 'voice')
    expect(form.kinds()).toEqual(['number'])
  })

  it('moves channel and kind to values the new provider offers when the account changes', async () => {
    const form = await mount([twilio, unifonic])
    await form.choose('communication-sender-account', 3)
    await form.choose('communication-sender-channel', 'whatsapp')
    expect(form.channel()).toBe('whatsapp')
    expect(form.kind()).toBe('number')
    await form.choose('communication-sender-account', 4)
    expect(form.channels()).toEqual(['sms'])
    expect(form.channel()).toBe('sms')
    expect(form.kinds()).toEqual(['alphanumeric'])
    expect(form.kind()).toBe('alphanumeric')
  })
})
