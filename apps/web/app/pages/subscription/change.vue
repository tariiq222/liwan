<script setup lang="ts">
import { payPath } from '@/utils/cardPayment'
import type { Quote } from '@liwan/commercial-contracts'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { queryText } from '@/utils/routeQuery'
import { fitStorageMb, hasTrialPreview, initialBundleSelection, latestOnly, QUOTE_IS_EXPIRED, refusalCode, refusalKey, safeIdemAction, sameQuoteEconomics, storageOptions, storageUnlisted, trialBundleNames, trialEndActions, usersOverCap } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, locale } = useI18n(); const route = useRoute(); const api = useSubscriptionApi(); const { can, rootCompany, vendorSupport } = useCustomerCapabilities(); const hydrated = useHydrated()
const requestedAddId = computed(() => queryText(route.query.add))
const allowed = computed(() => can('subscription.manage'))
// A branch session reads the subscription but places no order: name the root company instead of a generic refusal (owner decision 2026-11-29).
const rootRequired = computed(() => !allowed.value && can('subscription.read') && !rootCompany.value)
const isMissing = (cause: any) => (cause?.statusCode ?? cause?.status ?? cause?.response?.status) === 404
const { data, error, pending, refresh } = await useAsyncData('subscription:change', async () => {
  const catalog = await api.catalog()
  // A customer without a subscription yet places a first order: absence is a state, not a page error.
  const sub = await api.subscription().catch((cause: any) => { if (isMissing(cause)) return null; throw cause })
  const trial = hasTrialPreview(sub)
    ? await api.trialEndPreview().then(preview => ({ preview, failed: false }), () => ({ preview: null, failed: true }))
    : { preview: null, failed: false }
  return { sub, catalog, trial }
}, { immediate: allowed.value })
const plans = computed<Array<Record<string, any>>>(() => data.value?.catalog.plans ?? [])
const bundles = computed(() => data.value?.catalog.bundles ?? [])
const trialPreview = computed(() => data.value?.trial.preview ?? null)
const bundleNames = computed(() => trialBundleNames(bundles.value))
const orderBlocked = computed(() => trialEndActions(trialPreview.value?.status ?? null, data.value?.sub?.state ?? null, allowed.value).blocked)
const planId = ref(''); const bundleIds = ref<string[]>([]); const cadenceKey = ref(''); const users = ref(1); const storageMb = ref(0); const extra = ref(0)
const quote = ref<Quote | null>(null); const previewPending = ref(false); const previewError = ref('')
const notice = ref<'expired' | 'conflict' | 'changed' | 'failed' | 'refused' | null>(null); const refusal = ref<string | null>(null); const busy = ref(false); const redirecting = ref(false)
const plan = computed(() => plans.value.find((p: Record<string, any>) => p.id === planId.value) ?? null)
const includedIds = computed(() => new Set<string>(plan.value?.included_bundle_revision_ids ?? []))
const includedBundles = computed(() => bundles.value.filter(b => includedIds.value.has(b.id)))
// The plan's optional revisions are the application menu; an existing subscription keeps the
// bundles it already bought even if the current plan revision narrowed the menu.
const appliedBundleIds = computed(() => new Set<string>(data.value?.sub?.applied?.bundle_revision_ids ?? []))
const allowedBundleIds = computed(() => new Set<string>([...(plan.value?.optional_bundle_revision_ids ?? []), ...(plan.value?.included_bundle_revision_ids ?? []), ...appliedBundleIds.value]))
const selectableBundles = computed(() => bundles.value.filter(b => allowedBundleIds.value.has(b.id) && !includedIds.value.has(b.id)))
const keyOf = (c: { unit: string; count: number }) => `${c.unit}:${c.count}`
const cadence = computed(() => { const [unit, count] = cadenceKey.value.split(':'); return { unit: unit as 'month' | 'year', count: Number(count) } })
// The server refuses a change of the billing cycle (`cadence_change_unsupported`), so a subscriber is offered the applied one only.
const appliedCadence = computed(() => data.value?.sub?.applied?.cadence ?? null)
const fullyPriced = computed(() => new Set((plan.value?.prices ?? []).filter((p: { cadence: { unit: string; count: number } }) => priceFor(plan.value?.user_prices, keyOf(p.cadence)) && priceFor(plan.value?.storage_prices, keyOf(p.cadence))).map((p: { cadence: { unit: string; count: number } }) => keyOf(p.cadence))))
const cadenceOptions = computed(() => (plan.value?.prices ?? []).filter((p: { cadence: { unit: string; count: number } }) => fullyPriced.value.has(keyOf(p.cadence)) && (!appliedCadence.value || keyOf(p.cadence) === keyOf(appliedCadence.value))).map((p: { cadence: { unit: 'month' | 'year'; count: number }; amount: Quote['due_now'] }) => ({ value: keyOf(p.cadence), label: `${cadenceLabel(p.cadence, t)} · ${formatCommercialMoney(p.amount, locale.value)}` })))
/** The applied cycle has no complete price on the chosen plan: nothing can be quoted, and the customer is told why. */
const unpricedCadence = computed(() => plan.value && !cadenceOptions.value.length ? appliedCadence.value : null)
const priceFor = (rows: Array<{ cadence: { unit: string; count: number; }; amount: Quote['due_now'] }> | undefined, key = cadenceKey.value) => rows?.find(p => keyOf(p.cadence) === key)
const money = (m: Quote['due_now']) => formatCommercialMoney(m, locale.value)
const userUnit = computed(() => priceFor(plan.value?.user_prices))
const minUsers = computed(() => Math.max(1, plan.value?.included_users ?? 1))
// Release 1 sells at most MAX_USERS users per company (the contract owns the number); the server refuses the quote
// above it with users_limit_exceeded, and the page says «لأكثر من 100 مستخدم، تواصل معنا» instead.
const overCap = computed(() => usersOverCap(users.value))
const minBranches = computed(() => plan.value?.included_extra_branches ?? 0)
const branchUnit = computed(() => priceFor(plan.value?.extra_branch_prices))
const branchHelp = computed(() => {
  const base = t('subscription.change.includedBranches', { count: minBranches.value }, minBranches.value)
  return branchUnit.value ? `${base} · ${t('subscription.change.perBranch', { price: money(branchUnit.value.amount) })}` : base
})
// Storage is bought in the plan's steps (see storageOptions): the select offers the legal totals only, and each row
// carries the price of the extra it adds, never a price this page invented.
const storageChoices = computed(() => storageOptions(plan.value ?? {}, plan.value?.storage_prices, cadence.value))
const storageChoice = computed(() => storageChoices.value.find(o => o.storageMb === storageMb.value) ?? null)
// Every row is a plan total in GiB; the extra it adds is priced, and the included amount says so instead of "0.00".
const storageLabel = (o: (typeof storageChoices.value)[number]) => `${o.totalGb} ${t('subscription.change.gib')} · ${!o.extraMb ? t('subscription.change.storageIncluded') : o.amount ? money(o.amount) : t('subscription.change.unavailable')}`

