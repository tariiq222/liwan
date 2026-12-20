import type { Ref } from 'vue'
import { riyadhDate } from '@liwan/commercial-contracts'
import { activeAgreement, type ChangeBase } from '../utils/vendorAgreements'
import { useVendorAgreements } from './useVendorAgreements'
import { useVendorCommercial } from './useVendorCommercial'
import { useVendorSubscriptions } from './useVendorSubscriptions'

/** The sellable applications come from the newest release; the guide prices stand beside the deal and never block it, so an unreadable table is null. */
export function useDealBook(enabled: () => boolean = () => true) {
  return useAsyncData('vendor:deal-book', async () => {
    if (!enabled()) return null
    const [releases, guidePrices] = await Promise.all([useVendorCommercial().releases(), useVendorAgreements().guidePrices().catch(() => null)])
    return { releases, guidePrices }
  })
}

/**
 * Everything a deal of one existing customer is written against: the customer, its subscription, its agreements, the releases and the guide prices.
 * `page` keeps each page's copy apart: the draft page opened right after a save would otherwise be handed the copy read before that draft existed.
 */
export async function useDealContext(customerId: Ref<string>, page: () => string) {
  const agreements = useVendorAgreements(); const subscriptions = useVendorSubscriptions(); const commercial = useVendorCommercial()
  const state = await useAsyncData(() => `vendor:deal:${customerId.value}:${page()}`, async () => {
    const customer = await subscriptions.customer(customerId.value)
    if (!customer) throw createError({ statusCode: 404, statusMessage: 'not_found' })
    const [list, releases, guidePrices] = await Promise.all([
      agreements.listAll({ customer_id: customerId.value }), commercial.releases(), agreements.guidePrices().catch(() => null),
    ])
    return { customer, subscription: customer.subscription, agreements: list, releases, guidePrices, loadedAt: new Date() }
  })
  const base = computed<ChangeBase | null>(() => {
    const active = activeAgreement(state.data.value?.agreements ?? [])
    const subscription = state.data.value?.subscription
    return active && subscription?.applied ? {
      terms: active.terms, in_trial: subscription.state === 'trialing', renewal_at: subscription.renewal_at,
      trial_ends_on: subscription.trial_ends_at ? riyadhDate(subscription.trial_ends_at) : null,
    } : null
  })
  return { ...state, release: computed(() => state.data.value?.releases[0]), base }
}
