import * as documentNavigation from '../../lib/documentNavigation'
import * as editorContext from '../../utils/meetingEditorContext'
import { useMeetingFormFeedback } from '../../composables/useMeetingFormFeedback'
import * as recordNavigation from './helpers/recordNavigation'
import * as hrNavigation from '../../utils/hrReturnTo'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { refDebounced } from '@vueuse/core'
import { createHooks } from 'hookable'
import * as Vue from 'vue'
import { createMemoryHistory, createRouter, type RouteLocationRaw, type Router } from 'vue-router'
import { describe, expect, it } from 'vitest'
import { adminListQuery, adminPathWithQuery } from '../../composables/adminSettingsPaths'
import { parsePositiveId } from '../../utils/routeParams'
import { parseFinanceKind } from '../../utils/projectFinance'
import { governanceFilters, governanceMatrixFilters } from '../../composables/projectGovernanceKeys'
import { useGovernanceListPage } from '../../components/pmo/projects/governance/listPage'

const webRoot = resolve(import.meta.dirname, '../../../')

const emptyQuery = () => ({
  data: Vue.ref(undefined), isLoading: Vue.ref(false), isFetching: Vue.ref(false), isPending: Vue.ref(false),
  error: Vue.ref(null), refetch: () => undefined, mutateAsync: async () => ({}), mutate: () => undefined,
  fetchNextPage: () => undefined, hasNextPage: Vue.ref(false), isFetchingNextPage: Vue.ref(false),
  isFetchNextPageError: Vue.ref(false), isError: Vue.ref(false), items: Vue.ref([]),
})

// Each page is evaluated as its real <script setup> against a real vue-router,
// so the back target is proven by resolving it, not read off the source.
function loadSetupState(rel: string, router: Router) {
  const hooks = createHooks()
  const file = resolve(webRoot, rel)
  const source = readFileSync(file, 'utf8').replace('if (import.meta.server) await settleServerQueries(queryClient)', '')
  const descriptor = parse(source, { filename: file }).descriptor
  const compiled = compileScript(descriptor, { id: 'record-back-targets', inlineTemplate: false }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const js = ts.transpileModule(compiled, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  const bindings: Record<string, unknown> = { ...editorContext, useMeetingFormFeedback,
    ...recordNavigation, ...documentNavigation,
    ...hrNavigation,
    _defineComponent: Vue.defineComponent,
    computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, shallowRef: Vue.shallowRef, reactive: Vue.reactive,
    inject: () => false, nextTick: Vue.nextTick, refDebounced,
    onMounted: () => undefined, onBeforeUnmount: () => undefined, onScopeDispose: Vue.onScopeDispose,
    useRoute: () => router.currentRoute.value, useRouter: () => router,
    useNuxtApp: () => ({ hook: hooks.hook.bind(hooks) }),
    useI18n: () => ({ t: (k: string) => k, locale: Vue.ref('ar'), localeProperties: Vue.ref({ dir: 'rtl' }) }),
    useHrEmployeeDeparture: emptyQuery, useHrSettlement: emptyQuery, useHrEosEstimate: emptyQuery, useSaveHrSettlement: emptyQuery, useConfirmHrSettlement: emptyQuery,
    usePayrollConflict: () => ({ failure: Vue.ref(null), conflict: Vue.ref(false), reloading: Vue.ref(false), reloadFailure: Vue.ref(null), reload: () => undefined }),
    useHydrated: () => Vue.ref(true),
    useAccess: () => ({ can: () => true }),
    useMe: () => ({ me: Vue.ref({ capabilities: [] }) }),
    useToast: () => ({ add: () => undefined }),
    useSsrQuerySeed: () => undefined,
    usePageHeader: () => undefined,
    navigateTo: () => Promise.resolve(),
    defineOptions: () => undefined,
    ApiError: class ApiError extends Error { status = 0 },
    // Real helpers, not stubs: these decide the ids the target is built from.
    parsePositiveId, parseFinanceKind, adminListQuery, adminPathWithQuery,
    financeWriteAllowed: () => true,
    shouldKeepFinanceFormMounted: () => false,
    governanceFilters, governanceMatrixFilters, useGovernanceListPage,
    useQueryClient: () => ({}),
    useProjectRegister: () => ({ ...emptyQuery(), data: Vue.ref({ items: [], total: 1, can_manage: true }) }),
    useProjectStakeholders: () => ({ ...emptyQuery(), data: Vue.ref({ items: [], total: 1, can_manage: true }) }),
    useGovernanceTaskPage: () => ({ ...emptyQuery(), data: Vue.ref({ items: [], total: 1 }) }),
    useProjectRaci: () => ({ ...emptyQuery(), data: Vue.ref({ items: [], total: 1, can_manage: true }) }),
    createMeetingMinutesForm: () => ({}),
  }
  // Imported child components and data composables were stripped with the
  // imports but are still named in the compiled output. Supply a stub for each
  // name the evaluation actually asks for rather than listing them by hand;
  // none of them feeds the back target, which comes from the router alone.
  for (let attempt = 0; attempt < 60; attempt += 1) {
    try {
      const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
      return component.setup!({}, { expose: () => {}, attrs: {}, slots: {}, emit: () => {} }) as Record<string, unknown>
    }
    catch (error) {
      const message = error instanceof Error ? error.message : ''
      const undefinedName = error instanceof ReferenceError ? /(\w+) is not defined/.exec(message)?.[1] : undefined
      if (undefinedName && !(undefinedName in bindings)) { bindings[undefinedName] = {}; continue }
      const notCallable = error instanceof TypeError ? /(\w+) is not a function/.exec(message)?.[1] : undefined
      if (notCallable && typeof bindings[notCallable] !== 'function') { bindings[notCallable] = emptyQuery; continue }
      throw error
    }
  }
  throw new Error(`${rel}: too many undefined bindings`)
}

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/meetings', component: { template: '<div/>' } },
      { path: '/meetings/new', component: { template: '<div/>' } },
      { path: '/meetings/:id/edit', component: { template: '<div/>' } },
      { path: '/meetings/:id/resolutions/new', component: { template: '<div/>' } },
      { path: '/meetings/series/:id/edit', component: { template: '<div/>' } },
      { path: '/hr/employees/:employeeId/edit', component: { template: '<div/>' } },
      { path: '/documents/new', component: { template: '<div/>' } },
      { path: '/documents/:documentId/edit', component: { template: '<div/>' } },
      { path: '/hr/departments/:departmentId/edit', component: { template: '<div/>' } },
      { path: '/settings/team/roles/:roleId/edit', component: { template: '<div/>' } },
      { path: '/projects/:id/register/new', component: { template: '<div/>' } },
      { path: '/projects/:id/register/:registerId', component: { template: '<div/>' } },
      { path: '/projects/:id/register/:registerId/edit', component: { template: '<div/>' } },
      { path: '/projects/:id/finance/new', component: { template: '<div/>' } },
      { path: '/projects/:id/finance/:entryId', component: { template: '<div/>' } },
      { path: '/projects/:id/finance/:entryId/edit', component: { template: '<div/>' } },
      { path: '/projects/:id/milestones/:milestoneId/edit', component: { template: '<div/>' } },
      { path: '/projects/:id/milestones/:milestoneId', component: { template: '<div/>' } },
      { path: '/projects/:id/stakeholders', component: { template: '<div/>' } },
      { path: '/notification-digests/:id', component: { template: '<div/>' } },
      { path: '/:rest(.*)', component: { template: '<div/>' } },
    ],
  })
}

