import * as Vue from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { useDebounceFn } from '@vueuse/core'
import * as vendorClients from '../../utils/vendorClients'
import { isNotAvailable } from '../../utils/vendorSubscriptions'
import { customerDisplayBadge, operationStatusBadge } from '../../utils/vendorBadges'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { formatAgreedStorage } from '../../utils/storage'
import { appName } from '../../utils/vendorCommercial'
import { formatBusinessDate } from '../../utils/vendorTime'
import { mountPage } from '../../__tests__/pageHarness'

const mounted: { stop: () => void }[] = []
afterEach(() => { mounted.splice(0).forEach(page => page.stop()); vi.useRealTimers() })

async function customersPage(query: Record<string, string> = {}, can: (grant: string) => boolean = () => true) {
  const replace = vi.fn()
  const listClients = vi.fn(async (_query: Record<string, unknown>) => ({ items: [], total: 0, active: 0, facets: { apps: [] }, figures: { trials_ending: 0, renewals: 0 } }))
  const page = await mountPage('customers/index.vue', {
    ...vendorClients, isNotAvailable, customerDisplayBadge, operationStatusBadge, useDebounceFn, cadenceLabel, formatCommercialMoney, formatAgreedStorage, appName, formatBusinessDate,
    useVendorCommercial: () => ({ releases: async () => [] }), useKpiVisibility: () => ({ shown: Vue.ref(true) }),
    useRoute: () => ({ query, fullPath: '/customers' }), useRouter: () => ({ replace }),
    useVendorSubscriptions: () => ({ listClients }), useVendorContext: () => ({ can }),
  })
  mounted.push(page)
  return { ...page, replace, listClients }
}

it('waits for typing to pause before it replaces the route, and then filters by the last text', async () => {
  vi.useFakeTimers()
  const { state, replace } = await customersPage()
  for (const text of ['A', 'Ac', 'Acm', 'Acme']) { state.search.value = text; state.patchSearch() }
  await vi.advanceTimersByTimeAsync(299)
  expect(replace).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  expect(replace).toHaveBeenCalledTimes(1)
  expect(replace).toHaveBeenCalledWith({ path: '/customers', query: { page: undefined, q: 'Acme' } })
})

it('keeps the URL as the source of the filter: the field follows a changed q', async () => {
  const query = { q: 'Acme' }
  const { state } = await customersPage(query)
  expect(state.search.value).toBe('Acme')
})

it('asks for the figures once, apart from the list, so a filter or a page does not ask again', async () => {
  const { asyncData, listClients } = await customersPage({ q: 'acme', page: '3' })
  expect(listClients).toHaveBeenCalledWith({ q: 'acme', page: 3 })
  expect(listClients).toHaveBeenCalledWith({ figures: 1 })
  expect(asyncData[1]!.key()).toBe('vendor:clients:figures')
  expect(asyncData[0]!.key()).toContain('"q":"acme"')
})

it('reads a link that asks for more than the reader may use as if it did not', async () => {
  const { listClients, state } = await customersPage({ turn: 'owing', seller: '7', sort: '-amount', state: 'active' }, grant => grant === 'vendor.read')
  expect(listClients).toHaveBeenCalledWith({ state: 'active' })
  expect(state.filters.value).toMatchObject({ turn: 'all', seller: '', sort: null, state: 'active' })
})
