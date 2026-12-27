import { resolve } from 'node:path'
import * as Vue from 'vue'
import { expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as registry from '../../modules/registry'

async function render({ writable = true, aiEnabled = true, canUse = true } = {}) {
  const enabled = vi.fn()
  const box = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, [slots.actions?.(), slots.default?.()]) })
  const html = await renderShared(resolve(import.meta.dirname, '../ai/memory.vue'), {}, {}, {
    globals: {
      useAccess: () => ({ can: () => canUse }), useRuntimeConfig: () => ({ public: { aiEnabled } }),
      useMe: () => ({ me: Vue.ref({ platform: { readable_features: ['ai.enabled'], writable_features: writable ? ['ai.enabled'] : [] } }) }),
      useToast: () => ({ add: vi.fn() }),
    },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate: (value: string) => value },
      '@/modules/registry': registry,
      '@/composables/ai/useAiMemory': {
        useAiMemory: (gate: unknown = true) => { enabled(gate); return { data: Vue.ref({ items: [{ id: 1, content: 'Personal note', created_at: '2026-12-01' }], total: 1 }) } },
        useForgetAiNotes: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
      },
    },
    stubs: { ...DEFAULT_STUBS, SharedPageState: box, SharedInlineConfirm: box, SharedEmptyState: box, SharedPageContainer: box, SharedPageHeader: box, SharedRecordSection: box, SharedSubCard: box, SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('p', { 'data-forbidden': '' }) }) },
  })
  return { html, enabled: Vue.toValue(enabled.mock.calls[0]?.[0]) }
}
it('keeps personal memory readable without offering deletion while read-only', async () => {
  const { html, enabled } = await render({ writable: false })
  expect(enabled).toBe(true)
  expect(html).toContain('Personal note')
  expect(html).not.toContain('ai.memory.delete')
})
it.each([{ aiEnabled: false }, { canUse: false }])('does not query or offer memory when unavailable: %j', async (options) => {
  const { html, enabled } = await render(options)
  expect(enabled).toBe(false)
  expect(html).not.toContain('Personal note')
})
