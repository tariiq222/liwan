import { resolve } from 'node:path'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import type { PersonRef } from '@liwan/contracts'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as params from '../../../composables/customers/customerListParams'
import * as people from '../../../composables/usePeople'
import * as ownerName from '../../../composables/customers/useCustomerOwnerName'
import { ApiError } from '../../../composables/useApi'

const cleanups: (() => void)[] = []
afterEach(() => { cleanups.splice(0).forEach(cleanup => cleanup()); vi.unstubAllGlobals() })
function deferred<T>() { let resolve!: (value: T) => void; let reject!: (error: Error) => void; const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail }); return { promise, resolve, reject } }
const person = (id: number, name: string): PersonRef => ({ id, name, user_id: id })
const firstPage = Array.from({ length: 50 }, (_, index) => person(index + 1, `Person ${index + 1}`))
const slots = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', Object.values(slots).flatMap(slot => slot?.())) })
const select = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'items', 'searchTerm'],
  emits: ['update:searchTerm'],
  setup: (props, { emit }) => () => Vue.h('output', { 'data-testid': 'owner-label', 'data-search': props.searchTerm, onSearch: (value: string) => emit('update:searchTerm', value) }, (props.items as { value: number; label: string }[]).find(item => item.value === props.modelValue)?.label ?? ''),
})

