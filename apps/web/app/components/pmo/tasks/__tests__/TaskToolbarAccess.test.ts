import { resolve } from 'node:path'
import * as Vue from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { LIST_VIEW_KEY } from '@liwan/ui/app/utils/listView'
import * as taskState from '../../../../composables/taskState'
import * as taskFilters from '../../../../composables/taskFilterParams'
import { useProjects } from '../../../../composables/useProjects'

afterEach(() => vi.unstubAllGlobals())

function mountToolbar({ allowed = true, hideProjectFilter = false, scope, view = 'table' }: {
  allowed?: boolean; hideProjectFilter?: boolean; scope?: string; view?: string
} = {}) {
  const requests: string[] = []
  const changes: Record<string, unknown>[] = []
  const permission = Vue.ref(allowed)
  const hydrated = Vue.ref(false)
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('useApi', () => ({ $api: (path: string) => {
    requests.push(path)
    return new Promise<never>(() => {})
  } }))
  const toolbar = loadShared(resolve(import.meta.dirname, '../TaskToolbar.vue'), {
    globals: { useAccess: () => ({ can: () => permission.value }), useHydrated: () => hydrated },
    modules: {
      '@/composables/taskState': taskState, '@/composables/taskFilterParams': taskFilters,
      '@/composables/useProjects': { useProjects },
      '@/composables/useTaskColumns': { useTaskColumns: () => ({ options: [], visible: Vue.ref([]) }) },
      '@liwan/ui/app/utils/listView': { LIST_VIEW_KEY },
    },
  })
  const pass = Vue.defineComponent({ setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, [slots.default?.(), slots.content?.()]) })
  const app = hostRenderer.createApp(toolbar, {
    modelValue: { closed: false, project_id: 7 }, hideProjectFilter, scope,
    'onUpdate:modelValue': (value: Record<string, unknown>) => changes.push(value),
  })
  app.provide(LIST_VIEW_KEY, { view: Vue.computed(() => view), options: [], setView: () => {} })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  app.use(VueQueryPlugin, { queryClient: client })
  for (const [name, component] of Object.entries({ ...DEFAULT_STUBS, ...Object.fromEntries(
    ['UPopover', 'UInput', 'USelect', 'SharedFilterField', 'SharedSegmentedControl', 'UDropdownMenu', 'SharedFilterChip', 'SharedFilterChoice'].map(name => [name, pass]),
  ) })) app.component(name, component)
  const root = createHostNode()
  app.mount(root)
  return { root, requests, changes, permission, hydrated, close: () => { app.unmount(); client.clear() } }
}

describe('TaskToolbar project access', () => {
  it.each([
    { allowed: false }, { hideProjectFilter: true }, { scope: 'archived' }, { view: 'timeline' },
  ])('does not request project options when unavailable: %o', async options => {
    const toolbar = mountToolbar(options)
    try {
      await Vue.nextTick()
      expect(toolbar.requests).toEqual([])
      expect(findNode(toolbar.root, node => node.props.id === 'task-filter-project')).toBeUndefined()
      expect(toolbar.changes).toEqual([])
    } finally { toolbar.close() }
  })

  it('keeps a linked project filter removable without granting project access', async () => {
    const toolbar = mountToolbar({ allowed: false })
    try {
      await Vue.nextTick()
      const chip = findNode(toolbar.root, node => node.props.label === 'tasks.filters.projectLabel' && typeof node.props.onRemove === 'function')
      expect(chip).toBeDefined()
      ;(chip!.props.onRemove as () => void)()
      expect(toolbar.changes).toEqual([{ closed: false, project_id: undefined }])
      expect(toolbar.requests).toEqual([])
    } finally { toolbar.close() }
  })

  it('loads allowed options and keeps the first filter interaction disabled until mounted', async () => {
    const toolbar = mountToolbar()
    try {
      await Vue.nextTick()
      expect(toolbar.requests).toEqual(['/api/v1/projects'])
      const button = () => findNode(toolbar.root, node => node.props['data-testid'] === 'task-filters-button')!
      expect(button().props.disabled).toBe(true)
      toolbar.hydrated.value = true
      await Vue.nextTick()
      expect(button().props.disabled).toBe(false)
      expect(findNode(toolbar.root, node => node.props.id === 'task-filter-project')).toBeDefined()
    } finally { toolbar.close() }
  })
})