async function backTargetOf(url: string, page: string) {
  const router = makeRouter()
  await router.push(url)
  await router.isReady()
  const state = loadSetupState(page, router)
  return router.resolve(Vue.unref(state.backTo as Vue.Ref<RouteLocationRaw>))
}

// Every URL carries a hostile referrer and the filter q=عقد, so each case also
// proves the referrer cannot redirect the control and the filter survives.
const REFERRER = 'returnTo=%2Fsettings%2Fusers'
const FILTER = 'q=%D8%B9%D9%82%D8%AF'
const withState = (path: string) => `${path}?${REFERRER}&${FILTER}`

// [what it is, url, page, expected back path]
const CREATES: [string, string, string][] = [
  [withState('/meetings/new'), 'app/pages/meetings/new.vue', '/meetings'],
  [withState('/meetings/7/resolutions/new'), 'app/pages/meetings/[id]/resolutions/new.vue', '/meetings/7'],
  [withState('/documents/new'), 'app/pages/documents/new.vue', '/documents'],
  [withState('/projects/7/register/new'), 'app/pages/projects/[id]/register/new.vue', '/projects/7/register'],
]

const EDITS: [string, string, string][] = [
  [withState('/meetings/7/edit'), 'app/pages/meetings/[id]/edit.vue', '/meetings/7'],
  [withState('/meetings/series/12/edit'), 'app/pages/meetings/series/[id]/edit.vue', '/meetings/series/12'],
  [withState('/hr/employees/12/edit'), 'app/pages/hr/employees/[employeeId]/edit.vue', '/hr/employees/12'],
  [withState('/hr/departments/4/edit'), 'app/pages/hr/departments/[departmentId]/edit.vue', '/hr/departments/4'],
  [withState('/documents/9/edit'), 'app/pages/documents/[documentId]/edit.vue', '/documents/9'],
  [withState('/settings/team/roles/6/edit'), 'app/pages/settings/team/roles/[roleId]/edit.vue', '/settings/team/roles/6'],
  [withState('/projects/7/register/3/edit'), 'app/pages/projects/[id]/register/[registerId]/edit.vue', '/projects/7/register/3'],
  [withState('/projects/7/finance/5/edit'), 'app/pages/projects/[id]/finance/[entryId]/edit.vue', '/projects/7/finance/5'],
  [withState('/projects/7/milestones/8/edit'), 'app/pages/projects/[id]/milestones/[milestoneId]/edit.vue', '/projects/7/milestones/8'],
]

