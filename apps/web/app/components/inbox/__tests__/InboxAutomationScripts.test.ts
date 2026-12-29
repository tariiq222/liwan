import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxChannelAutomation, InboxFlow, InboxRule, InboxRuleTestResult } from '@liwan/contracts'
import * as helpers from '../../../composables/inbox/inboxAutomation'
import { INBOX_PRIORITY_TONE } from '../../../composables/inbox/inboxPresentation'
import { mountScript } from './scriptHarness'

// The scripts of the automation components, compiled and run against stubbed composables (as the other component tests do).
function run(file: string, bindings: Record<string, unknown>, props: Record<string, unknown> = {}) {
  const filename = new URL(`../${file}`, import.meta.url).pathname
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: file }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const base = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    // The list joiner is auto-imported by Nuxt; the harness supplies it, and the separator answers with the Arabic
    // comma the test asserts on rather than echoing its own key.
    useI18n: () => ({ t: (key: string) => key === 'app.listSeparator' ? '، ' : key }), useHydrated: () => Vue.ref(true),
    joinList: (items: readonly string[], translate: (key: string) => string) => items.join(translate('app.listSeparator')),
    ...bindings,
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(base), code)(...Object.values(base))
  return Vue.proxyRefs(Vue.effectScope().run(() => component.setup(Vue.reactive(props), { expose: () => {}, emit: () => {} })))
}

const rule = (id: number, extra: Partial<InboxRule> = {}): InboxRule => ({
  id, sequence: id * 10, channel: null, flow: null, name: `rule ${id}`, active: true, match_kind: 'any', keywords: [], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true,
  reply: { body: 'x' }, resolve: false, department: null, assignee: null, tags: [], priority: null, ...extra,
})

const FLOW_ONE: Pick<InboxFlow, 'id' | 'name' | 'screens'> = {
  id: 1, name: 'طلب موعد',
  screens: [{
    id: 1, key: 'SCREEN_A', title: 'تفاصيل', footer_label: 'إرسال',
    fields: [
      { id: 1, kind: 'dropdown', key: 'service', label: 'نوع الخدمة', required: true, sensitive: false, options: [{ key: 'o1', title: 'كشف', description: null }, { key: 'o2', title: 'متابعة', description: null }] },
      { id: 2, kind: 'checkbox', key: 'topics', label: 'الموضوع', required: false, sensitive: false, min_selected: null, max_selected: null, options: [{ key: 'o1', title: 'حجز', description: null }, { key: 'o2', title: 'استفسار', description: null }] },
      { id: 3, kind: 'opt_in', key: 'consent', label: 'أوافق', required: false },
      { id: 4, kind: 'date', key: 'preferred_date', label: 'التاريخ', required: false, sensitive: false, helper_text: null, min_date: null, max_date: null },
      { id: 5, kind: 'text_input', key: 'city', label: 'المدينة', required: false, sensitive: false, input_type: 'text', helper_text: null, min_chars: null, max_chars: null },
    ],
  }],
}

