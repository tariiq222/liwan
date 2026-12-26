import { resolve } from 'node:path'
import * as Vue from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as taskFilters from '../../../../composables/taskFilterParams'
import * as taskSort from '../../../../composables/taskSort'
import { useTaskSummary } from '../../../../composables/useTasks'

const taskRoot = resolve(import.meta.dirname, '..')
const empty = { __esModule: true, default: Vue.defineComponent({ render: () => Vue.h('div') }) }
afterEach(() => vi.unstubAllGlobals())

function mountTasks(initiallyShown = true, initiallyHydrated = true) {
  const shown = Vue.ref(initiallyShown)
  const hydrated = Vue.ref(initiallyHydrated)
  const filters = Vue.ref({ closed: false, q: 'first' })
  const requests: { query: unknown; signal: AbortSignal }[] = []
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('useApi', () => ({ $api: (_path: string, options: { query: unknown; signal: AbortSignal }) => {
    requests.push(options)
    return new Promise<never>(() => {})
  } }))
  const globals = {
    useKpiVisibility: () => ({ shown }), useHydrated: () => hydrated,
    useRoute: () => ({ path: '/tasks', fullPath: '/tasks', query: {} }),
    useRouter: () => ({ replace: () => {}, push: () => {} }),
    useAccess: () => ({ can: () => true }),
  }
  const strip = loadShared(resolve(taskRoot, 'TaskKpiStrip.vue'), {
    globals, modules: { './kpiShares': { kpiSharesApply: () => true }, '@/composables/useTasks': { useTaskSummary } },
  })
  const kpiModule = { __esModule: true, default: strip }
  const page = loadShared(resolve(taskRoot, '../../../pages/tasks.vue'), { globals, modules: {
    '@/components/pmo/tasks/TaskArchivedList.vue': empty, '@/components/pmo/tasks/TaskBoard.vue': empty,
    '@/components/pmo/tasks/TaskTable.vue': empty, '@/components/pmo/tasks/TaskToolbar.vue': empty,
    '@/components/pmo/tasks/TaskVisibleKpiStrip.vue': { __esModule: true, default: loadShared(resolve(taskRoot, 'TaskVisibleKpiStrip.vue'), { globals, modules: { './TaskKpiStrip.vue': kpiModule } }) },
    '@/composables/taskFilterParams': taskFilters, '@/composables/taskSort': taskSort,
    '@/composables/useTaskFilters': { useTaskFilters: () => filters },
    '@/utils/taskCreatePolicy': { taskCreatePresetQuery: () => ({}) },
    '@liwan/ui/app/utils/safeReturnTo': { returnToQuery: () => ({}) },
  } })
  let containerRenders = 0
  const container = Vue.defineComponent({ setup(_, { slots }) { return () => {
    containerRenders++
    return Vue.h('main', [Vue.h('a', { href: '/tasks/new' }, 'create'), slots.default?.()])
  } } })
  const pass = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
  const app = hostRenderer.createApp(page)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  app.use(VueQueryPlugin, { queryClient: client })
  for (const [name, component] of Object.entries({ SharedListPage: container, SharedListCard: pass, SharedLoadingSkeleton: empty.default, SharedErrorState: empty.default, NuxtPage: empty.default,
    SharedKpiStrip: Vue.defineComponent({ render: () => Vue.h('section', { 'data-kpi': true }) }) })) app.component(name, component)
  const root = createHostNode()
  app.mount(root)
  return { root, shown, hydrated, filters, requests, renders: () => containerRenders, close: () => { app.unmount(); client.clear() } }
}

it('toggling task KPIs leaves the enclosing slot and unrelated create link unrendered', async () => {
  const view = mountTasks()
  try {
    await Vue.nextTick()
    const renders = view.renders()
    expect(findNode(view.root, node => node.props['data-kpi'] === true)).toBeDefined()
    view.shown.value = false
    await Vue.nextTick()
    expect(findNode(view.root, node => node.props['data-kpi'] === true)).toBeUndefined()
    expect(view.renders()).toBe(renders)
    view.shown.value = true
    await Vue.nextTick()
    expect(findNode(view.root, node => node.props['data-kpi'] === true)).toBeDefined()
    expect(view.renders()).toBe(renders)
  } finally { view.close() }
})

it('hidden tasks request no summary; hiding aborts and re-show uses current filters', async () => {
  const view = mountTasks(false)
  try {
    await Vue.nextTick()
    expect(view.requests).toHaveLength(0)
    view.shown.value = true
    await Vue.nextTick()
    expect(view.requests).toHaveLength(1)
    view.shown.value = false
    await Vue.nextTick()
    expect(view.requests[0]!.signal.aborted).toBe(true)
    view.filters.value = { closed: false, q: 'latest' }
    await Vue.nextTick()
    expect(view.requests).toHaveLength(1)
    view.shown.value = true
    await Vue.nextTick()
    expect(view.requests).toHaveLength(2)
    expect(view.requests[1]!.query).toMatchObject({ q: 'latest' })
  } finally { view.close() }
})

it('initially shown task KPIs request their summary only after hydration', async () => {
  const view = mountTasks(true, false)
  try {
    await Vue.nextTick()
    expect(view.requests).toHaveLength(0)
    expect(findNode(view.root, node => node.props['data-kpi'] === true)).toBeUndefined()
    view.hydrated.value = true
    await Vue.nextTick()
    expect(view.requests).toHaveLength(1)
    expect(findNode(view.root, node => node.props['data-kpi'] === true)).toBeDefined()
  } finally { view.close() }
})
