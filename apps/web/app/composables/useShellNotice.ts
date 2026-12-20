import { computed, ref, type ComputedRef } from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { sessionCustomerCapabilities } from '../utils/customerCapabilities'
import { invoiceUnderReview, isTopupOnly, openSubscriptionInvoice } from '../utils/subscription'
import { dismissNotice, isNoticeDismissed, noticeStorage, selectNotice, type NoticeSubscription, type ShellNotice } from '../utils/shellNotices'

const SUBSCRIPTION_STALE_MS = 5 * 60_000
const SUBSCRIPTION_KEY = ['shell', 'subscription'] as const

/**
 * Re-read the subscription the shell notice is derived from. A page that changes the subscription (cancel, resume,
 * a deletion request) calls it after its own refresh: the layout outlives the page, so its copy would otherwise keep
 * announcing the old state until it goes stale.
 */
export function useRefreshShellNotice(): () => Promise<void> {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: SUBSCRIPTION_KEY })
}

/**
 * The one subscription notice for the shell, or null. Inputs come from `/me`; the subscription view is read only for a
 * user who derives `subscription.read`, only in `saas`, and only after hydration, so a plain member never causes the
 * request and the page never waits on it. The result is cached per user and company by the query client.
 * The default layout renders `notice` (ShellNoticeBar) and calls `dismiss`.
 */
export function useShellNotice(): { notice: ComputedRef<ShellNotice | null>, dismiss: (notice: ShellNotice) => void } {
  const { me } = useMe()
  const hydrated = useHydrated()
  const api = useSubscriptionApi()
  const route = useRoute()
  const saas = computed(() => me.value !== null && me.value.commercial?.mode !== 'non_saas')
  const capabilities = computed(() => sessionCustomerCapabilities(me.value))
  // The same rule as the subscription page: a read-only or branch session keeps no manage right.
  const canRead = computed(() => capabilities.value.includes('subscription.read'))
  const canManage = computed(() => capabilities.value.includes('subscription.manage'))
  // What the banner needs of the invoices, read with the subscription for a billing reader: whether a receipt waits for finance (an overdue, stopped or trialing
  // subscription, or an ended one with a new agreement, asks to pay, and while finance reviews there is nothing to pay), whether any subscription invoice is open at all (a stopped account with none
  // is not told to "pay"), and the due day of the first invoice (a rejected transfer moves it past the trial end). A top-up beside them counts as none of it.
  // Not known (no billing right, a failed read) leaves the usual notice.
  async function withInvoiceFacts(sub: NoticeSubscription): Promise<NoticeSubscription> {
    const offered = sub.state === 'cancelled' && sub.pending_order?.payment_state === 'awaiting_payment'
    if (!offered && sub.state !== 'past_due' && sub.state !== 'suspended' && sub.state !== 'trialing') return sub
    try {
      const own = (await api.invoices()).items.filter(invoice => invoice.status === 'issued' && !isTopupOnly(invoice))
      const facts: NoticeSubscription = { ...sub, has_open_invoice: own.length > 0, first_invoice_due_at: sub.state === 'trialing' ? openSubscriptionInvoice(own)?.due_at ?? null : null }
      for (const invoice of own) if (await invoiceUnderReview(id => api.bankTransfer(id), invoice.id)) return { ...facts, transfer_under_review: true }
      return facts
    } catch { /* not known */ }
    return sub
  }
  const subscription = useQuery({
    queryKey: computed(() => [...SUBSCRIPTION_KEY, me.value?.company.id ?? null, me.value?.id ?? null]),
    queryFn: async (): Promise<NoticeSubscription | null> => {
      try {
        return await withInvoiceFacts(await api.subscription())
      } catch (cause) {
        // A company with no subscription yet answers 404: nothing to announce.
        if (((cause as { statusCode?: number })?.statusCode ?? (cause as { status?: number })?.status) === 404) return null
        throw cause
      }
    },
    enabled: computed(() => hydrated.value && saas.value && canRead.value),
    staleTime: SUBSCRIPTION_STALE_MS,
    retry: false,
  })
  // Local storage is not reactive: a counter makes a dismissal take effect at once.
  const dismissals = ref(0)
  const notice = computed(() => {
    void dismissals.value
    if (!me.value || !hydrated.value) return null
    const storage = noticeStorage()
    const now = new Date()
    return selectNotice({
      now,
      commercialMode: me.value.commercial?.mode,
      platformState: me.value.platform?.state,
      userReadOnly: me.value.read_only,
      canManage: canManage.value,
      subscription: canRead.value && saas.value ? subscription.data.value ?? null : null,
      isDismissed: candidate => isNoticeDismissed(storage, candidate, now),
      canDelete: capabilities.value.includes('tenant.delete'),
      // Only the overview carries the standing notice and the deletion panel; its sub-pages (branches, invoices, requests) keep the banner.
      onSubscriptionPage: canRead.value && route.path.replace(/\/+$/, '') === '/subscription',
    })
  })
  function dismiss(target: ShellNotice) {
    dismissNotice(noticeStorage(), target, new Date())
    dismissals.value += 1
  }
  return { notice, dismiss }
}
