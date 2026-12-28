import { computed, createApp, effectScope, nextTick, ref } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { appManifests, withManifests } from '../../modules/manifests'
import type { AppCard, AppCardFigure, AppManifest, AppSearchApi } from '../../modules/types'
import { setBusQueryClient, useBus } from '../useBus'
import { chatAppCard } from '../../modules/chat/appCard'
import { useCoreAppCounts } from '../useCoreAppCounts'
import { appCardModels, filterAppCards, presentCategories, useAppFigures } from '../useAppCards'

const app = (id: string, order: number, appCard?: AppCard, core?: number): AppManifest => ({
  id, feature: `${id}.enabled`, routePrefixes: [`/${id}`],
  rail: [{ id, labelKey: `nav.${id}`, icon: 'i-lucide-circle', to: `/${id}`, order, ...(core ? { core } : {}) }],
  nav: [{ to: `/${id}`, labelKey: `nav.${id}`, icon: 'i-lucide-circle', shortcut: '', capability: `${id}.read` }],
  ...(appCard ? { appCard } : {}),
})
const figure = (name: string, load: AppCardFigure['load'], capability?: string): AppCardFigure => ({ labelKey: `figure.${name}`, queryKey: ['figure', name], load, select: value => value as number | null, ...(capability ? { capability } : {}) })
const manifests = [
  app('tasks', 10, { category: 'team', plan: 'included', surface: 'lav', figures: [figure('a', async () => 1), figure('b', async () => 2), figure('c', async () => 3)] }),
  app('crm', 20, { category: 'sales', plan: 'addon', surface: 'navy' }),
  app('ai', 30, { category: 'team', plan: 'included' }, 1),
  app('legacy', 40),
]
const identity = (grants: string[]) => {
  const features = manifests.flatMap(manifest => manifest.feature ? [manifest.feature] : [])
  return { id: 1, capabilities: grants, platform: { state: 'active', read_only: false, readable_features: features, writable_features: features } }
}
const all = ['tasks.read', 'crm.read', 'ai.read', 'legacy.read']
const ids = (cards: Array<{ id: string }>) => cards.map(card => card.id)

describe('appCardModels', () => {
  it('lists the applications the user may open in rail order, without the assistant on home', () => {
    withManifests(manifests, () => {
      expect(ids(appCardModels(identity(all), { assistant: false }))).toEqual(['tasks', 'crm', 'legacy'])
      expect(ids(appCardModels(identity(['crm.read']), { assistant: false }))).toEqual(['crm'])
    })
  })

  it('puts the assistant first on the all-applications page and never lists home or settings', () => {
    withManifests(manifests, () => {
      const listed = ids(appCardModels(identity(all), { assistant: true }))
      expect(listed).toEqual(['ai', 'tasks', 'crm', 'legacy'])
    })
  })

  it('carries the declared category, plan, surface and at most two figures, and pins only what the sidebar does not always show', () => {
    withManifests(manifests, () => {
      const [tasks, crm] = appCardModels(identity(all), { assistant: false })
      expect(tasks).toMatchObject({ category: 'team', plan: 'included', surface: 'lav', pinnable: true })
      expect(tasks!.figures.map(item => item.labelKey)).toEqual(['figure.a', 'figure.b'])
      expect(crm).toMatchObject({ category: 'sales', plan: 'addon', surface: 'navy', figures: [] })
    })
  })

  it('takes no pin for a core application, which the sidebar icon row always shows', () => {
    withManifests(manifests, () => {
      const cards = appCardModels(identity(all), { assistant: true })
      expect(cards.find(card => card.id === 'ai')!.pinnable).toBe(false)
      expect(cards.filter(card => card.id !== 'ai').every(card => card.pinnable)).toBe(true)
    })
  })

  it('treats an application without a card as a specialised team application on the default surface', () => {
    withManifests(manifests, () => {
      const legacy = appCardModels(identity(all), { assistant: false }).find(card => card.id === 'legacy')
      expect(legacy).toMatchObject({ category: 'team', plan: 'addon', surface: 'lav', figures: [] })
    })
  })

  it('filters by category and offers a chip only for a category somebody can see', () => {
    withManifests(manifests, () => {
      const cards = appCardModels(identity(all), { assistant: false })
      expect(ids(filterAppCards(cards, 'all'))).toEqual(['tasks', 'crm', 'legacy'])
      expect(ids(filterAppCards(cards, 'sales'))).toEqual(['crm'])
      expect(ids(filterAppCards(cards, 'team'))).toEqual(['tasks', 'legacy'])
      expect(presentCategories(cards)).toEqual(['sales', 'team'])
      expect(presentCategories(filterAppCards(cards, 'team'))).toEqual(['team'])
    })
  })
})

