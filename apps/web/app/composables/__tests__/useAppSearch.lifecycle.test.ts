import { afterEach, describe, expect, it, vi } from 'vitest'
import { QueryClient } from '@tanstack/vue-query'
import { createApp, effectScope, nextTick, ref, type EffectScope } from 'vue'
import { withManifests } from '../../modules/manifests'
import type { AppManifest, AppSearchPage, AppSearchProvider } from '../../modules/types'
import { useAppSearch } from '../useAppSearch'

const disposals: Array<() => void> = []
afterEach(() => { disposals.splice(0).forEach(dispose => dispose()) })

function manifests(count: number, search: AppSearchProvider['search'] = async () => ({ rows: [] })): AppManifest[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `sample${index}`, feature: `sample${index}.enabled`, routePrefixes: [`/sample${index}`], rail: [], nav: [],
    search: [{
      id: `sample${index}`, capability: `sample${index}.records.read`, labelKey: `sample${index}.title`, icon: 'i-lucide-search',
      serverSearch: true, queryKey: term => ['search', `sample${index}`, term], search,
    }],
  }))
}
function setup(providers: AppManifest[], initial = { gate: false, term: '' }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  const app = createApp({ render: () => null })
  app.provide('VUE_QUERY_CLIENT', client)
  const scope: EffectScope = effectScope()
  disposals.push(() => { scope.stop(); client.clear() })
  const gate = ref(initial.gate), term = ref(initial.term), debounced = ref(initial.term), allowed = ref(true)
  const api = vi.fn()
  const selectedProvider = ref<string>()
  const sections = withManifests(providers, () => app.runWithContext(() => scope.run(() => useAppSearch({
    term, debounced, gate, provider: selectedProvider, requireTerm: true, can: () => allowed.value, api,
  }))!))
  const observers = () => client.getQueryCache().getAll().reduce((total, query) => total + query.getObserversCount(), 0)
  return { sections, gate, term, debounced, allowed, selectedProvider, client, scope, observers, api }
}

// Opening happens after setup's injection context has ended, as it does on the real shell.
describe('application search observer lifetime', () => {
  it.each([22, 100])('creates no provider queries for a closed or empty palette with %i applications', async count => {
    const search = setup(manifests(count))
    expect(search.client.getQueryCache().getAll()).toHaveLength(0)
    expect(search.observers()).toBe(0)
    search.gate.value = true
    await nextTick()
    expect(search.client.getQueryCache().getAll()).toHaveLength(0)
    search.term.value = 'invoice'
    search.debounced.value = 'invoice'
    await nextTick()
    expect(search.observers()).toBe(count)
    search.gate.value = false
    await nextTick()
    expect(search.observers()).toBe(0)
  })

  it('aborts and releases the observer on close, capability revocation and owner disposal', async () => {
    const requests: Array<{ signal: AbortSignal; resolve: (page: AppSearchPage) => void }> = []
    const search = setup(manifests(1, (api) => api<AppSearchPage>('/api/v1/sample', { schema: {} as never })), { gate: false, term: 'invoice' })
    search.api.mockImplementation((_url, options) => new Promise<AppSearchPage>(resolve => {
      requests.push({ signal: options.signal, resolve })
    }))
    search.gate.value = true
    await nextTick()
    expect(search.observers()).toBe(1)
    expect(requests).toHaveLength(1)
    search.gate.value = false
    await nextTick()
    expect(search.observers()).toBe(0)
    expect(requests[0]!.signal.aborted).toBe(true)
    requests[0]!.resolve({ rows: [{ id: 1, label: 'Retired invoice', to: '/sample/1' }] })
    await nextTick()
    expect(search.sections[0]!.rows.value).toEqual([])
    search.gate.value = true
    await nextTick()
    expect(search.observers()).toBe(1)
    search.allowed.value = false
    await nextTick()
    expect(search.observers()).toBe(0)
    expect(requests[1]!.signal.aborted).toBe(true)
    expect(search.sections[0]!.rows.value).toEqual([])
    search.sections[0]!.refetch()
    search.sections[0]!.fetchNext()
    expect(requests).toHaveLength(2)
    search.allowed.value = true
    await nextTick()
    expect(search.observers()).toBe(1)
    search.scope.stop()
    expect(search.observers()).toBe(0)
    expect(requests[2]!.signal.aborted).toBe(true)
  })

  it('observes only the selected provider and drops a deselected provider immediately', async () => {
    const search = setup(manifests(2), { gate: true, term: 'invoice' })
    expect(search.observers()).toBe(2)
    search.selectedProvider.value = 'sample0'
    expect(search.observers()).toBe(1)
    expect(search.sections[1]!.visible.value).toBe(false)
    expect(search.sections[1]!.rows.value).toEqual([])
    search.selectedProvider.value = 'sample1'
    expect(search.observers()).toBe(1)
    expect(search.sections[0]!.visible.value).toBe(false)
    search.selectedProvider.value = undefined
    expect(search.observers()).toBe(2)
  })

  it('keeps standalone search active and reuses the owning injected client after reopening', async () => {
    const search = setup(manifests(1), { gate: true, term: 'invoice' })
    await vi.waitFor(() => expect(search.client.getQueryData(['search', 'sample0', 'invoice'])).toBeDefined())
    expect(search.observers()).toBe(1)
    search.gate.value = false
    await nextTick()
    expect(search.observers()).toBe(0)
    search.gate.value = true
    await nextTick()
    expect(search.observers()).toBe(1)
    expect(search.client.getQueryCache().getAll()).toHaveLength(1)
  })
})
