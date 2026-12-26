import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import arOnboarding from '../../../../i18n/locales/ar/hr-onboarding.json'
import arOffboarding from '../../../../i18n/locales/ar/hr-offboarding.json'
import enOnboarding from '../../../../i18n/locales/en/hr-onboarding.json'
import enOffboarding from '../../../../i18n/locales/en/hr-offboarding.json'

const AREAS = [
  { area: 'onboarding', namespace: 'hrOnboarding', ar: arOnboarding, en: enOnboarding },
  { area: 'offboarding', namespace: 'hrOffboarding', ar: arOffboarding, en: enOffboarding },
] as const
const PLAN = { id: 7, name: 'Lifecycle plan', department: null, active: false, steps: [] }
const Stub = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.filters?.(), slots.default?.(), slots.footer?.()]) })

// Compile the real script and template; assertions below exercise render output and
// emitted handlers, rather than matching component source text.
function compile(relativePath: string, bindings: Record<string, unknown>) {
  const filename = resolve(import.meta.dirname, '../../..', relativePath)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const transpile = (source: string) => ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  const script = compileScript(descriptor, { id: relativePath }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const template = compileTemplate({
    source: descriptor.template!.content, filename, id: relativePath,
    compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
  })
  if (template.errors.length) throw template.errors[0]
  return { component, render: new Function('Vue', transpile(template.code))(Vue) }
}

function translator(messages: object) {
  return (key: string) => {
    const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], messages)
    if (typeof value !== 'string') throw new Error(`Missing translation: ${key}`)
    return value
  }
}

function page(config: typeof AREAS[number], locale: 'ar' | 'en', options: { hydrated?: boolean; manage?: boolean; patch?: ReturnType<typeof vi.fn> } = {}) {
  const t = translator(config[locale])
  const hydrated = Vue.ref(options.hydrated ?? true)
  const patch = options.patch ?? vi.fn(async () => ({}))
  const query = () => ({ data: Vue.ref({ items: [PLAN], total: 1 }), isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })
  const { component, render } = compile(`pages/hr/${config.area}/plans/index.vue`, {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed,
    PlanTable: Stub, FilterBar: Stub,
    useRoute: () => ({ path: `/hr/${config.area}/plans`, fullPath: `/hr/${config.area}/plans?active=false`, query: { active: 'false' } }),
    useRouter: () => ({ replace: vi.fn() }), useI18n: () => ({ t }),
    useAccess: () => ({ can: (cap: string) => !cap.endsWith('.manage') || options.manage !== false }),
    useHydrated: () => hydrated, useKpiVisibility: () => ({ shown: Vue.ref(false) }),
    useHrOnboardingPlans: query, useHrOffboardingPlans: query,
    usePatchHrOnboardingPlan: () => ({ mutateAsync: patch }), usePatchHrOffboardingPlan: () => ({ mutateAsync: patch }),
    hrPlanKpiQueries: () => ({ active: {}, inactive: {} }), hrPlanKpiTiles: () => [],
    returnToQuery: (path: string) => ({ returnTo: path }),
  })
  const state = component.setup({}, { expose: () => {}, emit: () => {} })
  const captured: Record<string, Record<string, any>> = {}
  async function html() {
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...state }), render }))
    for (const name of ['SharedListPage', 'SharedListCard', 'FilterBar', 'PlanTable', 'SharedKpiStrip', 'SharedListFooter', 'SharedForbiddenState', 'SharedPageState']) app.component(name, Stub)
    for (const name of ['SharedInlineConfirm', 'USelect']) app.component(name, Vue.defineComponent({
      inheritAttrs: false,
      setup(_, { attrs }) { return () => { captured[name] = { ...attrs }; return Vue.h('div') } },
    }))
    await renderToString(app)
  }
  return { state, captured, html, patch, hydrated, t }
}

for (const config of AREAS) describe(`${config.area} plan state`, () => {
  for (const locale of ['ar', 'en'] as const) {
    it(`${locale}: labels filters as states and confirms the requested transition`, async () => {
      const p = page(config, locale)
      await p.html()
      expect(p.captured.USelect!.items).toEqual([
        { value: 'true', label: p.t(`${config.namespace}.plans.statusActive`) },
        { value: 'false', label: p.t(`${config.namespace}.plans.statusInactive`) },
        { value: 'all', label: p.t(`${config.namespace}.plans.everyState`) },
      ])
      for (const active of [false, true]) {
        p.state.askToggle({ ...PLAN, active })
        await p.html()
        const action = active ? 'deactivate' : 'activate'
        expect(p.captured.SharedInlineConfirm!.title).toBe(p.t(`${config.namespace}.plans.${action}Title`))
        expect(p.captured.SharedInlineConfirm!.description).toBe(p.t(`${config.namespace}.plans.${action}Description`))
        expect(p.captured.SharedInlineConfirm!['confirm-label']).toBe(p.t(`${config.namespace}.plans.${action}`))
        await p.captured.SharedInlineConfirm!.onConfirm()
        expect(p.patch).toHaveBeenLastCalledWith({ id: PLAN.id, patch: { active: !active } })
        expect(p.state.pendingToggle.value).toBeNull()
      }
    })

    it(`${locale}: renders state badges while retaining action labels`, async () => {
      const t = translator(config[locale])
      const props = { plans: [PLAN, { ...PLAN, id: 8, active: true }], namespace: config.namespace, canManage: true, toFor: () => '/hr/plans/7' }
      const { component, render } = compile('components/hr/lifecycle/PlanTable.vue', {
        _defineComponent: Vue.defineComponent, computed: Vue.computed,
        useI18n: () => ({ t }), useHydrated: () => Vue.ref(true),
      })
      const state = component.setup(props, { expose: () => {}, emit: vi.fn() })
      const badges: unknown[] = []
      const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...props, ...state }), render }))
      app.component('SharedDataTable', Vue.defineComponent({
        props: ['rows'], setup(table, { slots }) { return () => Vue.h('div', table.rows.map((row: unknown) => slots['active-cell']?.({ row: { original: row } }))) },
      }))
      app.component('SharedStatusBadge', Vue.defineComponent({
        inheritAttrs: false, setup(_, { attrs }) { return () => { badges.push({ label: attrs.label, tone: attrs.tone }); return Vue.h('span', String(attrs.label)) } },
      }))
      await renderToString(app)
      expect(badges).toEqual([
        { label: t(`${config.namespace}.plans.statusInactive`), tone: 'neutral' },
        { label: t(`${config.namespace}.plans.statusActive`), tone: 'success' },
      ])
      expect(state.actionsFor(PLAN)[1].label).toBe(t(`${config.namespace}.plans.activate`))
      expect(state.actionsFor({ ...PLAN, active: true })[1].label).toBe(t(`${config.namespace}.plans.deactivate`))
    })
  }

  it('retains failure feedback and gates writes on hydration and management permission', async () => {
    const patch = vi.fn(async () => { throw new Error('failed') })
    const p = page(config, 'ar', { patch })
    p.state.askToggle(PLAN)
    await p.state.confirmToggle(PLAN)
    await p.html()
    expect(p.state.pendingToggle.value).toEqual(PLAN)
    expect(p.captured.SharedInlineConfirm!.description).toBe(p.t(`${config.namespace}.form.saveError`))
    for (const options of [{ hydrated: false }, { manage: false }]) {
      const guarded = page(config, 'ar', options)
      await guarded.state.confirmToggle(PLAN)
      expect(guarded.patch).not.toHaveBeenCalled()
    }
  })
})
