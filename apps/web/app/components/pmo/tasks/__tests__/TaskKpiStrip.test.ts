import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as kpiTile from '@liwan/ui/app/utils/kpiTile'
import * as kpiShares from '../kpiShares'

const file = resolve(import.meta.dirname, '../TaskKpiStrip.vue')
const projectFile = resolve(import.meta.dirname, '../../projects/ProjectKpiStrip.vue')

const SharedKpiStrip = Vue.defineComponent({ inheritAttrs: false, props: { loading: Boolean }, setup: (props, { attrs }) => () => Vue.h('section', { ...attrs, 'data-loading': String(props.loading) }) })
function errorStub(retry: (callback: () => void) => void) {
  return Vue.defineComponent({ emits: ['retry'], setup: (_, { attrs, emit }) => { retry(() => emit('retry')); return () => Vue.h('div', { ...attrs, role: 'alert' }, 'error') } })
}

async function render(path: string, modules: Record<string, unknown>, query: Record<string, unknown>, retry: (callback: () => void) => void = () => {}) {
  return renderShared(path, { params: { closed: false }, filters: {} }, {}, {
    stubs: { SharedKpiStrip, SharedErrorState: errorStub(retry) },
    modules: { ...modules, './kpiShares': { kpiSharesApply: () => true } },
    globals: { ...query },
  })
}

describe('KPI strips', () => {
  it.each([
    ['task', file, '@/composables/useTasks', 'useTaskSummary', 'task-kpi-error'],
    ['project', projectFile, '@/composables/useProjects', 'useProjectSummary', 'project-kpi-error'],
  ])('%s strip shows an error with retry instead of loading forever', async (_n, path, module, hook, testid) => {
    const refetch = vi.fn()
    let retry!: () => void
    const html = await render(path, { [module]: { [hook]: () => ({ data: Vue.ref(undefined), isError: Vue.ref(true), error: Vue.ref(new Error('x')), refetch }) } }, {}, (callback) => { retry = callback })
    expect(html).toContain(testid)
    expect(html).not.toContain('data-loading')
    retry()
    expect(refetch).toHaveBeenCalledTimes(1)
  })

  it('task strip still shows the skeleton while the query is loading', async () => {
    const html = await render(file, { '@/composables/useTasks': { useTaskSummary: () => ({ data: Vue.ref(undefined), isError: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) } }, {})
    expect(html).toContain('data-loading="true"')
    expect(html).not.toContain('task-kpi-error')
  })

  it.each([
    [{}, true],
    [{ state: ['in_progress'] }, false],
    [{ deadline: 'overdue' }, false],
  ])('reserves the selected task figure layout while its summary is pending (%j)', async (params, progress) => {
    const globals = { useKpiVisibility: () => ({ shown: Vue.ref(true) }), useRoute: () => ({ path: '/tasks' }) }
    const data = Vue.ref<{ total: number; open: number; overdue: number; done: number }>()
    const options = {
      globals,
      modules: {
        './kpiShares': kpiShares,
        '@/composables/useTasks': { useTaskSummary: () => ({ data, isError: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) },
      },
      stubs: {
        SharedKpiStrip: loadShared('KpiStrip', { globals, modules: { '../../../utils/kpiTile': kpiTile } }),
        SharedMetricTile: loadShared('MetricTile'),
        SharedErrorState: errorStub(() => {}),
        SharedProgress: loadShared('Progress'),
        UProgress: Vue.defineComponent({ props: ['modelValue'], setup: props => () => Vue.h('div', { role: 'progressbar', 'aria-valuenow': props.modelValue }) }),
      },
    }
    const html = await renderShared(file, { params }, {}, options)
    expect((html.match(/data-testid="metric-tile-skeleton"/g) ?? [])).toHaveLength(4)
    expect((html.match(/data-slot="metric-progress-skeleton"/g) ?? [])).toHaveLength(progress ? 4 : 0)
    expect(html).not.toContain('data-testid="metric-tile"')
    expect(html).not.toContain('progressbar')
    expect(html).not.toContain('app.notAvailable')

    data.value = { total: 10, open: 6, overdue: 2, done: 4 }
    const ready = await renderShared(file, { params }, {}, options)
    expect((ready.match(/data-testid="metric-tile"/g) ?? [])).toHaveLength(4)
    expect((ready.match(/role="progressbar"/g) ?? [])).toHaveLength(progress ? 4 : 0)
    expect(ready).not.toContain('metric-tile-skeleton')
    expect(ready).not.toContain('metric-progress-skeleton')

    data.value = { total: 0, open: 0, overdue: 0, done: 0 }
    const empty = await renderShared(file, { params }, {}, options)
    expect(empty).not.toContain('metric-progress')
  })
})