const RECORDS: [string, string, string][] = [
  [withState('/hr/employees/12'), 'app/pages/hr/employees/[employeeId].vue', '/hr'],
  [withState('/projects/7/register/3'), 'app/pages/projects/[id]/register/[registerId].vue', '/projects/7/register'],
  [withState('/projects/7/milestones/8'), 'app/pages/projects/[id]/milestones/[milestoneId].vue', '/projects/7/milestones'],
  [withState('/notification-digests/5'), 'app/pages/notification-digests/[id].vue', '/notifications'],
]

function expectTarget(label: string, cases: [string, string, string][]) {
  for (const [url, page, expected] of cases) {
    it(`${label}: ${url.split('?')[0]} to ${expected}`, async () => {
      const back = await backTargetOf(url, page)
      expect(back.path, page).toBe(expected)
      expect(back.query.q, `${page}: the filter the list was showing must survive`).toBe('عقد')
      expect(back.query.returnTo, `${page}: a referrer must not ride onto the destination`).toBeUndefined()
    })
  }
}

describe('a create form returns to the list it adds to', () => {
  expectTarget('create', CREATES)
})

describe('an edit form returns to the record it edits, not past it to the list', () => {
  expectTarget('edit', EDITS)

})

describe('a record returns to the list it belongs to', () => {
  expectTarget('record', RECORDS)

})

// Finance creation kind is a form value; it must not replace the originating ledger filter.
describe('finance navigation keeps normalized list context through forms', () => {
  it('record -> edit -> record -> ledger keeps search, expense filter and offset', async () => {
    const router = makeRouter()
    const origin = '/projects/7/finance?q=عقد&kind=expense&offset=50#ledger'
    await router.push({ path: '/projects/7/finance/5', query: { returnTo: origin } })
    await router.isReady()
    const scope = Vue.effectScope()
    try {
      let record = scope.run(() => loadSetupState('app/pages/projects/[id]/finance/[entryId].vue', router))!
      await router.push(Vue.unref(record.editTo as Vue.Ref<RouteLocationRaw>))
      expect(router.currentRoute.value.path).toBe('/projects/7/finance/5/edit')
      const edit = scope.run(() => loadSetupState('app/pages/projects/[id]/finance/[entryId]/edit.vue', router))!
      await router.push(Vue.unref(edit.backTo as Vue.Ref<RouteLocationRaw>))
      expect(router.currentRoute.value.path).toBe('/projects/7/finance/5')
      record = scope.run(() => loadSetupState('app/pages/projects/[id]/finance/[entryId].vue', router))!
      await router.push(Vue.unref(record.backTo as Vue.Ref<RouteLocationRaw>))
      expect(router.currentRoute.value.query).toEqual({ q: 'عقد', kind: 'expense', offset: '50' })
      expect(router.currentRoute.value.hash).toBe('#ledger')
    } finally { scope.stop() }
  })
  it('a new budget returns to the expense ledger with its original search and offset', async () => {
    const router = makeRouter()
    await router.push({ path: '/projects/7/finance/new', query: { kind: 'budget', returnTo: '/projects/7/finance?q=عقد&kind=expense&offset=50' } })
    await router.isReady()
    const scope = Vue.effectScope()
    try {
      const form = scope.run(() => loadSetupState('app/pages/projects/[id]/finance/new.vue', router))!
      expect(Vue.unref(form.defaultKind as Vue.Ref<string>)).toBe('budget')
      await router.push(Vue.unref(form.backTo as Vue.Ref<RouteLocationRaw>))
      expect(router.currentRoute.value.query).toEqual({ q: 'عقد', kind: 'expense', offset: '50' })
    } finally { scope.stop() }
  })
})

describe('governance offset pages stay on a real page', () => {
  it.each(['register', 'stakeholders'])('%s clamps an offset past the last page back onto it', async section => {
    const router = makeRouter()
    await router.push(`/projects/7/${section}?offset=50`)
    await router.isReady()
    const scope = Vue.effectScope()
    try {
      scope.run(() => loadSetupState(`app/pages/projects/[id]/${section}.vue`, router))
      await new Promise(resolve => setTimeout(resolve, 0))
      expect(router.currentRoute.value.query.offset).toBeUndefined()
    } finally { scope.stop() }
  })
  it('RACI independently keeps both current task and stakeholder pages', async () => {
    const router = makeRouter()
    await router.push('/projects/7/raci?task_page=1&stakeholder_page=1')
    await router.isReady()
    const scope = Vue.effectScope()
    try {
      const state = scope.run(() => loadSetupState('app/pages/projects/[id]/raci.vue', router))!
      expect(Vue.unref(state.taskPageNumber as Vue.Ref<number>)).toBe(2)
      expect(Vue.unref(state.taskPages as Vue.Ref<number>)).toBe(2)
      expect(Vue.unref(state.stakeholderPageNumber as Vue.Ref<number>)).toBe(2)
      expect(Vue.unref(state.stakeholderPages as Vue.Ref<number>)).toBe(2)
    } finally { scope.stop() }
  })
})
