import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as aiContext from '../../utils/aiContext'
import * as aiSuggestions from '../../utils/aiSuggestions'
import * as aiThread from '../../utils/aiThread'
import * as aiDraft from '../../utils/aiDraft'

const file = resolve(import.meta.dirname, '../ai/index.vue')
const box = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
// A card reports the props the page gave it, so the page's own wiring is what is asserted.
const card = (attrName: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('div', { [attrName]: '', 'data-summary': attrs.summary === null ? 'null' : String(attrs.summary), 'data-read': String(attrs.read) }) })

async function render(items: unknown[]) {
  const run = { runId: Vue.ref('r1'), mode: Vue.ref('assistant'), status: Vue.ref('waiting_user'), items: Vue.ref(items), limit: Vue.ref(null), limitResetsAt: Vue.ref(null), error: Vue.ref(null), failedPrompt: Vue.ref(null), unavailable: Vue.ref(false), send: vi.fn(), decide: vi.fn(), load: vi.fn(), stop: vi.fn(), reset: vi.fn() }
  const modules: Record<string, unknown> = {
    '@vueuse/core': { useMediaQuery: () => Vue.ref(true) },
    '@tanstack/vue-query': { useQueryClient: () => ({ invalidateQueries: vi.fn() }) },
    '@/composables/useAiRun': { isBlockingLimit: () => false, useAiRun: () => run },
    '@/composables/useAiConversation': { useAiConversation: () => ({ currentRunId: Vue.ref('r1'), newRunTick: Vue.ref(0), requestNew: vi.fn() }) },
    '@/composables/useAiRuns': { aiRunKeys: { all: ['ai-runs'] }, useAiRuns: () => ({ data: Vue.ref({ items: [] }) }) },
    '@/composables/useAssistantSheet': { useAssistantSheet: () => ({ returnToDocked: vi.fn(), lastNonAiPath: Vue.ref('/') }) },
    '@/utils/aiContext': aiContext, '@/utils/aiSuggestions': aiSuggestions, '@/utils/aiThread': aiThread, '@/utils/aiDraft': aiDraft,
  }
  for (const match of readFileSync(file, 'utf8').matchAll(/from '(@\/components\/ai\/[^']+\.vue)'/g)) {
    const name = match[1]!
    modules[name] = { __esModule: true, default: name.endsWith('/AiConfirmCard.vue') ? card('data-confirm') : name.endsWith('/AiDraftCard.vue') ? card('data-draft') : box }
  }
  return renderShared(file, {}, {}, {
    modules,
    stubs: { ...DEFAULT_STUBS, SharedPageContainer: box, SharedEmptyState: box, AiHandoffLine: box, AiWithheldLine: box },
    globals: {
      useRoute: () => ({ path: '/ai', query: {} }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useRuntimeConfig: () => ({ public: { aiEnabled: true } }),
      useMe: () => ({ me: Vue.ref({ id: 7, name: 'سارة', company: { id: 1 } }) }), onMounted: () => undefined,
    },
  })
}

describe('the /ai page cards', () => {
  it('hands each card the sentence Odoo built, null when it could not, and whether the approval is of a read', async () => {
    const html = await render([
      { kind: 'user', text: 'س' },
      { kind: 'confirm', callId: 'c1', tool: 't', toolKind: 'read', input: {}, summaryAr: 'يعرض مهامي', summaryEn: 'List my tasks', state: 'pending' },
      { kind: 'confirm', callId: 'c2', tool: 't', toolKind: 'write_light', input: {}, summaryAr: null, summaryEn: null, state: 'pending' },
      { kind: 'draft', callId: 'c3', tool: 't', payload: {}, summaryAr: null, summaryEn: null, state: 'pending' },
    ])
    expect(html).toContain('data-confirm data-summary="يعرض مهامي" data-read="true"')
    expect(html).toContain('data-confirm data-summary="null" data-read="false"')
    expect(html).toContain('data-draft data-summary="null"')
    expect(html).toContain('data-testid="ai-dock-return"')
  })
})