async function mount(owner: string | undefined, exact: (id: number) => Promise<PersonRef[]>, known: { user_id: number; name: string }[] = []) {
  const me = Vue.ref({ id: 7, company: { id: 1 }, access_policy_version: 1, capabilities: ['customers.read'], platform: { policy_revision: 1 } })
  const filter = Vue.ref<Record<string, string>>({ ...(owner === undefined ? {} : { owner_id: owner }) })
  const data = Vue.ref({ items: known.map((owner, id) => ({ id, owner })), total: known.length })
  const $api = vi.fn(async (_path: string, options: { query: { user_id?: number } }) => options.query.user_id ? exact(options.query.user_id) : firstPage)
  vi.stubGlobal('useApi', () => ({ $api })); vi.stubGlobal('useMe', () => ({ me })); vi.stubGlobal('computed', Vue.computed); vi.stubGlobal('ref', Vue.ref)
  const modules: Record<string, unknown> = {
    '@/composables/customers/customerListParams': params,
    '@/composables/customers/useCustomerOwnerName': ownerName,
    '@/composables/customers/useCustomers': { useCustomers: () => ({ data, error: Vue.ref(null), isPlaceholderData: Vue.ref(false), isPending: Vue.ref(false), isFetching: Vue.ref(false) }) },
    '@/composables/useRouteListFilters': {
      useRouteListFilters: () => ({ filterQuery: filter, search: Vue.ref(''), hydrated: Vue.ref(true), update: vi.fn() }),
      useLastPageClamp: () => {}, listLocation: () => '/customers', safeListReturnTo: () => '/customers',
    },
    './CustomerTable.vue': { __esModule: true, default: Vue.defineComponent({ render: () => null }) },
  }
  const options = { modules, globals: { useAccess: () => ({ can: () => true }) } }
  const directory = loadShared(resolve(import.meta.dirname, '../CustomerDirectory.vue'), options)
  const picker = loadShared(resolve(import.meta.dirname, '../../shared/form/PersonPicker.vue'), { modules: { '@/composables/usePeople': people, '@liwan/ui/app/utils/plainSelect': { plainSelectUi: {} } } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const app = hostRenderer.createApp(directory)
  app.use(VueQueryPlugin, { queryClient: client })
  for (const name of ['SharedListCard', 'SharedFilterBar', 'SharedEmptyState', 'SharedSegmentedControl', 'SharedForbiddenState', 'SharedPageState', 'SharedListFooter', 'USwitch', 'UInput', 'UButton']) app.component(name, slots)
  app.component('SharedPersonPicker', picker); app.component('USelectMenu', select)
  const root = createHostNode(); app.mount(root)
  cleanups.push(() => { app.unmount(); client.clear() })
  const pickerNode = () => findNode(root, node => node.props['data-testid'] === 'owner-label')
  const label = () => pickerNode()?.text
  return { me, filter, $api, label, client, pickerNode }
}

describe('customer directory selected owner', () => {
  it('resolves a refreshed owner beyond the first 50 people even when there are no customers', async () => {
    const view = await mount('70', async id => id === 70 ? [person(70, 'Selected owner')] : [])
    await expect.poll(view.label).toBe('Selected owner')
    expect(view.$api).toHaveBeenCalledWith('/api/v1/people', expect.objectContaining({ query: { user_id: 70 } }))
    expect(view.filter.value).toEqual({ owner_id: '70' })
  })

  it('uses a known customer row without an exact lookup', async () => {
    const view = await mount('70', async () => { throw new Error('unnecessary exact lookup') }, [{ user_id: 70, name: 'Known owner' }])
    await expect.poll(view.label).toBe('Known owner')
    expect(view.$api.mock.calls.some(([, options]) => options.query.user_id !== undefined)).toBe(false)
  })

  it('keeps an in-progress picker search when the selected name finishes resolving', async () => {
    const result = deferred<PersonRef[]>()
    const view = await mount('70', async () => result.promise)
    const search = view.pickerNode()?.props.onSearch as (value: string) => void
    search('new search'); await Vue.nextTick()
    expect(view.pickerNode()?.props['data-search']).toBe('new search')
    result.resolve([person(70, 'Selected owner')])
    await expect.poll(view.label).toBe('Selected owner')
    expect(view.pickerNode()?.props['data-search']).toBe('new search')
  })

  it('preserves the picker and search during an ordinary refetch of the same visible owner', async () => {
    const result = deferred<PersonRef[]>()
    let first = true
    const view = await mount('70', async () => { if (first) { first = false; return [person(70, 'Selected owner')] }; return result.promise })
    await expect.poll(view.label).toBe('Selected owner')
    const picker = view.pickerNode()
    const search = picker?.props.onSearch as (value: string) => void
    search('keep this search'); await Vue.nextTick()
    const refetch = view.client.refetchQueries({ queryKey: ['customers', 'owner-name'] })
    await expect.poll(() => view.$api.mock.calls.filter(([, options]) => options.query.user_id === 70).length).toBe(2)
    expect(view.pickerNode()).toBe(picker)
    expect(view.label()).toBe('Selected owner')
    expect(view.pickerNode()?.props['data-search']).toBe('keep this search')
    result.resolve([person(70, 'Selected owner')]); await refetch; await Vue.nextTick()
    expect(view.pickerNode()).toBe(picker)
    expect(view.pickerNode()?.props['data-search']).toBe('keep this search')
  })

  it.each(['excluded', 'denied'] as const)('forgets a previously resolved owner when a refetch is %s', async (outcome) => {
    const result = deferred<PersonRef[]>()
    let first = true
    const view = await mount('70', async () => { if (first) { first = false; return [person(70, 'Selected owner')] }; return result.promise })
    await expect.poll(view.label).toBe('Selected owner')
    const refetch = view.client.refetchQueries({ queryKey: ['customers', 'owner-name'] })
    if (outcome === 'excluded') result.resolve([])
    else result.reject(new ApiError(403, 'forbidden', 'Forbidden'))
    await refetch
    await expect.poll(view.label).toBe('#70')
  })

  it.each([undefined, 'none'])('does not resolve an owner for the %s filter', async (owner) => {
    const view = await mount(owner, async () => { throw new Error('no selected user') })
    await expect.poll(() => view.$api.mock.calls.length).toBe(1)
    expect(view.$api.mock.calls.some(([, options]) => options.query.user_id !== undefined)).toBe(false)
  })

  it('does not show a delayed response for a previously selected owner', async () => {
    const old = deferred<PersonRef[]>()
    const view = await mount('70', async id => id === 70 ? old.promise : [person(71, 'Next owner')])
    await expect.poll(() => view.$api.mock.calls.some(([, options]) => options.query.user_id === 70)).toBe(true)
    view.filter.value = { owner_id: '71', page: '2' }
    await expect.poll(view.label).toBe('Next owner')
    old.resolve([person(70, 'Old owner')]); await Vue.nextTick(); await Promise.resolve()
    expect(view.label()).toBe('Next owner')
    expect(view.filter.value).toEqual({ owner_id: '71', page: '2' })
  })

  it('does not reuse a cached previous name when a selected user is no longer visible', async () => {
    let visible = true
    const view = await mount('70', async id => visible ? [person(id, `Owner ${id}`)] : [])
    await expect.poll(view.label).toBe('Owner 70')
    view.filter.value = { owner_id: '71' }
    await expect.poll(view.label).toBe('Owner 71')
    visible = false; view.filter.value = { owner_id: '70' }
    await expect.poll(view.label).toBe('#70')
    await expect.poll(() => view.$api.mock.calls.filter(([, options]) => options.query.user_id === 70).length).toBe(2)
    expect(view.label()).toBe('#70')
  })

  it('does not expose an earlier cached selection while its new visibility check is pending', async () => {
    const result = deferred<PersonRef[]>()
    let revisiting = false
    const view = await mount('70', async id => revisiting ? result.promise : [person(id, `Owner ${id}`)])
    await expect.poll(view.label).toBe('Owner 70')
    const oldKey = view.client.getQueryCache().find({ queryKey: ['customers', 'owner-name'], exact: false })!.queryKey
    view.filter.value = { owner_id: '71' }
    await expect.poll(view.label).toBe('Owner 71')
    // An inactive cache may still exist when navigation revisits its selection.
    view.client.setQueryData(oldKey, [person(70, 'Cached owner 70')])
    revisiting = true; view.filter.value = { owner_id: '70' }
    await expect.poll(() => view.$api.mock.calls.filter(([, options]) => options.query.user_id === 70).length).toBe(2)
    expect(view.label()).toBe('#70')
    result.resolve([])
    await expect.poll(() => view.client.isFetching({ queryKey: ['customers', 'owner-name'] })).toBe(0)
    expect(view.label()).toBe('#70')
  })

  it.each(['company', 'policy', 'capabilities', 'platform'] as const)('drops the resolved name when the %s changes and the user is excluded', async (change) => {
    let visible = true
    const view = await mount('70', async () => visible ? [person(70, 'Previous context owner')] : [])
    await expect.poll(view.label).toBe('Previous context owner')
    visible = false
    const changes = { company: { company: { id: 2 } }, policy: { access_policy_version: 2 }, capabilities: { capabilities: ['customers.read', 'access.users.read'] }, platform: { platform: { policy_revision: 2 } } }
    view.me.value = { ...view.me.value, ...changes[change] }
    await expect.poll(view.label).toBe('#70')
    await expect.poll(() => view.$api.mock.calls.filter(([, options]) => options.query.user_id === 70).length).toBe(2)
    expect(view.label()).toBe('#70')
  })

  it('hides the old name immediately while a changed company lookup is still pending', async () => {
    const next = deferred<PersonRef[]>()
    let first = true
    const view = await mount('70', async () => { if (first) { first = false; return [person(70, 'Old company owner')] }; return next.promise })
    await expect.poll(view.label).toBe('Old company owner')
    view.me.value = { ...view.me.value, company: { id: 2 } }
    await expect.poll(view.label).toBe('#70')
    next.resolve([])
    await Vue.nextTick(); await Promise.resolve()
    expect(view.label()).toBe('#70')
  })
})