describe('InboxRulesSection', () => {
  function mount(
    items: InboxRule[],
    testResult: InboxRuleTestResult | null = null,
    flows: Map<number, Pick<InboxFlow, 'id' | 'name' | 'screens'>> = new Map(),
    flowsEnabled = true,
  ) {
    const reorder = vi.fn(); const patch = vi.fn(); const remove = vi.fn(); const toast = vi.fn()
    const seenFlowIds: number[][] = []
    const state = run('InboxRulesSection.vue', {
      ...helpers, INBOX_PRIORITY_TONE, useToast: () => ({ add: toast }), useAccess: () => ({ can: () => true }),
      useInboxRules: () => ({ data: Vue.ref({ items, total: items.length }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useInboxFlowsEnabled: () => Vue.ref(flowsEnabled),
      useInboxFlowsByIds: (ids: Vue.MaybeRefOrGetter<readonly number[]>) => {
        const requested = [...Vue.toValue(ids)]
        seenFlowIds.push(requested)
        return Vue.computed(() => new Map(requested.flatMap(id => (flows.has(id) ? [[id, flows.get(id)!] as const] : []))))
      },
      useReorderInboxRules: () => ({ mutate: reorder, isPending: Vue.ref(false) }),
      useSaveInboxRule: () => ({ mutate: patch, isPending: Vue.ref(false) }),
      useDeleteInboxRule: () => ({ mutate: remove, isPending: Vue.ref(false) }),
    }, { testResult })
    return { state, reorder, patch, remove, seenFlowIds }
  }

  it('posts the whole new order when a rule moves, and does not move past an end', () => {
    const items = [rule(1), rule(2), rule(3)]
    const { state, reorder } = mount(items)
    state.move(items[2], -1)
    expect(reorder).toHaveBeenCalledWith([1, 3, 2], expect.anything())
    state.move(items[0], -1)
    expect(reorder).toHaveBeenLastCalledWith([1, 2, 3], expect.anything())
  })

  it('switches a rule off with a partial patch', () => {
    const { state, patch } = mount([rule(1)])
    state.toggle(rule(1), false)
    expect(patch).toHaveBeenCalledWith({ id: 1, body: { active: false } }, expect.anything())
  })

  it('deletes only after the inline confirmation', () => {
    const { state, remove } = mount([rule(1)])
    state.confirmDelete()
    expect(remove).not.toHaveBeenCalled()
    state.deleting = rule(1)
    state.confirmDelete()
    expect(remove).toHaveBeenCalledWith(1, expect.anything())
  })

  it('summarises the match, the channel and the hours condition', () => {
    const { state } = mount([])
    expect(state.summary(rule(1, { match_kind: 'contains', keywords: ['حجز', 'موعد'], channel: { id: 1, name: 'واتساب' }, hours: 'outside' })))
      .toBe('inbox.automation.rules.match.contains: حجز، موعد · واتساب · inbox.automation.rules.hours.outside')
  })

  it('tracks matched rule ids from the active simulation result', () => {
    const { state } = mount([rule(1), rule(2)], {
      inside_hours: true,
      auto_message: 'welcome',
      rules: [{ id: 2, name: 'rule 2' }],
    })
    expect([...state.matchedIds]).toEqual([2])
  })

  it('loads flows only for rules with flow answer conditions, resolves labels and falls back safely', () => {
    const flowRule = rule(3, { match_kind: 'flow', flow: { id: 1, name: 'طلب موعد' }, flow_field_key: 'service', flow_answer_value: 'o1' })
    const plainFlowRule = rule(4, { match_kind: 'flow', flow: { id: 2, name: 'استفسار' } })
    const loaded = mount([flowRule, plainFlowRule], null, new Map([[1, FLOW_ONE]]))
    expect(loaded.seenFlowIds).toEqual([[1]])
    expect(loaded.state.flowCondition(flowRule)).toEqual({ fieldLabel: 'نوع الخدمة', answerLabel: 'كشف' })
    expect(loaded.state.flowCondition(plainFlowRule)).toBeNull()
    expect(loaded.state.summary(flowRule)).toContain('طلب موعد')
    expect(loaded.state.summary(flowRule)).toContain('inbox.automation.flow.flowFieldCondition')

    const unloaded = mount([flowRule])
    expect(unloaded.state.flowCondition(flowRule)).toEqual({ fieldLabel: 'service', answerLabel: 'o1' })
  })

  it('skips flow detail queries when inbox.flows is disabled and still shows raw key fallback', () => {
    const flowRule = rule(3, { match_kind: 'flow', flow: { id: 1, name: 'طلب موعد' }, flow_field_key: 'service', flow_answer_value: 'o1' })
    const disabled = mount([flowRule], null, new Map([[1, FLOW_ONE]]), false)
    expect(disabled.seenFlowIds).toEqual([[]])
    expect(disabled.state.flowCondition(flowRule)).toEqual({ fieldLabel: 'service', answerLabel: 'o1' })
    expect(disabled.state.flowConditionText(flowRule)).toBe('inbox.automation.flow.flowFieldCondition')
  })
})

describe('InboxRuleTester', () => {
  const testerFile = new URL('../InboxRuleTester.vue', import.meta.url)

  function mountTester(flowsById: Record<number, Pick<InboxFlow, 'id' | 'name' | 'screens'>> = { 1: FLOW_ONE }) {
    const runTest = vi.fn()
    const mounted = mountScript(testerFile, {
      ...helpers,
      InboxFlowPicker: {},
      useInboxAutomationChannels: () => ({ data: Vue.ref({ items: [{ id: 1, name: 'واتساب' }, { id: 2, name: 'تيك توك' }], total: 2 }) }),
      useTestInboxRules: () => ({ mutate: runTest, isPending: Vue.ref(false) }),
      useInboxFlow: (id: Vue.MaybeRefOrGetter<number | null>) => ({
        data: Vue.computed(() => {
          const value = Vue.toValue(id)
          return value ? flowsById[value] ?? null : null
        }),
      }),
    }, { result: null })
    return { ...mounted, runTest }
  }

  it('submits cleaned flow_answers in flow mode, omits them when empty, and clears them on flow or channel change', () => {
    const { state, runTest, stop } = mountTester()
    try {
      state.mode = 'flow'
      state.flowId = 1
      expect(state.inputFields.map((field: { key: string }) => field.key)).toEqual(['service', 'topics', 'consent', 'preferred_date', 'city'])

      // Empty answers omit flow_answers from payload
      state.submit()
      expect(runTest).toHaveBeenLastCalledWith({ channel_id: 1, text: null, option_id: null, flow_id: 1, at: null }, expect.anything())

      // Populated answers send cleaned values of each field kind
      state.setSingleChoice('service', 'o1')
      state.setCheckboxAnswer('topics', ['o1', 'o2'])
      state.setOptInAnswer('consent', 'true')
      state.setDateAnswer('preferred_date', '2026-11-05')
      state.setTextAnswer('city', '  الرياض  ')
      state.submit()
      expect(runTest).toHaveBeenLastCalledWith({
        channel_id: 1, text: null, option_id: null, flow_id: 1,
        flow_answers: { service: 'o1', topics: ['o1', 'o2'], consent: true, preferred_date: '2026-11-05', city: 'الرياض' },
        at: null,
      }, expect.anything())

      // Switching flow clears answers
      state.flowId = 2
      expect(state.flowAnswers).toEqual({})

      // Switching channel also clears answers
      state.flowId = 1
      state.setSingleChoice('service', 'o2')
      state.channelId = 2
      expect(state.flowAnswers).toEqual({})
    } finally {
      stop()
    }
  })
})

describe('InboxChannelAutomationForm', () => {
  const stored: InboxChannelAutomation = {
    welcome: { enabled: false, idle_days: 0, content: null },
    away: { enabled: false, repeat_hours: 12, content: null },
    csat: { enabled: false, question: 'كيف تقيّم خدمتنا؟', good: 'راضٍ', neutral: 'محايد', bad: 'غير راضٍ' },
  }
  function mount() {
    const save = vi.fn(); const toast = vi.fn()
    const state = run('InboxChannelAutomationForm.vue', {
      ...helpers, InboxAutoContentEditor: {}, InboxChannelOffNotice: {}, useInboxChannelKindOff: () => Vue.ref(false), useToast: () => ({ add: toast }),
      useSaveInboxChannelAutomation: () => ({ mutate: save, isPending: Vue.ref(false) }),
    }, { channelId: 1, automation: stored })
    return { state, save }
  }

  it('is clean until something changes, and saves the changed block', () => {
    const { state, save } = mount()
    state.submit()
    expect(save).not.toHaveBeenCalled()
    state.draft.csat.enabled = true
    expect(state.dirty).toBe(true)
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ csat: { ...stored.csat, enabled: true } }), expect.anything())
  })

  it('does not save an enabled welcome without content, and says so', () => {
    const { state, save } = mount()
    state.draft.welcome.enabled = true
    state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.missing('welcome')).toBe(true)
    state.draft.welcome.content.body = 'أهلًا'
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ welcome: { enabled: true, idle_days: 0, content: { body: 'أهلًا' } } }), expect.anything())
  })
})
