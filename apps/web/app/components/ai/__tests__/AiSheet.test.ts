import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as aiMarkdown from '../../../utils/aiMarkdown'
import * as aiMarkdownRender from '../../../utils/aiMarkdownRender'
import * as aiSuggestions from '../../../utils/aiSuggestions'
import * as aiThread from '../../../utils/aiThread'
import * as aiContext from '../../../utils/aiContext'
import { isBlockingLimit } from '../../../composables/useAiRun'

const file = resolve(import.meta.dirname, '../AiSheet.vue')
const composerStub = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(
    'form',
    {
      'data-composer': '',
      'data-compact': attrs.compact === undefined ? undefined : 'true',
      'data-hide-notice': attrs['hide-notice'] === undefined && attrs.hideNotice === undefined ? undefined : 'true',
    },
    slots.default?.(),
  ),
})
const marker = (tag: string, attrName: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(tag, { [attrName]: '', 'data-compact': attrs.compact === undefined ? undefined : 'true' }, slots.default?.()),
})
const card = (attrName: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs }) => () => Vue.h('div', { [attrName]: '', 'data-summary': attrs.summary === null ? 'null' : String(attrs.summary), 'data-read': String(attrs.read) }),
})
const NuxtLink = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: [String, Object], default: '' } },
  setup: (props, { attrs, slots }) => () => Vue.h('a', { ...attrs, href: typeof props.to === 'string' ? props.to : '#' }, slots.default?.()),
})
const UPopover = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { slots }) => () => Vue.h('div', { 'data-popover': '' }, [slots.default?.(), slots.content?.()]),
})
const stubs = {
  ...DEFAULT_STUBS, NuxtLink, UPopover,
  SharedEmptyState: Vue.defineComponent({ props: { title: String }, setup: (props, { attrs }) => () => Vue.h('div', attrs, props.title) }),
}

const messages = {
  'ai.errors.unavailable': 'غير متاح',
  'ai.history.new': 'محادثة جديدة', 'ai.history.empty': 'لا محادثات بعد', 'ai.history.untitled': 'محادثة بلا عنوان',
  'ai.history.waiting': 'بانتظار قرارك', 'ai.history.failed': 'تعذّر إكمالها',
  'ai.sheet.history': 'المحادثات الأخيرة', 'ai.sheet.allConversations': 'عرض كل المحادثات',
  'ai.note': 'يقترح ويوضّح فقط، ولا يعتمد أو يرسل أي شيء عنك.', 'ai.prompt': 'كيف أساعدك؟',
  'ai.help.askPage': 'اسأل عن هذه الصفحة', 'ai.help.open': 'اسأل عن استخدام ليوان',
  'ai.starters.label': 'أسئلة', 'ai.starters.overdue': 'ما المتأخر؟',
}

interface RecentRun { run_id: string; title: string | null; status: string; updated_at: string; archived: boolean }
interface Options {
  module?: string | null; items?: unknown[]; runId?: string | null; recentRuns?: RecentRun[]
  aiEnabled?: boolean; limit?: string | null; unavailable?: boolean; shown?: boolean
}

