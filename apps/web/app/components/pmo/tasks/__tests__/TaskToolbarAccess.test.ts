import { resolve } from 'node:path'
import * as Vue from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { LIST_VIEW_KEY } from '@liwan/ui/app/utils/listView'
import * as taskState from '../../../../composables/taskState'
import * as taskFilters from '../../../../composables/taskFilterParams'
import { useTaskProjectChoices } from '../../../../composables/useTaskProjectChoices'
import { ApiError } from '../../../../composables/useApi'
import { ProjectDetailSchema } from '@liwan/contracts'
import type { ZodType } from 'zod'

afterEach(() => vi.unstubAllGlobals())

type Request = { path: string; query?: { q?: string; offset?: number; limit?: number }; signal?: AbortSignal; schema?: ZodType }
function mountToolbar({ allowed = true, hideProjectFilter = false, scope, view = 'table', projectId = 7, respond }: {
  allowed?: boolean; hideProjectFilter?: boolean; scope?: string; view?: string; projectId?: number | null
  respond?: (request: Request) => Promise<unknown>
} = {}) {
  const requests: string[] = []
  const changes: Record<string, unknown>[] = []
  const calls: Request[] = []
  const model = Vue.ref({ closed: false, project_id: projectId ?? undefined })
  const permission = Vue.ref(allowed)
  const hydrated = Vue.ref(false)
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('useApi', () => ({ $api: (path: string, options: Omit<Request, 'path'> = {}) => {
    requests.push(path)
    const request = { path, ...options }; calls.push(request)
    return respond?.(request).then(value => options.schema ? options.schema.parse(value) : value) ?? new Promise<never>(() => {})
  } }))
  const toolbar = loadShared(resolve(import.meta.dirname, '../TaskToolbar.vue'), {
    globals: { useAccess: () => ({ can: () => permission.value }), useHydrated: () => hydrated },
    modules: {
      '@/composables/taskState': taskState, '@/composables/taskFilterParams': taskFilters,
      '@/composables/useTaskProjectChoices': { useTaskProjectChoices },
      '@/composables/useTaskColumns': { useTaskColumns: () => ({ options: [], visible: Vue.ref([]) }) },
      '@liwan/ui/app/utils/listView': { LIST_VIEW_KEY },
    },
  })
  const pass = Vue.defineComponent({ setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, [slots.default?.(), slots.content?.(), slots['content-bottom']?.()]) })
  const app = hostRenderer.createApp({ setup: () => () => Vue.h(toolbar, {
    modelValue: model.value, hideProjectFilter, scope,
    'onUpdate:modelValue': (value: typeof model.value) => { changes.push(value); model.value = value },
  }) })
  app.provide(LIST_VIEW_KEY, { view: Vue.computed(() => view), options: [], setView: () => {} })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  app.use(VueQueryPlugin, { queryClient: client })
  for (const [name, component] of Object.entries({ ...DEFAULT_STUBS, ...Object.fromEntries(
    ['UPopover', 'UInput', 'USelect', 'USelectMenu', 'SharedFilterField', 'SharedSegmentedControl', 'UDropdownMenu', 'SharedFilterChip', 'SharedFilterChoice'].map(name => [name, pass]),
  ) })) app.component(name, component)
  const root = createHostNode()
  app.mount(root)
  return { root, requests, calls, changes, permission, hydrated, model, client, close: () => { app.unmount(); client.clear() } }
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

  it('defers project options until opening filters and keeps the first filter interaction disabled until mounted', async () => {
    const toolbar = mountToolbar()
    try {
      await Vue.nextTick()
      expect(toolbar.requests.filter(path => path === '/api/v1/projects')).toEqual([])
      const button = () => findNode(toolbar.root, node => node.props['data-testid'] === 'task-filters-button')!
      expect(button().props.disabled).toBe(true)
      toolbar.hydrated.value = true
      await Vue.nextTick()
      expect(button().props.disabled).toBe(false)
      expect(findNode(toolbar.root, node => node.props.id === 'task-filter-project')).toBeDefined()
    } finally { toolbar.close() }
  })
})


function detail(name: string, id = 1001) {
  const tool = { policy: 'disabled', enabled: false, can_toggle: false }
  return ProjectDetailSchema.parse({
    id, name, status: null, progress: 0, task_count: 0, closed_task_count: 0,
    active: true, can_manage: false, manager: null, date_end: null, allowed_actions: ['read'],
    charter_state: null, phase: null, stages: [], description_html: '', privacy_visibility: 'employees',
    date_start: null, tags: [], followers_count: 0, milestone_count: null, allow_task_dependencies: false,
    completion_approval: 'none', completion_approver: null, updated_at: 'v1',
    tools: { planning: tool, governance: tool, finance: tool }, can_read_finance: false,
    objectives: [], success_criteria: '', charter: null, phase_state: null, change_control_mode: 'off',
  })
}

