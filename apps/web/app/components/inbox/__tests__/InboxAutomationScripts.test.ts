import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxChannelAutomation, InboxFlow } from '@liwan/contracts'
import * as helpers from '../../../composables/inbox/inboxAutomation'
import { mountScript } from './scriptHarness'

// The scripts of the automation components, compiled and run against stubbed composables (as the other component tests do).
function run(file: string, bindings: Record<string, unknown>, props: Record<string, unknown> = {}) {
  const filename = new URL(`../${file}`, import.meta.url).pathname
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: file }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const base = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    ...bindings,
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(base), code)(...Object.values(base))
  return Vue.proxyRefs(Vue.effectScope().run(() => component.setup(Vue.reactive(props), { expose: () => {}, emit: () => {} })))
}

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