const cleanups: Array<() => void> = []
afterEach(() => { for (const cleanup of cleanups.splice(0)) cleanup(); vi.unstubAllGlobals() })

function mountFigures(figures: AppCardFigure[], setup: { capabilities?: string[]; hydrated?: boolean; api?: unknown } = {}) {
  vi.stubGlobal('computed', computed)
  const api = setup.api ?? vi.fn()
  vi.stubGlobal('useApi', () => ({ $api: api }))
  const me = ref<{ id: number; company: { id: number }; capabilities: string[]; platform?: { state: string; read_only: boolean; readable_features: string[]; writable_features: string[] } } | null>({ id: 7, company: { id: 3 }, capabilities: setup.capabilities ?? [] })
  vi.stubGlobal('useAccess', () => ({ can: (capability: string) => (me.value?.capabilities ?? []).includes(capability) }))
  vi.stubGlobal('useMe', () => ({ me }))
  vi.stubGlobal('useHydrated', () => ref(setup.hydrated ?? true))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const vue = createApp({ render: () => null })
  vue.use(VueQueryPlugin, { queryClient: client })
  const scope = effectScope()
  const result = vue.runWithContext(() => scope.run(() => useAppFigures(() => figures))!)
  cleanups.push(() => { scope.stop(); client.clear() })
  return { result, me, client, vue, scope }
}
async function settle() {
  for (let i = 0; i < 5; i++) await new Promise(resolve => setTimeout(resolve, 0))
  await nextTick()
}

describe('useAppFigures', () => {
  it('returns the numbers that arrived and leaves out a figure that failed, never a wrong zero', async () => {
    const { result } = mountFigures([figure('ok', async () => 4), figure('zero', async () => 0), figure('null', async () => null), figure('fail', async () => { throw new Error('boom') })])
    await settle()
    expect(result.value).toEqual([{ labelKey: 'figure.ok', value: 4 }, { labelKey: 'figure.zero', value: 0 }])
  })

  it('does not ask for a figure whose capability the caller lacks', async () => {
    const load = vi.fn(async () => 9)
    const { result } = mountFigures([figure('hidden', load, 'crm.leads.read'), figure('open', async () => 1, 'tasks.read')], { capabilities: ['tasks.read'] })
    await settle()
    expect(load).not.toHaveBeenCalled()
    expect(result.value).toEqual([{ labelKey: 'figure.open', value: 1 }])
  })

  it('asks nothing before the page is hydrated and shows nothing', async () => {
    const load = vi.fn(async () => 1)
    const { result } = mountFigures([figure('x', load)], { hydrated: false })
    await settle()
    expect(load).not.toHaveBeenCalled()
    expect(result.value).toEqual([])
  })

  it('hides the numbers of the previous user when the identity changes, until the new ones arrive', async () => {
    const { result, me } = mountFigures([figure('x', async () => 5)])
    await settle()
    expect(result.value).toHaveLength(1)
    me.value = null
    expect(result.value).toEqual([])
  })
})