// A quantity above the last option stays as it is (never shrunk); the select cannot show it, so the customer is told to contact us.
const storageLocked = computed(() => storageUnlisted(storageChoices.value, storageMb.value))
// The included row has no extra to price, so it says so; a missing price is what "unavailable" means.
const storageHelp = computed(() => storageLocked.value ? t('subscription.change.storageUnlisted') : !storageChoice.value?.extraMb ? t('subscription.change.perStorageNone')
  : storageChoice.value.amount ? t('subscription.change.perStorage', { price: money(storageChoice.value.amount) }) : t('subscription.change.unavailable'))
const bundlePrice = (b: (typeof bundles.value)[number]) => priceFor(b.prices)
const bundleSelectable = (b: (typeof bundles.value)[number]) => Boolean(bundlePrice(b))
const bundleLabel = (b: (typeof bundles.value)[number]) => {
  const price = bundlePrice(b)
  return price ? `${b.name} · ${money(price.amount)}` : `${b.name} · ${t('subscription.change.unavailable')}`
}
// A9: the assisted onboarding is an optional one-time item on the customer's FIRST order only, never on a change.
const onboarding = ref(false)
const firstOrder = computed(() => !data.value?.sub?.applied)
const onboardingAvailable = computed(() => firstOrder.value && data.value?.catalog.onboarding_available === true)
const body = computed(() => {
  const s = data.value?.sub; const p = plan.value
  if (!p || !cadenceOptions.value.some((o: { value: string }) => o.value === cadenceKey.value)) return null
  return {
    kind: s?.applied ? 'change' as const : 'new' as const, plan_revision_id: p.id, bundle_revision_ids: bundleIds.value,
    cadence: cadence.value, requested_extra_branches: extra.value, requested_users: users.value,
    requested_storage_mb: storageMb.value, subscription_id: s?.id ?? null, expected_subscription_revision: s?.revision ?? 0,
    ...(onboardingAvailable.value && onboarding.value ? { onboarding: true } : {}),
  }
})
const baseline = ref('')
const dirty = computed(() => !redirecting.value && Boolean(baseline.value) && JSON.stringify(body.value) !== baseline.value)
function syncPlanDefaults() {
  const p = plan.value
  if (!p) return
  // Only cadences with complete unit prices are offered; a missing one is unavailable, never zero. An applied cadence is never swapped for another.
  if (!appliedCadence.value && !cadenceOptions.value.some((o: { value: string }) => o.value === cadenceKey.value)) cadenceKey.value = cadenceOptions.value[0]?.value ?? ''
  users.value = Math.max(users.value, minUsers.value)
  storageMb.value = fitStorageMb(storageChoices.value, storageMb.value)
  extra.value = Math.max(extra.value, minBranches.value)
  bundleIds.value = bundleIds.value.filter(id => allowedBundleIds.value.has(id) && !includedIds.value.has(id))
}
watch(data, d => {
  if (!d || planId.value) return
  const applied = d.sub?.applied
  // A withdrawn revision stays pinned for the customer but cannot be re-quoted: start from the sellable catalog.
  planId.value = applied && d.catalog.plans.some((p: Record<string, any>) => p.id === applied.plan_revision_id) ? applied.plan_revision_id : d.catalog.plans[0]?.id ?? ''
  if (applied) {
    cadenceKey.value = keyOf(applied.cadence)
    users.value = Number(applied.entitlement.features['users.limit'] ?? 1)
    storageMb.value = Number(applied.entitlement.features['storage.limit_mb'] ?? 0)
    extra.value = applied.extra_branch_count
  }
  // `useAsyncData` already resolved before `watch(planId)` is registered: synchronize cadence and minimums synchronously first.
  syncPlanDefaults()
  const addId = requestedAddId.value
  const addBundle = addId ? bundles.value.find(b => b.id === addId) : undefined
  bundleIds.value = initialBundleSelection({
    appliedBundleIds: applied?.bundle_revision_ids ?? [],
    allowedBundleIds: allowedBundleIds.value,
    includedBundleIds: includedIds.value,
    requestedAddId: addBundle && bundleSelectable(addBundle) ? addId : null,
  })
  baseline.value = JSON.stringify(body.value)
}, { immediate: true })
watch(planId, syncPlanDefaults)
// The storage options depend on the plan and the cadence: a different plan or cycle must not keep a quantity it does not sell.
watch(storageChoices, (options) => {
  if (!options.length) return
  storageMb.value = fitStorageMb(options, storageMb.value)
})
// Live server quote: only ids and quantities are sent; every amount comes back from the control plane.
let timer: ReturnType<typeof setTimeout> | undefined; const previewTickets = latestOnly()
async function runPreview() {
  const value = body.value
  if (!value || !hydrated.value || orderBlocked.value) return
  if (overCap.value) { quote.value = null; previewError.value = t('subscription.change.usersCapNote'); return }
  const { subscription_id: _subscription, ...previewBody } = value
  const ticket = previewTickets.next()
  previewPending.value = true; previewError.value = ''
  try { const result = await api.preview(previewBody); if (previewTickets.isCurrent(ticket)) quote.value = result }
  catch (cause: unknown) {
    if (!previewTickets.isCurrent(ticket)) return
    quote.value = null
    // A refused storage quantity gets its own explanation; every other cause keeps the generic preview failure.
    const key = refusalKey(refusalCode(cause))
    previewError.value = key ? t(key) : t('subscription.change.previewFailed')
  }
  finally { if (previewTickets.isCurrent(ticket)) previewPending.value = false }
}
function schedule() {
  // The answer to the earlier selection must not land during the debounce, beside quantities it did not price.
  previewTickets.cancel(); previewPending.value = false
  quote.value = null; previewError.value = ''; notice.value = null
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => void runPreview(), 350)
}
watch(cadenceKey, () => { bundleIds.value = bundleIds.value.filter(id => { const b = bundles.value.find(x => x.id === id); return Boolean(b && bundlePrice(b)) }) })
watch([planId, bundleIds, cadenceKey, users, storageMb, extra, onboarding], schedule, { deep: true })
onMounted(() => void runPreview()); onBeforeUnmount(() => { previewTickets.cancel(); if (timer) clearTimeout(timer) })
function retryPreview() { notice.value = null; void runPreview() }
async function accept() {
  const value = body.value; const sub = data.value?.sub; const shown = quote.value
  if (!hydrated.value || busy.value || previewPending.value || !value || !shown || overCap.value || orderBlocked.value) return
  if (QUOTE_IS_EXPIRED(shown)) { notice.value = 'expired'; void runPreview(); return }
  // An edit while the quote is asked for cancels the ticket: the customer no longer sees that selection or its total, so it is not ordered.
  const ticket = previewTickets.next(); let ordering = false
  busy.value = true; notice.value = null
  try {
    // Persist the accepted quote now, not on every keystroke, and refuse a silent price change.
    const fresh = await api.quote(value)
    if (!previewTickets.isCurrent(ticket)) return
    if (!sameQuoteEconomics(fresh, shown)) {
      quote.value = fresh; notice.value = 'changed'; return
    }
    const action = safeIdemAction('change', sub?.id ?? '', sub?.revision ?? 0, JSON.stringify(value))
    ordering = true
    const { order } = await api.accept(action, { quote_id: fresh.id, expected_subscription_revision: sub?.revision ?? 0 })
    redirecting.value = true
    api.done(action)
    // An unpaid order is paid on its own page, which opens the card form; a paid or free one goes straight to its status.
    await navigateTo(order.payment_state === 'awaiting_payment' ? payPath(order.id) : { path: '/subscription/status', query: { order: order.id } })
  } catch (cause: any) {
    // A refused quote of an earlier selection says nothing about the form now; a failed order is always reported.
    if (!ordering && !previewTickets.isCurrent(ticket)) return
    redirecting.value = false
    const key = refusalKey(refusalCode(cause))
    if (key) { refusal.value = key; notice.value = 'refused' }
    else if (cause?.statusCode === 409) { notice.value = 'conflict'; void runPreview() }
    else notice.value = 'failed'
  } finally { busy.value = false }
}
const noticeKey = computed(() => notice.value === 'refused' ? refusal.value! : notice.value ? `subscription.change.${notice.value}` : '')
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.change.title')" back-to="/subscription" />
    <div v-if="vendorSupport" class="space-y-3">
      <SubscriptionSupportNotice />
      <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
    </div>
    <SharedForbiddenState v-else-if="!allowed && !rootRequired" />
    <div v-else-if="rootRequired" class="space-y-3" data-testid="change-root-company-required">
      <UAlert color="warning" variant="subtle" role="status" :title="t('subscription.change.rootCompanyRequired')" />
      <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
    </div>
    <SharedPageState empty-icon="i-lucide-credit-card" v-else :loading="pending" :error="error" :empty="!pending && !error && !orderBlocked && !plans.length" :empty-text="t('subscription.change.empty')" @retry="refresh">
      <UAlert v-if="orderBlocked" class="mb-4" color="warning" variant="subtle" :title="t('subscription.trialEnd.ordersBlocked')">
        <template #actions><UButton to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton></template>
      </UAlert>
      <UAlert v-if="data?.trial.failed" class="mb-4" color="warning" variant="subtle" :title="t('subscription.trialEnd.previewFailed')" />
      <form v-if="!orderBlocked" class="grid items-start gap-(--liwan-gap-card) lg:grid-cols-[minmax(0,1fr)_22rem]" @submit.prevent="accept">
        <div class="grid gap-(--liwan-gap-card)">
          <SharedFormSection panel :title="t('subscription.change.plan')">
            <div class="space-y-(--liwan-gap-card)">
              <UFormField :label="t('subscription.change.plan')"><USelect v-model="planId" :items="plans.map(p => ({ value: p.id, label: p.name }))" :disabled="!hydrated" class="w-full" /></UFormField>
              <UFormField :label="t('subscription.change.cadence')" :help="appliedCadence && !unpricedCadence ? t('subscription.change.cadenceLocked') : undefined"><USelect v-model="cadenceKey" :items="cadenceOptions" :disabled="!hydrated || Boolean(appliedCadence)" class="w-full" /></UFormField>
              <UAlert v-if="unpricedCadence" color="warning" variant="subtle" role="status" :title="t('subscription.change.cadenceUnpriced', { cadence: cadenceLabel(unpricedCadence, t) })" :description="t('subscription.change.cadenceLocked')" data-testid="change-cadence-unpriced" />
            </div>
          </SharedFormSection>
          <SharedFormSection panel :title="t('subscription.change.applications')">
            <div v-if="includedBundles.length" class="mb-4 space-y-2" data-testid="change-included-apps">
              <p class="text-xs font-medium text-muted">{{ t('subscription.change.includedApps') }}</p>
              <ul class="flex flex-wrap gap-2">
                <li v-for="b in includedBundles" :key="b.id">
                  <SharedStatusBadge tone="neutral" variant="subtle" :label="b.name" />
                </li>
              </ul>
            </div>
            <p v-if="!selectableBundles.length" class="text-sm text-muted">{{ t('subscription.change.noAddons') }}</p>
            <div v-else class="space-y-3">
              <UCheckbox v-for="b in selectableBundles" :key="b.id" :model-value="bundleIds.includes(b.id)" :label="bundleLabel(b)" :disabled="!hydrated || !bundleSelectable(b)" @update:model-value="v => bundleIds = v ? [...bundleIds, b.id] : bundleIds.filter(x => x !== b.id)" />
            </div>
          </SharedFormSection>
          <SharedFormSection panel :title="t('subscription.change.quantities')">
            <div class="liwan-auto-grid gap-(--liwan-gap-card)">
              <UFormField :label="t('subscription.change.users')" :help="`${t('subscription.change.included', { count: minUsers })} · ${t('subscription.change.perUser', { price: userUnit ? money(userUnit.amount) : '—' })}`">
                <UInputNumber v-model="users" :min="minUsers" :max="100" :disabled="!hydrated" class="w-full" />
                <p class="mt-1 text-sm" :class="overCap ? 'text-error' : 'text-muted'">{{ t('subscription.change.usersCapNote') }}</p>
              </UFormField>
              <UFormField :label="t('subscription.change.storage')" :help="storageHelp">
                <USelect v-model="storageMb" :items="storageChoices.map(o => ({ value: o.storageMb, label: storageLabel(o) }))" :disabled="!hydrated || !storageChoices.length || storageLocked" class="w-full" />
              </UFormField>
              <UFormField :label="t('subscription.change.branches')" :help="branchHelp">
                <UInputNumber v-model="extra" :min="minBranches" :disabled="!hydrated" class="w-full" />
              </UFormField>
            </div>
          </SharedFormSection>
          <!-- A9: offered on the customer's first order only; it never appears on a change or a renewal. -->
          <SharedFormSection v-if="onboardingAvailable" panel :title="t('subscription.change.onboarding')">
            <UCheckbox v-model="onboarding" :label="t('subscription.change.onboardingChoice')" :description="t('subscription.change.onboardingHint')" :disabled="!hydrated" data-testid="onboarding-choice" />
          </SharedFormSection>
        </div>
        <aside class="grid gap-(--liwan-gap-card) self-start lg:sticky lg:top-[calc(var(--shell-header-height)+1rem)]">
          <SharedRecordSection variant="panel" :title="t('subscription.change.liveTotal')" :description="t('subscription.change.liveHint')">
            <SharedCommercePriceBreakdown :quote="quote" :pending="previewPending" :error="previewError" @retry="retryPreview" />
          </SharedRecordSection>
          <UAlert v-if="notice" role="alert" :color="notice === 'failed' || notice === 'refused' ? 'error' : 'warning'" variant="subtle" :title="t(noticeKey)">
            <template v-if="notice !== 'failed'" #actions>
              <UButton v-if="refusal?.startsWith('subscription.trialEnd.details.')" to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton>
              <UButton v-else size="sm" color="neutral" variant="outline" :disabled="busy" @click="retryPreview">{{ t('subscription.change.requote') }}</UButton>
            </template>
          </UAlert>
          <p v-if="redirecting" role="status" class="text-sm text-muted">{{ t('subscription.change.redirecting') }}</p>
          <SharedFormActions>
            <UButton type="submit" :disabled="!hydrated || busy || redirecting || !quote || previewPending || overCap" :loading="busy">{{ t('subscription.change.continue') }}</UButton>
          </SharedFormActions>
        </aside>
      </form>
      <div v-if="trialPreview" class="mt-4">
        <p class="mb-2 text-sm text-muted">{{ t('subscription.trialEnd.currentSelection') }}</p>
        <SubscriptionTrialEndPanel :preview="trialPreview" :bundle-names="bundleNames" />
      </div>
      <SharedUnsavedChanges :dirty="dirty" />
    </SharedPageState>
  </SharedSettingsPage>
</template>