async function render({ module = 'tasks', items = [], runId = null, recentRuns = [], aiEnabled = true, limit = null, unavailable = false, shown = true }: Options = {}) {
  const activeModule = Vue.ref(module)
  const currentRunId = Vue.ref<string | null>(runId)
  const run = {
    runId: Vue.ref(runId), status: Vue.ref('idle'), items: Vue.ref(items), limit: Vue.ref(limit),
    limitResetsAt: Vue.ref(null), error: Vue.ref(null), failedPrompt: Vue.ref(null), unavailable: Vue.ref(unavailable),
    send: vi.fn(), decide: vi.fn(), load: vi.fn(), stop: vi.fn(), reset: vi.fn(),
  }
  const follow = vi.fn(() => ({ startNew: vi.fn() }))
  const useAiRun = vi.fn(() => run)
  const useAiRuns = vi.fn(() => ({
    data: Vue.ref({ items: recentRuns, total: recentRuns.length }),
    isLoading: Vue.ref(false),
    refetch: vi.fn(),
  }))
  const html = await renderShared(file, {}, {}, {
    messages, stubs,
    globals: {
      useRoute: () => ({ path: '/tasks' }), useRouter: () => ({ push: vi.fn() }),
      useRuntimeConfig: () => ({ public: { aiEnabled } }), useToast: () => ({ add: () => {} }),
      useMe: () => ({ me: Vue.ref({ id: 7, company: { id: 1 } }) }),
      resolveComponent: () => NuxtLink, onMounted: () => undefined,
      UIcon: undefined,
    },
    modules: {
      '@/components/ai/AiAvatar.vue': { __esModule: true, default: marker('i', 'data-avatar') },
      '@/components/ai/AiComposer.vue': { __esModule: true, default: composerStub },
      '@/components/ai/AiConfirmCard.vue': { __esModule: true, default: card('data-confirm') },
      '@/components/ai/AiContextChip.vue': { __esModule: true, default: Vue.defineComponent({ props: ['page'], setup: props => () => Vue.h('span', { 'data-context-chip': props.page }) }) },
      '@/components/ai/AiCopyButton.vue': { __esModule: true, default: marker('b', 'data-copy') },
      '@/components/ai/AiDraftCard.vue': { __esModule: true, default: card('data-draft') },
      '@/components/ai/AiLimitNotice.vue': { __esModule: true, default: marker('div', 'data-limit') },
      '@/components/ai/AiMessage.vue': { __esModule: true, default: Vue.defineComponent({ props: ['role', 'text', 'compact'], setup: (props, { slots }) => () => Vue.h('article', { 'data-role': props.role, 'data-compact': props.compact === undefined ? undefined : 'true' }, [props.text, slots.footer?.()]) }) },
      '@/components/ai/AiRecordCards.vue': { __esModule: true, default: marker('div', 'data-records') },
      '@/components/ai/AiSuggestionChips.vue': { __esModule: true, default: Vue.defineComponent({ props: ['items'], setup: props => () => Vue.h('ul', { 'data-chips': (props.items as string[]).join('|') }) }) },
      '@/components/ai/AiToolTrace.vue': { __esModule: true, default: marker('div', 'data-trace') },
      '@/composables/useAiConversation': { followSharedConversation: follow, useAiConversation: () => ({ currentRunId }) },
      '@/composables/useAiRun': { useAiRun, isBlockingLimit },
      '@/composables/useAiRuns': { useAiRuns },
      '@/composables/useAssistantSheet': { assistantContext: (_path: string, id: string | null) => id, useAssistantSheet: () => ({ shown: Vue.ref(shown) }) },
      '@/composables/useShellModel': { useShellModel: () => ({ activeModule }) },
      '@/utils/aiContext': aiContext, '@/utils/aiDraft': { prepareDraftHandoff: () => ({}), readCreatedId: () => null },
      '@/utils/aiSuggestions': aiSuggestions, '@/utils/aiThread': aiThread,
      '@/utils/aiMarkdown': aiMarkdown, '@/utils/aiMarkdownRender': aiMarkdownRender,
    },
  })
  return { html, run, follow, useAiRun, useAiRuns, currentRunId }
}

