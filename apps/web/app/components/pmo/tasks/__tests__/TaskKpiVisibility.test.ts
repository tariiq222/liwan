import { resolve } from 'node:path'
import * as Vue from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { renderToString } from '@vue/server-renderer'
import { afterEach, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, findNodes, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as kpiTile from '@liwan/ui/app/utils/kpiTile'
import * as taskFilters from '../../../../composables/taskFilterParams'
import * as taskSort from '../../../../composables/taskSort'
import * as kpiShares from '../kpiShares'
import { useTaskSummary } from '../../../../composables/useTasks'

const taskRoot = resolve(import.meta.dirname, '..')
const empty = { __esModule: true, default: Vue.defineComponent({ render: () => Vue.h('div') }) }
afterEach(() => vi.unstubAllGlobals())

function mountTasks(initiallyShown = true, initiallyHydrated = true, ssr = false, storedSearch?: string) {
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
    useKpiVisibility: () => ({ shown }), useHydrated: () => {
      if (storedSearch === undefined) return hydrated
      const local = Vue.ref(false)
      Vue.onMounted(() => { local.value = true })
      return local
    },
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
    '@/components/pmo/tasks/TaskVisibleKpiStrip.vue': { __esModule: true, default: loadShared(resolve(taskRoot, 'TaskVisibleKpiStrip.vue'), { globals, modules: { './TaskKpiStrip.vue': kpiModule, './kpiShares': kpiShares } }) },
    '@/composables/taskFilterParams': taskFilters, '@/composables/taskSort': taskSort,
    '@/composables/useTaskFilters': { useTaskFilters: () => {
      if (storedSearch !== undefined) Vue.onMounted(() => { filters.value = { closed: false, q: storedSearch } })
      return filters
    } },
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
  for (const [name, component] of Object.entries({ ...DEFAULT_STUBS, SharedListPage: container, SharedListCard: pass, SharedLoadingSkeleton: empty.default, SharedErrorState: empty.default, NuxtPage: empty.default,
    SharedKpiStrip: loadShared('KpiStrip', { globals, modules: { '../../../utils/kpiTile': kpiTile } }), SharedMetricTile: loadShared('MetricTile', { globals }) })) app.component(name, component)
  const root = createHostNode()
  if (!ssr) app.mount(root)
  return { root, shown, hydrated, filters, requests, ssrHtml: () => renderToString(app), renders: () => containerRenders, close: () => { if (!ssr) app.unmount(); client.clear() } }
}

it('toggling task KPIs leaves the enclosing slot and unrelated create link unrendered', async () => {
  const view = mountTasks()
  try {
    await Vue.nextTick()
    const renders = view.renders()
    expect(findNode(view.root, node => node.props['data-slot'] === 'kpi-strip')).toBeDefined()
    view.shown.value = false
    await Vue.nextTick()
    expect(findNode(view.root, node => node.props['data-slot'] === 'kpi-strip')).toBeUndefined()
    expect(view.renders()).toBe(renders)
    view.shown.value = true
    await Vue.nextTick()
    expect(findNode(view.root, node => node.props['data-slot'] === 'kpi-strip')).toBeDefined()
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

it('reserves all four shown KPI tiles before hydration without querying default filters', async () => {
  const view = mountTasks(true, false)
  try {
    await Vue.nextTick()
    expect(view.requests).toHaveLength(0)
    expect(findNode(view.root, node => node.props['data-slot'] === 'kpi-strip')).toBeDefined()
    expect(findNodes(view.root, node => node.props['data-testid'] === 'metric-tile-skeleton')).toHaveLength(4)
    expect(findNodes(view.root, node => node.props['data-slot'] === 'metric-progress-skeleton')).toHaveLength(4)
    expect(findNodes(view.root, node => node.props['data-testid'] === 'metric-tile')).toHaveLength(0)
    view.filters.value = { closed: false, q: 'stored filter' }
    view.hydrated.value = true
    await Vue.nextTick()
    expect(view.requests).toHaveLength(1)
    expect(view.requests[0]!.query).toMatchObject({ q: 'stored filter' })
    expect(findNode(view.root, node => node.props['data-slot'] === 'kpi-strip')).toBeDefined()
  } finally { view.close() }
})

it.each([true, false])('SSR respects the KPI visibility preference (%s) without summary requests', async shown => {
  const view = mountTasks(shown, false, true)
  try {
    const html = await view.ssrHtml()
    expect(html.includes('data-slot="kpi-strip"')).toBe(shown)
    expect((html.match(/data-testid="metric-tile-skeleton"/g) ?? [])).toHaveLength(shown ? 4 : 0)
    expect((html.match(/data-slot="metric-progress-skeleton"/g) ?? [])).toHaveLength(shown ? 4 : 0)
    expect(view.requests).toEqual([])
  } finally { view.close() }
})

it('waits for parent-mounted stored filters before the child summary starts', async () => {
  const view = mountTasks(true, false, false, 'restored from browser')
  try {
    await Vue.nextTick()
    expect(view.requests).toHaveLength(1)
    expect(view.requests[0]!.query).toMatchObject({ q: 'restored from browser' })
  } finally { view.close() }
})
