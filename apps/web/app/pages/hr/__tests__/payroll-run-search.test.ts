import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeT } from '@liwan/ui/test/helpers/renderShared'
import * as routeListFilters from '../../../composables/useRouteListFilters'

// The payroll run's employee search: the page's real <script setup> and template on a renderer without a DOM. A
// navigation is slow (the route guard re-reads the identity), so the box must hold what is typed by itself.
type Props = Record<string, unknown>
let boxes: Array<() => Props> = []
const UInput = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' } },
  setup(props, { attrs }) { boxes.push(() => ({ ...attrs, modelValue: props.modelValue })); return () => null },
})
const Frame = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { slots }) { return () => Vue.h('div', [slots.filters?.(), slots.search?.(), slots.default?.()]) },
})

const renderer = Vue.createRenderer<object, object>({
  createElement: () => ({}), createText: () => ({}), createComment: () => ({}), setText: () => {}, setElementText: () => {},
  insert: () => {}, remove: () => {}, parentNode: () => null, nextSibling: () => null, patchProp: () => {},
})

function loadPage(globals: Record<string, unknown>): Vue.Component {
  const filename = resolve(import.meta.dirname, '../payroll/[runId]/index.vue')
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const source = compileScript(descriptor, { id: 'run', inlineTemplate: true }).content.replaceAll('import.meta.client', 'true')
  const code = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
  }).outputText
  const require = (specifier: string) => {
    if (specifier === 'vue') return Vue
    if (specifier === '@/composables/useRouteListFilters') return routeListFilters
    // Everything else the page imports is unused while the run is loaded and nothing is clicked.
    return new Proxy({ __esModule: true, default: Frame, HR_PAYSLIP_PAGE_SIZE: 25, hrPayslipsQuery: (input: Props) => input, ApiError: class {}, statusTag: () => ({}), formatPayrollMonth: () => '', payrollRunStateTone: () => '', parsePositiveId: Number, owningListBack: () => '/hr/payroll', recordChildTo: () => '', payrollFilesWritable: () => false }, { get: (target, key) => (target as Props)[key as string] })
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
  return exports.default!
}

beforeEach(() => { boxes = []; vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

describe('payroll run employee search', () => {
  it('keeps every typed character while the address lags, then searches once from the first page', async () => {
    const route = Vue.reactive({ path: '/hr/payroll/3', params: { runId: '3' }, query: { page: '2' } as Record<string, string | undefined>, hash: '' })
    const replace = vi.fn(async (_to: { query: Record<string, string | undefined> }) => {})
    let request: Vue.Ref<Props> | undefined
    const idle = { data: Vue.ref(undefined), error: Vue.ref(null), isLoading: Vue.ref(false), isFetching: Vue.ref(false), isPending: Vue.ref(false), refetch: () => {} }
    const run = { id: 3, month: '2026-12', state: 'draft', allowed_actions: [], warnings: [], employee_count: 2, totals: {} }
    const shared = {
      computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, nextTick: Vue.nextTick,
      useRoute: () => route, useRouter: () => ({ replace, afterEach: () => () => {}, onError: () => () => {} }), useHydrated: () => Vue.ref(true),
      useNuxtApp: () => ({ hook: () => () => {} }),
    }
    for (const [name, value] of Object.entries(shared)) vi.stubGlobal(name, value)
    const globals = {
      ...shared,
      useI18n: () => ({ t: fakeT(), te: () => false, locale: Vue.ref('ar') }),
      useRecordListPaths: () => Vue.ref([]),
      useAccess: () => ({ can: () => false, capabilities: Vue.ref([]) }),
      useMe: () => ({ me: Vue.ref(null) }),
      useApi: () => ({}),
      useHrPayrollRun: () => ({ ...idle, data: Vue.ref(run) }),
      useHrPayrollRunPayslips: (_: unknown, query: Vue.Ref<Props>) => { request = query; return idle },
      useHrPayrollRunTransition: () => ({ compute: idle, approve: idle, cancel: idle }),
      ...Object.fromEntries(['usePatchHrPayslipInputs', 'usePostHrPayrollRun', 'useRecordHrPayrollPayment', 'usePostHrEosProvision', 'useHrPayrollPostingPreview', 'usePaymentJournals', 'useHrEosProvisions', 'useHrBankProfiles'].map(name => [name, () => idle])),
    }
    const app = renderer.createApp(loadPage(globals))
    app.config.warnHandler = () => {}
    for (const name of ['SharedRecordPage', 'SharedRecordSection', 'SharedListCard', 'SharedFilterBar', 'SharedPageState', 'SharedEmptyState', 'SharedListFooter', 'UButton', 'UAlert', 'NuxtLink']) app.component(name, Frame)
    app.component('UInput', UInput)
    app.mount({})

    const box = () => boxes.at(-1)!()
    for (const typed of ['أ', 'أح', 'أحم', 'أحمد']) {
      ;(box()['onUpdate:modelValue'] as (value: string) => void)(typed)
      await vi.advanceTimersByTimeAsync(100)
      expect(box().modelValue).toBe(typed)
    }
    expect(replace).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(300)
    expect(replace).toHaveBeenCalledTimes(1)
    expect(replace.mock.calls[0]![0].query).toEqual({ q: 'أحمد', page: undefined })

    route.query = { q: 'أحمد' }
    await Vue.nextTick()
    expect(request!.value).toEqual({ q: 'أحمد', limit: 25, offset: 0 })
    app.unmount()
  })
})
