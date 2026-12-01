import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { returnToQuery, safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import * as staffingKpis from '../../../utils/hrStaffingKpis'

const PAGES = [
  'pages/hr/onboarding/[runId].vue',
  'pages/hr/onboarding/plans/[planId].vue',
  'pages/hr/offboarding/[employeeId].vue',
  'pages/hr/offboarding/plans/[planId].vue',
]
const read = (path: string) => readFileSync(resolve(import.meta.dirname, '../../..', path), 'utf8')

function setupListPage(relPath: string, fullPath: string) {
  const filename = resolve(import.meta.dirname, '../../..', relPath)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const code = ts.transpileModule(compileScript(descriptor, { id: relPath, inlineTemplate: false }).content, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
  }).outputText
  const [path, search = ''] = fullPath.split('?')
  const query = Object.fromEntries(new URLSearchParams(search))
  const stubComponent = { __esModule: true, default: Vue.defineComponent({ name: 'Stub', render: () => null }) }
  const queryStub = () => ({ data: Vue.ref(undefined), isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: () => undefined })
  const mutationStub = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false) })
  const modules: Record<string, unknown> = {
    'vue': Vue,
    '@liwan/ui/app/utils/safeReturnTo': { returnToQuery, safeReturnTo },
    '@liwan/ui/app/components/shared/data/FilterBar.vue': stubComponent,
    '@/components/hr/lifecycle/RunTable.vue': stubComponent,
    '@/components/hr/lifecycle/DepartureTable.vue': stubComponent,
    '@/components/hr/lifecycle/PlanTable.vue': stubComponent,
    '@/composables/useHrOnboarding': { useHrOnboardingRuns: queryStub, useHrOnboardingPlans: queryStub },
    '@/composables/useHrOffboarding': { useHrDepartures: queryStub, useHrOffboardingPlans: queryStub },
    '@/utils/hrStaffingKpis': staffingKpis,
  }
  const globals: Record<string, unknown> = {
    ref: Vue.ref,
    computed: Vue.computed,
    useRoute: () => ({ path, fullPath, query, hash: '' }),
    useRouter: () => ({ replace: () => undefined }),
    useI18n: () => ({ t: (key: string) => key }),
    useAccess: () => ({ can: () => true }),
    useHydrated: () => Vue.ref(true),
    useKpiVisibility: () => ({ shown: Vue.ref(true) }),
    usePatchHrOnboardingPlan: mutationStub,
    usePatchHrOffboardingPlan: mutationStub,
  }
  const exports: { default?: { setup: (props: object, ctx: object) => Record<string, any> } } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)((specifier: string) => {
    if (specifier in modules) return modules[specifier]
    throw new Error(`${relPath} imports ${specifier}; declare it in modules`)
  }, exports, ...Object.values(globals))
  const scope = Vue.effectScope()
  const state = scope.run(() => exports.default!.setup({}, { expose: () => undefined, attrs: {}, slots: {}, emit: () => undefined }))!
  scope.stop()
  return state
}

describe('the lifecycle record pages back link', () => {
  it.each(PAGES)('%s reads returnTo only through safeReturnTo', (page) => {
    const source = read(page)
    expect(source).toMatch(/safeReturnTo\(route\.query\.returnTo, '\/hr\/[^']+', \['\/hr'\]\)/)
    expect(source).not.toContain("returnTo.startsWith('/')")
  })

  it.each(['//evil.example', '/\\evil.example', 'https://evil.example/hr', '/%2F/evil.example', '%2F%2Fevil.example', '/hr/%2e%2e/projects'])(
    'falls back to the default path for %s', (value) => {
      expect(safeReturnTo(value, '/hr/onboarding', ['/hr'])).toBe('/hr/onboarding')
    })

  it('keeps an HR path with its query', () => {
    expect(safeReturnTo('/hr/onboarding?state=open', '/hr/onboarding', ['/hr'])).toBe('/hr/onboarding?state=open')
  })

  it('preserves filtered list returnTo on onboarding and offboarding run/plan links', () => {
    const onboarding = setupListPage('pages/hr/onboarding.vue', '/hr/onboarding?state=open&offset=25')
    expect(onboarding.runTo({ id: 9 })).toEqual({
      path: '/hr/onboarding/9',
      query: { returnTo: '/hr/onboarding?state=open&offset=25' },
    })

    const offboarding = setupListPage('pages/hr/offboarding.vue', '/hr/offboarding?q=ali&cleared=false')
    expect(offboarding.departureTo({ employee: { id: 14 } })).toEqual({
      path: '/hr/offboarding/14',
      query: { returnTo: '/hr/offboarding?q=ali&cleared=false' },
    })

    const onboardingPlans = setupListPage('pages/hr/onboarding/plans/index.vue', '/hr/onboarding/plans?active=false')
    expect(onboardingPlans.planTo({ id: 3 })).toEqual({
      path: '/hr/onboarding/plans/3',
      query: { returnTo: '/hr/onboarding/plans?active=false' },
    })

    const offboardingPlans = setupListPage('pages/hr/offboarding/plans/index.vue', '/hr/offboarding/plans?active=all&offset=25')
    expect(offboardingPlans.planTo({ id: 4 })).toEqual({
      path: '/hr/offboarding/plans/4',
      query: { returnTo: '/hr/offboarding/plans?active=all&offset=25' },
    })
  })
})
