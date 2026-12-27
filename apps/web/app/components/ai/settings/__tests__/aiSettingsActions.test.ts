import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../../composables/useApi'
import * as formFeedback from '../../../../utils/formFeedback'

const apps: Array<{ unmount: () => void }> = []
afterEach(() => apps.splice(0).forEach(app => app.unmount()))
const box = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, [slots.actions?.(), slots.default?.()]) })
const input = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('input', attrs) })
function mount(file: string, mutate: () => Promise<unknown>, props: Record<string, unknown> = {}) {
  const toast = vi.fn()
  const mutation = () => ({ mutateAsync: mutate, isPending: Vue.ref(false) })
  const component = loadShared(resolve(import.meta.dirname, `../${file}`), {
    globals: {
      useI18n: () => ({ t: (key: string) => key, te: () => false }),
      useAccess: () => ({ mayDecide: Vue.ref(true), can: () => true }),
      useToast: () => ({ add: toast }),
    },
    modules: {
      '@/composables/useApi': { ApiError }, '@/utils/formFeedback': formFeedback,
      '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(null) }) },
      '@/composables/settings/useSettingsForm': { useSettingsForm: ({ source, read }: { source: () => unknown; read: (value: unknown) => object }) => ({ draft: Vue.ref(read(source())), state: Vue.ref({}), save: vi.fn(), revert: vi.fn(), reload: vi.fn() }) },
      '@/composables/ai/useAiSettings': {
        useSaveAiKey: mutation, useRemoveAiKey: mutation, useSaveAiSettings: mutation, useRebuildAiKnowledge: mutation, useDecideAiCompanyNote: mutation,
        useAiCompanyMemory: () => ({ data: Vue.ref({ items: [{ id: 1, content: 'Note', status: 'proposed' }], total: 1 }) }),
      },
    },
  })
  const root = createHostNode()
  const app = hostRenderer.createApp(component, props)
  for (const name of ['SharedRecordSection', 'SharedSettingRow', 'SharedSettingsCard', 'SharedSubCard', 'SharedFormActions', 'SharedInlineConfirm', 'SharedPageState', 'UAlert', 'UBadge', 'UButton', 'UFormField']) app.component(name, box)
  for (const name of ['UInput', 'USelect', 'USwitch']) app.component(name, input)
  app.mount(root); apps.push(app)
  return { toast, root }
}

it('clears provider model, endpoint and typed secret after removing the saved key', async () => {
  const config = { key: { configured: true, provider: 'custom', model: 'old-model', base_url: 'https://old.example', last4: 'abcd' }, providers: [{ name: 'custom', needs_api_key: true, needs_base_url: true }] }
  const { root } = mount('AiKeyCard.vue', async () => ({ ...config, key: { configured: false, provider: null, model: null, base_url: null, last4: null } }), { config })
  const value = () => findNode(root, node => node.props.id === 'ai-key-value')!
  ;(value().props['onUpdate:modelValue'] as (value: string) => void)('unsaved-secret')
  const remove = findNode(root, node => node.props.label === 'ai.settings.key.remove')!
  ;(remove.props.onClick as () => void)()
  await Vue.nextTick()
  const confirm = findNode(root, node => node.props['confirm-label'] === 'ai.settings.key.remove')!
  await (confirm.props.onConfirm as () => Promise<void>)()
  await Vue.nextTick()
  expect(findNode(root, node => node.props.id === 'ai-key-model')?.props.modelValue).toBe('')
  expect(findNode(root, node => node.props.id === 'ai-key-base-url')?.props.modelValue).toBe('')
  expect(value().props.modelValue).toBe('')
})

it('preserves the localized reason when rebuilding knowledge is refused', async () => {
  const error = new ApiError(409, 'knowledge_unavailable', 'Localized unavailable reason')
  const { root, toast } = mount('AiKnowledgeCard.vue', async () => { throw error }, { settings: { knowledge_enabled: true }, reloadSettings: vi.fn() })
  ;(findNode(root, node => node.props['data-testid'] === 'ai-knowledge-rebuild')!.props.onClick as () => void)()
  await Vue.nextTick()
  await (findNode(root, node => node.props['confirm-label'] === 'ai.settings.knowledge.rebuild')!.props.onConfirm as () => Promise<void>)()
  expect(toast).toHaveBeenCalledWith({ title: 'Localized unavailable reason', color: 'error' })
})

it('preserves localized company note refusals', async () => {
  const { root, toast } = mount('AiCompanyMemoryCard.vue', async () => { throw new ApiError(409, 'stale_company', 'Company changed') })
  await (findNode(root, node => node.props.label === 'ai.settings.companyMemory.approve')!.props.onClick as () => Promise<void>)()
  expect(toast).toHaveBeenCalledWith({ title: 'Company changed', color: 'error' })
})
