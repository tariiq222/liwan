import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxChannelAutomation } from '@liwan/contracts'
import * as helpers from '../../../composables/inbox/inboxAutomation'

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