describe('shared summary responses', () => {
  it('loads one response for two figures and keeps open distinct from overdue after invalidation', async () => {
    let response = { open: 8, overdue: 2 }
    const load = vi.fn(async () => response)
    const { result, client } = mountFigures([
      { labelKey: 'open', queryKey: ['summary'], load, select: data => (data as typeof response).open },
      { labelKey: 'overdue', queryKey: ['summary'], load, select: data => (data as typeof response).overdue },
    ])
    await settle()
    expect(result.value).toEqual([{ labelKey: 'open', value: 8 }, { labelKey: 'overdue', value: 2 }])
    expect(load).toHaveBeenCalledTimes(1)
    expect(client.getQueryCache().findAll({ queryKey: ['summary'] })[0]?.getObserversCount()).toBe(1)
    response = { open: 6, overdue: 1 }
    await client.invalidateQueries({ queryKey: ['summary'] })
    await settle()
    expect(result.value).toEqual([{ labelKey: 'open', value: 6 }, { labelKey: 'overdue', value: 1 }])
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('shares the whole response between a core badge and card figures', async () => {
    const load = vi.fn(async () => ({ open: 8, overdue: 2 }))
    const select = (data: unknown) => (data as { open: number }).open
    const { result, vue, scope } = mountFigures([{ labelKey: 'open', queryKey: ['shared'], load, select }], { capabilities: ['tasks.read'] })
    const badges = withManifests([{
      ...app('tasks', 1),
      coreCount: { id: 'tasks', to: '/tasks', capability: 'tasks.read', queryKey: ['shared'], load, select },
    }], () => vue.runWithContext(() => scope.run(() => useCoreAppCounts())!))
    await settle()
    expect(result.value).toEqual([{ labelKey: 'open', value: 8 }])
    expect(badges.value).toEqual({ tasks: 8 })
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('never publishes a delayed response after switching company, even when switching back', async () => {
    let finish!: (value: { open: number }) => void
    const load = vi.fn(() => new Promise<{ open: number }>(resolve => { finish = resolve }))
    const { result, me } = mountFigures([{ labelKey: 'open', queryKey: ['delayed'], load, select: data => (data as { open: number }).open }])
    await settle()
    const first = finish
    me.value = { ...me.value!, company: { id: 9 } }
    await settle()
    first({ open: 99 })
    await settle()
    expect(result.value).toEqual([])
    finish({ open: 3 })
    await settle()
    expect(result.value).toEqual([{ labelKey: 'open', value: 3 }])
    me.value = { ...me.value!, company: { id: 3 } }
    expect(result.value).toEqual([])
  })
})

it('keeps a pending summary through an identity refresh with unchanged company and user', async () => {
  let finish!: (value: number) => void
  const { result, me } = mountFigures([figure('open', () => new Promise<number>(resolve => { finish = resolve }))])
  await settle()
  me.value = { ...me.value! }
  finish(5)
  await settle()
  expect(result.value).toEqual([{ labelKey: 'figure.open', value: 5 }])
})


it('recovers all projections after a failed response is invalidated', async () => {
  const load = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ open: 5, overdue: 0 })
  const { result, client } = mountFigures([
    { labelKey: 'open', queryKey: ['recovery'], load, select: data => (data as { open: number }).open },
    { labelKey: 'overdue', queryKey: ['recovery'], load, select: data => (data as { overdue: number }).overdue },
  ])
  await settle()
  expect(result.value).toEqual([])
  expect(load).toHaveBeenCalledTimes(1)
  await client.invalidateQueries({ queryKey: ['recovery'] })
  await settle()
  expect(result.value).toEqual([{ labelKey: 'open', value: 5 }, { labelKey: 'overdue', value: 0 }])
  expect(load).toHaveBeenCalledTimes(2)
})

it('keeps an already loaded response private to its user and company', async () => {
  const load = vi.fn().mockResolvedValueOnce(6).mockImplementation(() => new Promise(() => {}))
  const { result, me } = mountFigures([figure('private', load)])
  await settle()
  expect(result.value).toEqual([{ labelKey: 'figure.private', value: 6 }])
  me.value = { ...me.value!, id: 8 }
  expect(result.value).toEqual([])
  await settle()
  me.value = { ...me.value!, company: { id: 9 } }
  expect(result.value).toEqual([])
  await settle()
  expect(load).toHaveBeenCalledTimes(3)
})

it('loads the real card and badge endpoints once per identical request, preserving every figure and filter', async () => {
  const responses: Record<string, unknown> = {
    '/api/v1/my-tasks/summary': { total: 9, open: 5, overdue: 2, done: 4 },
    '/api/v1/crm/dashboard': { agent: { due_now: 6, new_today: 3, won_this_month: { count: 1, value: 10 } }, manager: null },
    '/api/v1/meetings': { items: [], total: 7 },
    '/api/v1/meetings/resolutions': { items: [], total: 8 },
    '/api/v1/reports/projects/summary': { project_count: 6, attention_project_count: 1, overdue_task_count: null, status_counts: [], totals: [], attention: [] },
    '/api/v1/helpdesk/summary': { open: 11, unassigned: 4, mine: 7, overdue: 2 },
  }
  const api = vi.fn(async (url: string, options: { query?: Record<string, unknown>; schema: { parse: (value: unknown) => unknown } }) => {
    const response = url === '/api/v1/inbox/conversations' ? { items: [], total: options.query?.assignee === 'unassigned' ? 3 : 12 }
      : url === '/api/v1/chat/conversations' ? { items: [], total: options.query?.filter === 'channels' ? 2 : 4 }
        : responses[url]
    return options.schema.parse(response)
  }) as unknown as AppSearchApi
  const figures = appManifests.flatMap(manifest => manifest.appCard?.figures ?? [])
  const capabilities = [...new Set([...figures.flatMap(entry => entry.capability ? [entry.capability] : []), ...appManifests.flatMap(entry => entry.coreCount ? [entry.coreCount.capability] : [])])]
  const { result, me, vue, scope } = mountFigures(figures, { api, capabilities })
  const features = appManifests.flatMap(manifest => manifest.feature ? [manifest.feature] : [])
  me.value = { ...me.value!, platform: { state: 'active', read_only: false, readable_features: features, writable_features: features } }
  const badges = vue.runWithContext(() => scope.run(() => useCoreAppCounts())!)
  await vi.waitFor(() => {
    expect(Object.fromEntries(result.value.map(entry => [entry.labelKey, entry.value]))).toEqual({
      'launcher.figures.tasks.open': 5, 'launcher.figures.tasks.overdue': 2,
      'launcher.figures.crm.due': 6, 'launcher.figures.crm.today': 3,
      'launcher.figures.inbox.open': 12, 'launcher.figures.inbox.unassigned': 3,
      'launcher.figures.chat.unread': 4, 'launcher.figures.chat.channels': 2,
      'launcher.figures.meetings.upcoming': 7, 'launcher.figures.meetings.followup': 8,
      'launcher.figures.projects.count': 6, 'launcher.figures.projects.attention': 1,
      'launcher.figures.helpdesk.open': 11, 'launcher.figures.helpdesk.unassigned': 4,
    })
    expect(badges.value).toEqual({ tasks: 5, chat: 4 })
  })
  // Mounting the phone badge after the sidebar has loaded must reuse the same responses too.
  const phoneBadges = vue.runWithContext(() => scope.run(() => useCoreAppCounts())!)
  await vi.waitFor(() => expect(phoneBadges.value).toEqual(badges.value))
  expect(api).toHaveBeenCalledTimes(10)
  expect(api).toHaveBeenCalledWith('/api/v1/my-tasks/summary', expect.objectContaining({ query: { assigned: 'me' } }))
  expect(api).toHaveBeenCalledWith('/api/v1/inbox/conversations', expect.objectContaining({ query: { state: 'open', limit: 1 } }))
  expect(api).toHaveBeenCalledWith('/api/v1/inbox/conversations', expect.objectContaining({ query: { state: 'open', assignee: 'unassigned', limit: 1 } }))
  expect(api).toHaveBeenCalledWith('/api/v1/chat/conversations', expect.objectContaining({ query: { filter: 'unread', limit: 1 } }))
  expect(api).toHaveBeenCalledWith('/api/v1/chat/conversations', expect.objectContaining({ query: { filter: 'channels', limit: 1 } }))
})


it('refreshes the real chat summaries from current bus events without changing the bus', async () => {
  const api = vi.fn(async () => ({ items: [], total: 4 }))
  const { result, client } = mountFigures([...chatAppCard.figures!], { api })
  await vi.waitFor(() => expect(result.value.map(entry => entry.value)).toEqual([4, 4]))
  let socket!: { onopen?: () => void; onmessage?: (event: { data: string }) => void }
  vi.stubGlobal('useRuntimeConfig', () => ({ public: { wsUrl: '' } }))
  vi.stubGlobal('location', { protocol: 'https:', host: 'liwan.test' })
  vi.stubGlobal('$fetch', vi.fn(async () => ({ result: { websocket_worker_version: '19.0-2' } })))
  vi.stubGlobal('WebSocket', class {
    onopen?: () => void
    onmessage?: (event: { data: string }) => void
    constructor() { socket = this }
    send() {}
    close() {}
  })
  setBusQueryClient(client)
  cleanups.push(() => useBus().disconnect())
  await useBus().connect()
  socket.onopen?.()
  api.mockResolvedValue({ items: [], total: 2 })
  socket.onmessage?.({ data: JSON.stringify([{ id: 1, message: { type: 'liwan/chat', payload: { id: 3, event: 'read_updated' } } }]) })
  await settle()
  expect(api).toHaveBeenCalledTimes(4)
  expect(result.value.map(entry => entry.value)).toEqual([2, 2])
})