const settle = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await Vue.nextTick() }
const projectControl = (root: ReturnType<typeof createHostNode>) => findNode(root, node => node.props.id === 'task-filter-project')!
async function openChoices(toolbar: ReturnType<typeof mountToolbar>) {
  toolbar.hydrated.value = true
  await Vue.nextTick()
  const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
  ;(popover.props['onUpdate:open'] as (open: boolean) => void)(true)
  await settle()
}

describe('TaskToolbar bounded project choices', () => {
  it('lets users browse all 1001 projects without typing and keeps requests bounded', async () => {
    const all = Array.from({ length: 1001 }, (_, index) => ({ id: index + 1, name: `مشروع ${String(index + 1).padStart(4, '0')}` }))
    const toolbar = mountToolbar({ projectId: null, respond: async ({ query }) => all.slice(query?.offset ?? 0, (query?.offset ?? 0) + (query?.limit ?? 200)) })
    try {
      await settle()
      expect(toolbar.calls).toEqual([])
      await openChoices(toolbar)
      for (let page = 1; page < 51; page++) {
        const more = findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-more')!
        expect(more).toBeDefined()
        ;(more.props.onClick as () => void)()
        await settle()
      }
      const items = projectControl(toolbar.root).props.items as { value: string; label: string }[]
      expect(items).toHaveLength(1002)
      expect(items.at(-1)).toEqual({ value: '1001', label: 'مشروع 1001' })
      expect(findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-more')).toBeUndefined()
      expect(toolbar.calls).toHaveLength(51)
      expect(toolbar.calls[0]?.query).toMatchObject({ minimal: 1, limit: 21, offset: 0, sort: 'name' })
      expect(toolbar.calls.at(-1)?.query).toMatchObject({ limit: 21, offset: 1000 })
      ;(projectControl(toolbar.root).props['onUpdate:modelValue'] as (id: string) => void)('1001')
      await settle()
      expect(toolbar.model.value.project_id).toBe(1001)
      expect(toolbar.calls).toHaveLength(51)
      ;(projectControl(toolbar.root).props['onUpdate:modelValue'] as (id: string) => void)('all')
      expect(toolbar.model.value.project_id).toBeUndefined()
    } finally { toolbar.close() }
  })

  it('resolves a linked label without loading project choices and preserves it through an empty search', async () => {
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path }) => path.endsWith('/1001') ? detail('مشروع محدد') : [] })
    try {
      toolbar.hydrated.value = true
      await settle()
      expect(toolbar.requests).toEqual(['/api/v1/projects/1001'])
      expect(findNode(toolbar.root, node => node.props.label === 'مشروع محدد' && !!node.props.onRemove)).toBeDefined()
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('غير موجود')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      expect(toolbar.calls.at(-1)?.query?.q).toBe('غير موجود')
      expect(projectControl(toolbar.root).props.items).toEqual([{ value: '1001', label: 'مشروع محدد' }])
      const chip = findNode(toolbar.root, node => node.props.label === 'مشروع محدد' && !!node.props.onRemove)!
      ;(chip.props.onRemove as () => void)()
      expect(toolbar.model.value.project_id).toBeUndefined()
    } finally { toolbar.close() }
  })

  it('reports a failed suggestions request and retries without removing the selected filter', async () => {
    let failed = true
    const toolbar = mountToolbar({ projectId: null, respond: async () => { if (failed) throw new Error('offline'); return [] } })
    try {
      await openChoices(toolbar)
      const retry = findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-retry')!
      expect(retry).toBeDefined()
      failed = false
      ;(retry.props.onClick as () => void)()
      await settle()
      expect(findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-retry')).toBeUndefined()
      expect(projectControl(toolbar.root).props.items).toEqual([{ label: 'tasks.filters.allProjects', value: 'all' }])
    } finally { toolbar.close() }
  })

  it('cancels obsolete searches and never replaces the newer suggestions with a late answer', async () => {
    let finishOld: ((value: unknown) => void) | undefined
    const toolbar = mountToolbar({ projectId: null, respond: ({ query }) => query?.q === 'قديم'
      ? new Promise(resolve => { finishOld = resolve })
      : Promise.resolve(query?.q === 'جديد' ? [{ id: 1001, name: 'جديد' }] : []) })
    try {
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('قديم')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      const old = toolbar.calls.at(-1)!
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('جديد')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      expect(old.signal?.aborted).toBe(true)
      finishOld?.([{ id: 7, name: 'قديم' }]); await settle()
      expect(projectControl(toolbar.root).props.items).toEqual([{ value: '1001', label: 'جديد' }])
    } finally { toolbar.close() }
  })

  it('cancels and clears project suggestions when filters close, then opens at the first page', async () => {
    let finish: ((value: unknown) => void) | undefined
    const toolbar = mountToolbar({ projectId: null, respond: ({ query }) => query?.q === 'انتظار'
      ? new Promise(resolve => { finish = resolve })
      : Promise.resolve(Array.from({ length: 21 }, (_, index) => ({ id: index + 1, name: `مشروع ${index + 1}` }))) })
    try {
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('انتظار')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      const pending = toolbar.calls.at(-1)!
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      expect(pending.signal?.aborted).toBe(true)
      expect(projectControl(toolbar.root).props['search-term']).toBe('')
      finish?.([{ id: 99, name: 'متأخر' }]); await settle()
      const closedCalls = toolbar.calls.length
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      expect(toolbar.calls).toHaveLength(closedCalls)
      await openChoices(toolbar)
      expect(toolbar.calls.at(-1)?.query).toMatchObject({ q: '', offset: 0, limit: 21 })
      expect((projectControl(toolbar.root).props.items as { value: string }[]).some(item => item.value === '99')).toBe(false)
    } finally { toolbar.close() }
  })

  it('drops resolved names and aborts reads when permission disappears without changing the linked filter', async () => {
    let finish: ((value: unknown) => void) | undefined
    const toolbar = mountToolbar({ projectId: 1001, respond: ({ path }) => path.endsWith('/1001')
      ? Promise.resolve(detail('اسم خاص'))
      : new Promise(resolve => { finish = resolve }) })
    try {
      await openChoices(toolbar)
      const pending = toolbar.calls.at(-1)!
      toolbar.permission.value = false
      await settle()
      expect(pending.signal?.aborted).toBe(true)
      expect(projectControl(toolbar.root)).toBeUndefined()
      expect(findNode(toolbar.root, node => node.props.label === 'اسم خاص')).toBeUndefined()
      expect(toolbar.model.value.project_id).toBe(1001)
      finish?.([{ id: 1, name: 'اسم متأخر' }]); await settle()
      expect(findNode(toolbar.root, node => node.props.label === 'اسم متأخر')).toBeUndefined()
    } finally { toolbar.close() }
  })

  it('keeps an unreadable linked id selected and removable after a read fails', async () => {
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path }) => { if (path.endsWith('/1001')) throw new Error('not found'); return [] } })
    try {
      await openChoices(toolbar)
      expect(projectControl(toolbar.root).props['model-value']).toBe('1001')
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'tasks.filters.projectLabel' })
      const chip = findNode(toolbar.root, node => node.props.label === 'tasks.filters.projectLabel' && !!node.props.onRemove)!
      ;(chip.props.onRemove as () => void)()
      expect(toolbar.model.value.project_id).toBeUndefined()
    } finally { toolbar.close() }
  })

  it('starts a new mounted session with no old project choices even if an old response arrives late', async () => {
    let finish: ((value: unknown) => void) | undefined
    const previous = mountToolbar({ projectId: null, respond: () => new Promise(resolve => { finish = resolve }) })
    await openChoices(previous)
    previous.close()
    const next = mountToolbar({ projectId: null, respond: async () => [{ id: 2, name: 'شركة جديدة' }] })
    try {
      finish?.([{ id: 1, name: 'شركة سابقة' }]); await settle()
      expect(next.calls).toEqual([])
      await openChoices(next)
      expect(projectControl(next.root).props.items).toEqual([{ value: 'all', label: 'tasks.filters.allProjects' }, { value: '2', label: 'شركة جديدة' }])
    } finally { next.close() }
  })


  it('refreshes the name on reopening when a selected project falls outside suggestions', async () => {
    let renamed = false
    const toolbar = mountToolbar({ projectId: null, respond: async ({ path }) => path.endsWith('/1001')
      ? detail('اسم جديد')
      : renamed ? [{ id: 1, name: 'مشروع آخر' }] : [{ id: 1001, name: 'اسم قديم' }] })
    try {
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:modelValue'] as (value: string) => void)('1001')
      await settle()
      expect(toolbar.requests).toEqual(['/api/v1/projects'])
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      renamed = true
      await openChoices(toolbar)
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'اسم جديد' })
      expect(findNode(toolbar.root, node => node.props.label === 'اسم جديد' && !!node.props.onRemove)).toBeDefined()
    } finally { toolbar.close() }
  })

  it('clears a pending search immediately so a fast reopen starts with unfiltered choices', async () => {
    const toolbar = mountToolbar({ projectId: null, respond: async ({ query }) => query?.q ? [] : [{ id: 1, name: 'مشروع' }] })
    try {
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('فارغ')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      expect(projectControl(toolbar.root).props.items).toEqual([])
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      await openChoices(toolbar)
      expect(toolbar.calls.at(-1)?.query?.q).toBe('')
      expect(projectControl(toolbar.root).props.items).toEqual([{ value: 'all', label: 'tasks.filters.allProjects' }, { value: '1', label: 'مشروع' }])
    } finally { toolbar.close() }
  })


  it('drops a cached selected name when refreshed record access is refused', async () => {
    let restricted = false
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path }) => {
      if (!path.endsWith('/1001')) return []
      if (restricted) throw new ApiError(403, 'forbidden', 'forbidden')
      return detail('اسم سري سابق')
    } })
    try {
      await openChoices(toolbar)
      expect(findNode(toolbar.root, node => node.props.label === 'اسم سري سابق' && !!node.props.onRemove)).toBeDefined()
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      restricted = true
      await openChoices(toolbar)
      expect(findNode(toolbar.root, node => node.props.label === 'اسم سري سابق' && !!node.props.onRemove)).toBeUndefined()
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'tasks.filters.projectLabel' })
      expect(toolbar.model.value.project_id).toBe(1001)
      restricted = false
      const retry = findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-retry')!
      ;(retry.props.onClick as () => void)()
      await settle()
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'اسم سري سابق' })
    } finally { toolbar.close() }
  })


  it('clears the project search with the active filters and does not restore the removed selection', async () => {
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path }) => path.endsWith('/1001') ? detail('مختار') : [] })
    try {
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('بحث')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      const clear = findNode(toolbar.root, node => node.props['data-testid'] === 'task-filters-clear')!
      ;(clear.props.onClick as () => void)()
      await settle()
      expect(toolbar.model.value.project_id).toBeUndefined()
      expect(projectControl(toolbar.root).props['search-term']).toBe('')
      expect(projectControl(toolbar.root).props.items).toEqual([{ value: 'all', label: 'tasks.filters.allProjects' }])
    } finally { toolbar.close() }
  })


  it('uses a newly permitted suggestion after an older selected-record refusal', async () => {
    let restored = false
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path }) => {
      if (path.endsWith('/1001')) throw new ApiError(403, 'forbidden', 'forbidden')
      return restored ? [{ id: 1001, name: 'مشروع مسموح' }] : []
    } })
    try {
      await openChoices(toolbar)
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      restored = true
      await openChoices(toolbar)
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'مشروع مسموح' })
    } finally { toolbar.close() }
  })

  it('rereads a cached linked name when reopening after a remote rename without invalidation', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1700000000000)
    let renamed = false
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path }) => path.endsWith('/1001')
      ? detail(renamed ? 'اسم حالي' : 'اسم سابق') : [{ id: 1, name: 'صفحة أولى' }] })
    try {
      await openChoices(toolbar)
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      renamed = true
      const before = toolbar.requests.filter(path => path.endsWith('/1001')).length
      await openChoices(toolbar)
      expect(toolbar.requests.filter(path => path.endsWith('/1001')).length).toBe(before + 1)
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'اسم حالي' })
      await settle(); await settle()
      expect(toolbar.requests.filter(path => path.endsWith('/1001')).length).toBe(before + 1)
    } finally { toolbar.close(); clock.mockRestore() }
  })

  it('retains a freshly chosen search result through the native search reset without reading its detail', async () => {
    const toolbar = mountToolbar({ projectId: null, respond: async ({ path, query }) => path.endsWith('/1001')
      ? detail('اختيار') : query?.q ? [{ id: 1001, name: 'اختيار' }] : [] })
    try {
      await openChoices(toolbar)
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('اختيار')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      ;(projectControl(toolbar.root).props['onUpdate:modelValue'] as (id: string) => void)('1001')
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('')
      await settle(); await settle()
      expect(toolbar.requests.filter(path => path.endsWith('/1001'))).toEqual([])
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'اختيار' })
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('آخر')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      expect(toolbar.requests.filter(path => path.endsWith('/1001'))).toEqual([])
      toolbar.permission.value = false; await settle()
      expect(findNode(toolbar.root, node => node.props.label === 'اختيار' && !!node.props.onRemove)).toBeUndefined()
    } finally { toolbar.close() }
  })

  it('ignores a late detail answer after the linked selection changes', async () => {
    let finish: ((value: unknown) => void) | undefined
    const toolbar = mountToolbar({ projectId: 1001, respond: ({ path }) => path.endsWith('/1001')
      ? new Promise(resolve => { finish = resolve })
      : Promise.resolve(path.endsWith('/2002') ? detail('مشروع حالي', 2002) : []) })
    try {
      await openChoices(toolbar)
      const previous = toolbar.calls.find(call => call.path.endsWith('/1001'))!
      toolbar.model.value = { closed: false, project_id: 2002 }
      await settle()
      expect(previous.signal?.aborted).toBe(true)
      finish?.(detail('مشروع سابق')); await settle()
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '2002', label: 'مشروع حالي' })
      expect((projectControl(toolbar.root).props.items as { value: string }[]).some(item => item.value === '1001')).toBe(false)
      expect(toolbar.model.value.project_id).toBe(2002)
    } finally { toolbar.close() }
  })

  it.each([403, 404])('keeps a newly permitted searched selection after an old %i denial and native reset, until a newer refusal', async status => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1700000000000)
    let denied = true
    const first = Array.from({ length: 21 }, (_, index) => ({ id: index + 1, name: `مشروع ${index + 1}` }))
    const toolbar = mountToolbar({ projectId: 1001, respond: async ({ path, query }) => {
      if (path.endsWith('/1001')) {
        if (denied) throw new ApiError(status, 'forbidden', 'forbidden')
        return detail('مسموح')
      }
      return query?.q ? [{ id: 1001, name: 'مسموح' }] : first.slice(query?.offset ?? 0)
    } })
    try {
      await openChoices(toolbar)
      expect(!!findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-retry')).toBe(true)
      // A selected-record error must not prevent browsing otherwise authorized suggestions.
      expect(!!findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-more')).toBe(true)
      denied = false
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('مسموح')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      ;(projectControl(toolbar.root).props['onUpdate:modelValue'] as (id: string) => void)('1001')
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('')
      await settle(); await settle()
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'مسموح' })
      expect(!!findNode(toolbar.root, node => node.props.label === 'مسموح' && !!node.props.onRemove)).toBe(true)
      expect(findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-retry')).toBeUndefined()
      expect(!!findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-more')).toBe(true)
      const popover = findNode(toolbar.root, node => typeof node.props['onUpdate:open'] === 'function')!
      ;(popover.props['onUpdate:open'] as (value: boolean) => void)(false)
      await settle()
      denied = true
      await openChoices(toolbar)
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'tasks.filters.projectLabel' })
      expect(!!findNode(toolbar.root, node => node.props.label === 'مسموح' && !!node.props.onRemove)).toBe(false)
    } finally { toolbar.close(); clock.mockRestore() }
  })

  it.each([403, 404])('does not promote an old selected row when another page arrives after a newer %i refusal', async status => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1700000000000)
    let refuse: ((error: unknown) => void) | undefined
    const all = [{ id: 1001, name: 'اسم قديم' }, ...Array.from({ length: 40 }, (_, index) => ({ id: index + 1, name: `مشروع ${index + 1}` }))]
    const toolbar = mountToolbar({ projectId: 1001, respond: ({ path, query }) => path.endsWith('/1001')
      ? new Promise((_, reject) => { refuse = reject })
      : Promise.resolve(query?.q ? [{ id: 1001, name: 'اسم مسموح حديث' }] : all.slice(query?.offset ?? 0, (query?.offset ?? 0) + 21)) })
    try {
      await openChoices(toolbar)
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'اسم قديم' })
      refuse?.(new ApiError(status, 'forbidden', 'forbidden')); await settle()
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'tasks.filters.projectLabel' })
      const more = findNode(toolbar.root, node => node.props['data-testid'] === 'task-project-more')!
      ;(more.props.onClick as () => void)(); await settle()
      expect(toolbar.calls.filter(call => call.path === '/api/v1/projects')).toHaveLength(2)
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'tasks.filters.projectLabel' })
      expect(!!findNode(toolbar.root, node => node.props.label === 'اسم قديم' && !!node.props.onRemove)).toBe(false)
      // A later response that actually includes this project can grant its name again.
      ;(projectControl(toolbar.root).props['onUpdate:searchTerm'] as (q: string) => void)('حديث')
      await new Promise(resolve => setTimeout(resolve, 280)); await settle()
      expect(projectControl(toolbar.root).props.items).toContainEqual({ value: '1001', label: 'اسم مسموح حديث' })
    } finally { toolbar.close(); clock.mockRestore() }
  })

})