describe('AiSheet docked panel', () => {
  it('omits the removed "in this page now" block and places the live page context chip inside the compact notice-free composer', async () => {
    const { html } = await render({ module: 'tasks' })
    expect(html).not.toContain('ai-sheet-now')
    expect(html).toContain('data-composer')
    expect(html).toContain('data-compact="true"')
    expect(html).toContain('data-hide-notice="true"')
    expect(html).toContain('data-context-chip="tasks"')
    expect(html).toContain('overscroll-y-contain')
    expect(html).toContain('يقترح ويوضّح فقط')
  })

  it('omits the context chip when the current page has no assistant context', async () => {
    const { html } = await render({ module: null })
    expect(html).not.toContain('data-context-chip')
  })

  it('shows the inline conversation switcher with recent runs and a link to all conversations', async () => {
    const recentRuns: RecentRun[] = [
      { run_id: 'r_1', title: 'ملخص مهامي', status: 'done', updated_at: '2026-04-01T10:00:00Z', archived: false },
      { run_id: 'r_2', title: 'مشروع البوابة', status: 'waiting_user', updated_at: '2026-04-01T09:00:00Z', archived: false },
    ]
    const empty = await render({ recentRuns })
    expect(empty.html).toContain('data-testid="ai-sheet-history"')
    expect(empty.html).toContain('محادثة جديدة')
    expect(empty.html).toContain('ملخص مهامي')
    expect(empty.html).toContain('مشروع البوابة')
    expect(empty.html).toContain('بانتظار قرارك')
    expect(empty.html).toContain('data-testid="ai-sheet-all-conversations"')
    expect(empty.html).toContain('href="/ai"')
    expect(empty.html).not.toContain('ai-sheet-new')

    const talking = await render({
      runId: 'r_1',
      recentRuns,
      items: [{ kind: 'user', text: 'س' }, { kind: 'assistant', text: 'ج', records: [], streaming: false }],
    })
    expect(talking.html).toContain('data-testid="ai-sheet-new"')
    expect(talking.html).toMatch(/data-testid="ai-sheet-history"[\s\S]*?ملخص مهامي/)
  })

  it('offers starter questions when empty and omits follow-up chips once a conversation is open', async () => {
    const empty = await render()
    expect(empty.html).toContain('data-chips="ما المتأخر؟|')
    const talking = await render({ module: 'hr', items: [{ kind: 'user', text: 'س' }, { kind: 'assistant', text: 'ج', records: [], streaming: false }] })
    expect(talking.html).not.toContain('data-chips=')
  })

  it('draws the thread with the page\'s own parts, compact', async () => {
    const { html } = await render({ items: [
      { kind: 'user', text: 'س' },
      { kind: 'assistant', text: 'ج', records: [{ type: 'task', id: 1, label: 'م' }], streaming: false },
      { kind: 'confirm', callId: 'c1', tool: 't', toolKind: 'write_light', input: {}, summaryAr: 'ا', summaryEn: 'a', state: 'pending' },
      { kind: 'draft', callId: 'c2', tool: 't', payload: {}, summaryAr: 'ا', summaryEn: 'a', state: 'pending' },
    ] })
    for (const part of ['data-role="user"', 'data-role="assistant"', 'data-records', 'data-copy', 'data-confirm', 'data-draft']) expect(html).toContain(part)
    expect(html).toContain('data-compact="true"')
  })

  it('hands each card the sentence Odoo built, null when it could not, and whether the approval is of a read', async () => {
    const { html } = await render({ items: [
      { kind: 'confirm', callId: 'c1', tool: 't', toolKind: 'read', input: {}, summaryAr: 'يعرض مهامي', summaryEn: 'List my tasks', state: 'pending' },
      { kind: 'confirm', callId: 'c2', tool: 't', toolKind: 'write_light', input: {}, summaryAr: null, summaryEn: null, state: 'pending' },
      { kind: 'draft', callId: 'c3', tool: 't', payload: {}, summaryAr: null, summaryEn: null, state: 'pending' },
    ] })
    expect(html).toContain('data-confirm data-summary="يعرض مهامي" data-read="true"')
    expect(html).toContain('data-confirm data-summary="null" data-read="false"')
    expect(html).toContain('data-draft data-summary="null"')
  })

  it('follows the shared conversation and fetches recent runs only while shown and enabled', async () => {
    const shownOpen = await render({})
    expect(((shownOpen.follow.mock.calls[0] as unknown as [unknown, () => boolean])[1])()).toBe(true)
    expect((shownOpen.useAiRun.mock.calls[0] as unknown as [{ enabled: () => boolean }])[0].enabled()).toBe(true)
    expect(shownOpen.useAiRuns).toHaveBeenCalledExactlyOnceWith(false)

    const closed = await render({ shown: false })
    expect(((closed.follow.mock.calls[0] as unknown as [unknown, () => boolean])[1])()).toBe(false)
    expect((closed.useAiRun.mock.calls[0] as unknown as [{ enabled: () => boolean }])[0].enabled()).toBe(false)
    expect(closed.useAiRuns).not.toHaveBeenCalled()

    const off = await render({ aiEnabled: false })
    expect(((off.follow.mock.calls[0] as unknown as [unknown, () => boolean])[1])()).toBe(false)
    expect((off.useAiRun.mock.calls[0] as unknown as [{ enabled: () => boolean }])[0].enabled()).toBe(false)
    expect(off.useAiRuns).not.toHaveBeenCalled()
  })

  it('shows the unavailable state instead of the body when the assistant is off', async () => {
    const off = await render({ aiEnabled: false })
    expect(off.html).toContain('ai-sheet-unavailable')
    expect(off.html).not.toContain('ai-sheet-topbar')
    const down = await render({ unavailable: true })
    expect(down.html).toContain('ai-sheet-unavailable')
  })
})

describe('AiSheet help entry', () => {
  it('offers "ask about this page" on a page the assistant knows, and the general help entry elsewhere', async () => {
    const onPage = await render({ module: 'tasks' })
    expect(onPage.html).toContain('data-testid="ai-sheet-help"')
    expect(onPage.html).toContain('aria-label="اسأل عن هذه الصفحة"')
    const home = await render({ module: null })
    expect(home.html).toContain('aria-label="اسأل عن استخدام ليوان"')
    expect(home.html).not.toContain('اسأل عن هذه الصفحة')
  })
})
