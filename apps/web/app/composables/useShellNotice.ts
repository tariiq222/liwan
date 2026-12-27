import { computed, ref, watch, type ComputedRef } from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { useIntervalFn } from '@vueuse/core'
import { featureForCapability, featureForPath, hasFeature } from '../modules/registry'
import { INTERNAL_LIWAN_ACCESS, isCustomerCommercialEnabled, requiredCapabilityForPath } from '../utils/accessPolicy'
import { isVendorSupportSession, sessionCustomerCapabilities } from '../utils/customerCapabilities'
import { invoiceUnderReview } from '../utils/subscription'
import { dismissNotice, isNoticeDismissed, noticeStorage, selectNotice, type NoticeSubscription, type ShellNotice } from '../utils/shellNotices'
import { DEMO_EXPIRED, reportSessionEnd } from '../utils/tenantSuspension'
import { answeredStatus, isLoggedOutError } from './useMe'

const SUBSCRIPTION_STALE_MS = 5 * 60_000
const SUBSCRIPTION_KEY = ['shell', 'subscription'] as const
/** How often a demo's countdown is redrawn. */
const DEMO_TICK_MS = 30_000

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
 * The one notice for the shell, or null. Inputs come from `/me`; the subscription view is read only for a
 * user who derives `subscription.read`, only in `saas`, and only after hydration, so a plain member never causes the
 * request and the page never waits on it. The result is cached per user and company by the query client.
 * A demo workspace counts down on a tick; at zero `/me` is read again: a refused session is reported as an expired
 * demo, and a read that gets no answer at all loads the page again.
 * The default layout renders `notice` (ShellNoticeBar) and calls `dismiss`.
 */
export function useShellNotice(): { notice: ComputedRef<ShellNotice | null>, dismiss: (notice: ShellNotice) => void } {
  const { me, error, refresh } = useMe()
  const route = useRoute()
  const hydrated = useHydrated()
  const api = useSubscriptionApi()
  const saas = computed(() => me.value !== null && me.value.commercial?.mode !== 'non_saas')
  const capabilities = computed(() => sessionCustomerCapabilities(me.value))
  // The same rule as the subscription page: a read-only or branch session keeps no manage right.
  const canRead = computed(() => capabilities.value.includes('subscription.read'))
  const canManage = computed(() => capabilities.value.includes('subscription.manage'))
  // An overdue or suspended subscription asks to pay; while a recorded transfer waits for finance there is nothing to pay. Not known (no billing right, a failed read) means the usual notice.
  async function withTransferReview(sub: NoticeSubscription): Promise<NoticeSubscription> {
    if (sub.state !== 'past_due' && sub.state !== 'suspended') return sub
    try {
      for (const invoice of (await api.invoices()).items) {
        if (invoice.status === 'issued' && await invoiceUnderReview(id => api.bankTransfer(id), invoice.id)) return { ...sub, transfer_under_review: true }
      }
    } catch { /* not known */ }
    return sub
  }
  const subscription = useQuery({
    queryKey: computed(() => [...SUBSCRIPTION_KEY, me.value?.company.id ?? null, me.value?.id ?? null]),
    queryFn: async (): Promise<NoticeSubscription | null> => {
      try {
        return await withTransferReview(await api.subscription())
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
  // Kept from the last answer of `me`: a failed read empties `me`, and the countdown has to go on asking.
  const demoExpiresAt = ref<string | null>(null)
  watch(() => me.value, answered => {
    if (answered) demoExpiresAt.value = answered.platform?.is_demo ? answered.platform.demo_expires_at : null
  }, { immediate: true })
  // The clock is not reactive either: a counter redraws the time left.
  const ticks = ref(0)
  async function tick() {
    ticks.value += 1
    if (!demoExpiresAt.value || Date.parse(demoExpiresAt.value) > Date.now()) return
    await refresh()
    // A session the server still answers means this device's clock runs ahead: the next tick asks again, as it does
    // after an overload (429, 5xx).
    if (me.value) return
    if (isLoggedOutError(error.value)) reportSessionEnd(DEMO_EXPIRED)
    // No answer at all: a dropped demo host redirects off-site, which only a page load can follow.
    else if (answeredStatus(error.value) === undefined) window.location.reload()
  }
  const countdown = useIntervalFn(tick, DEMO_TICK_MS, { immediate: false })
  watch(() => hydrated.value && Boolean(demoExpiresAt.value), counting => (counting ? countdown.resume() : countdown.pause()), { immediate: true })
  // The application a page belongs to: the one whose routes or settings claim it, else the one of the capability it
  // asks for (Integrations is a settings page with no manifest). `liwan.internal` only says "a signed-in member", so it
  // names no application here, though it also opens chat.
  function applicationFeature(path: string): string | null {
    const claimed = featureForPath(path)
    if (claimed) return claimed
    const capability = requiredCapabilityForPath(path, isCustomerCommercialEnabled(me.value))
    return capability && capability !== INTERNAL_LIWAN_ACCESS ? featureForCapability(capability) : null
  }
  // An application a demo only shows: its pages are readable and nothing on them can be changed.
  function isReadOnlyApplication(path: string): boolean {
    const feature = applicationFeature(path)
    return feature !== null && hasFeature(me.value, feature) && !hasFeature(me.value, feature, true)
  }
  // Local storage is not reactive: a counter makes a dismissal take effect at once.
  const dismissals = ref(0)
  const notice = computed(() => {
    void dismissals.value
    void ticks.value
    if (!me.value || !hydrated.value) return null
    const storage = noticeStorage()
    const now = new Date()
    return selectNotice({
      now,
      commercialMode: me.value.commercial?.mode,
      platformState: me.value.platform?.state,
      userReadOnly: me.value.read_only,
      canManage: canManage.value,
      vendorSupport: isVendorSupportSession(me.value),
      subscription: canRead.value && saas.value ? subscription.data.value ?? null : null,
      isDismissed: candidate => isNoticeDismissed(storage, candidate, now),
      demo: demoExpiresAt.value ? { expiresAt: demoExpiresAt.value, readOnlyApplication: isReadOnlyApplication(route.path) } : null,
    })
  })
  function dismiss(target: ShellNotice) {
    dismissNotice(noticeStorage(), target, new Date())
    dismissals.value += 1
  }
  return { notice, dismiss }
}
