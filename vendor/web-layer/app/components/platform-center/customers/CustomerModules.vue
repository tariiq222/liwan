<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { PlatformFeatureListSchema, ProductPickListSchema, SubscriptionLineSchema, SubscriptionSchema, SubscriptionSetLinesSchema, type Subscription } from '@liwan/contracts'
import type { PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'
import { useSubscriptionAction } from '~/composables/subscriptions/useSubscriptions'
import { SUBSCRIPTION_REASON_MAX, subscriptionLinesReview } from '~/composables/subscriptions/subscriptionsDraft'
import { saveErrorMessage } from '~/utils/formFeedback'
import { formatCurrency } from '@/utils/formatCurrency'
import CustomerModuleLine from './CustomerModuleLine.vue'
import { moduleApplication, moduleChoice, moduleClosure, moduleContractSupported, moduleDraftLines, moduleReadOnlyReason, moduleRegistry, moduleSubscriptionCurrent } from './moduleChoices'
import { limitChangeMaps, limitRows, limitsAmbiguous } from './moduleLimits'
import { modulePricingDraft, modulePricingPlans, modulePricingProducts } from './modulePricing'

/** The holds that are a normal step, shown as information. The others are warnings: most need the team, while a failed delivery is retried first. */
const MOVING_HOLDS: NonNullable<PlatformSubscriptionState['hold']>['reason'][] = ['founding', 'delivery_in_flight', 'awaiting_pull', 'awaiting_status_push']
const props = defineProps<{ subscription: Subscription; state: PlatformSubscriptionState | null; pending?: boolean }>()
const emit = defineEmits<{ saved: [] }>()
const { t, locale } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const hydrated = useHydrated()
const mutation = useSubscriptionAction()
// The server lets either capability read the registry.
const registryAllowed = computed(() => can('settings.company.read') || can('subscriptions.manage'))
const registryRead = useQuery({
  queryKey: computed(() => ['platform-center', 'module-features', me.value?.id, me.value?.company.id]),
  enabled: registryAllowed,
  queryFn: () => $api('/api/v1/platform/features', { schema: PlatformFeatureListSchema }),
  staleTime: 60_000,
})
// Each mounted session owns its query client. Revocation hides cached registry data immediately.
const registryReady = computed(() => registryAllowed.value && registryRead.isSuccess.value)
const registry = computed(() => registryReady.value ? registryRead.data.value?.items ?? [] : [])
const supported = computed(() => props.subscription.lines.length > 0 && moduleContractSupported(SubscriptionLineSchema, SubscriptionSetLinesSchema, { ...props.subscription.lines[0]! }, subscriptionLinesReview(props.subscription)))
const baseReadOnly = computed(() => moduleReadOnlyReason(props.subscription, props.state, can('subscriptions.manage'), supported.value))
const matchingState = computed(() => props.state?.subscription_id === props.subscription.id && props.state.revision === props.subscription.revision ? props.state : null)
const hold = computed(() => matchingState.value?.hold ?? null)
const awaitingState = computed(() => props.pending && !matchingState.value)
const entries = computed(() => props.subscription.lines.map(line => ({ line, application: moduleApplication(line, matchingState.value) })))
const productsRead = useQuery({
  queryKey: computed(() => ['platform-center', 'module-price-products', me.value?.id, me.value?.company.id]),
  enabled: computed(() => can('subscriptions.manage')),
  retry: false,
  // Picker search matches names. Read its authorized pages and join exact internal codes locally.
  queryFn: ({ signal }) => modulePricingProducts(offset => $api('/api/v1/products/pick', { query: { limit: 50, offset }, schema: ProductPickListSchema, signal })),
})
const pricingAvailable = computed(() => can('subscriptions.manage') && productsRead.isSuccess.value)
const plans = computed(() => modulePricingPlans(entries.value, pricingAvailable.value ? productsRead.data.value ?? [] : [], props.subscription.currency, props.subscription.lines))
const pricingInvalid = computed(() => [...plans.value.values()].some(plan => plan.error))
const visibleEntries = computed(() => entries.value.filter(entry => ![...plans.value.values()].some(plan => !plan.error && plan.modules.some(module => module.existing?.id === entry.line.id))))
const readOnly = computed(() => baseReadOnly.value ?? (entries.value.some(({ line, application }) => {
  if (application && limitRows(application, line, null, []).length > 0 && !limitsAmbiguous(entries.value, application.id)) return true
  if (!application?.modules.length) return false
  const choice = moduleChoice(line)
  return choice.mode !== 'unsupported' && moduleClosure(choice.mode === 'whole' ? application.modules.map(module => module.key) : choice.keys, application.modules) !== null
}) ? null : 'modules'))
const editing = ref(false)
const changes = ref(new Map<number, string[]>())
const prices = ref(new Map<number, string>())
/** The text typed for each line's limits, by key. Text equal to the stored number is not kept. */
const limitChanges = ref(new Map<number, Map<string, string>>())
const reason = ref('')
const confirm = ref(false)
const busy = ref(false)
const failure = ref<unknown>(null)
const stale = ref(false)
const locked = computed(() => busy.value || stale.value || !!readOnly.value || !pricingAvailable.value || pricingInvalid.value)
let baseline = ''
let reviewed: ReturnType<typeof subscriptionLinesReview> | null = null
let owner = 0
function fingerprint() {
  const state = props.state
  return JSON.stringify([props.subscription.id, props.subscription.customer.id, props.subscription.revision, props.subscription.status, props.subscription.lines, props.subscription.charges.map(charge => charge.invoice_id), productsRead.data.value, state && [state.subscription_id, state.revision, state.source, state.mapping_available, state.product_lines, state.module_catalog]])
}
const limitMaps = computed(() => limitChangeMaps(props.subscription.lines, limitChanges.value))
const preview = computed(() => {
  try {
    const lines = modulePricingDraft(props.subscription.lines, entries.value, plans.value, changes.value, prices.value, props.subscription.currency, limitMaps.value ?? undefined)
    return { lines, amount: lines.reduce((total, line) => total + line.quantity * line.unit_price, 0), valid: true }
  } catch { return { lines: [], amount: 0, valid: false } }
})
const dirty = computed(() => changes.value.size > 0 || prices.value.size > 0 || limitChanges.value.size > 0 || Boolean(reason.value.trim()))
const changed = computed(() => preview.value.valid && JSON.stringify(preview.value.lines) !== JSON.stringify(moduleDraftLines(props.subscription.lines, new Map())))
const ready = computed(() => hydrated.value && !locked.value && !removalBlocked.value && limitMaps.value !== null && changed.value && reason.value.trim().length > 0 && reason.value.trim().length <= SUBSCRIPTION_REASON_MAX)
const money = (amount: number) => formatCurrency(amount, props.subscription.currency, locale.value)
const message = computed(() => saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain')))
const removed = computed(() => entries.value.flatMap(({ line, application }) => {
  if (!application || !changes.value.has(line.id)) return []
  const chosen = moduleChoice(line)
  const before = chosen.mode === 'whole' ? application.modules.map(module => module.key) : chosen.keys
  const { labels, warnings } = moduleRegistry(application.modules, registry.value)
  const language = locale.value === 'ar' ? 'ar' : 'en'
  return before.filter(key => !changes.value.get(line.id)!.includes(key)).map(key => ({ id: `${line.id}:${key}`, label: labels[key]?.[language] ?? t('platformCenterModules.unknownModule', { key }), warning: warnings[key]?.[language] }))
}))
// The registry carries the switch-off warnings, so nothing is removed before it is loaded.
const removalBlocked = computed(() => removed.value.length > 0 && !registryReady.value)
watch([() => props.subscription.id, () => props.subscription.customer.id, () => me.value?.id, () => me.value?.company.id, () => can('subscriptions.manage')], () => { owner++; close(); busy.value = false })
watch(() => fingerprint(), value => { if (editing.value && baseline !== value) stale.value = true })
onBeforeUnmount(() => { owner++ })
function close() { reviewed = null; editing.value = false; changes.value = new Map(); prices.value = new Map(); limitChanges.value = new Map(); reason.value = ''; confirm.value = false; failure.value = null; stale.value = false }
function start() { if (!hydrated.value || locked.value) return; close(); baseline = fingerprint(); reviewed = subscriptionLinesReview(props.subscription); editing.value = true }
function price(productId: number, value: string) {
  if (!editing.value || locked.value) return
  const base = entries.value.find(entry => entry.line.product_id === productId && plans.value.has(entry.line.id))
  const module = [...plans.value.values()].flatMap(plan => plan.modules).find(item => item.product.id === productId)
  if (!base && !module) return
  const next = new Map(prices.value)
  if (value === String(base?.line.unit_price ?? module!.price)) next.delete(productId)
  else next.set(productId, value)
  prices.value = next
  confirm.value = false
}
function choose(lineId: number, keys: string[]) {
  if (!editing.value || locked.value) return
  const entry = entries.value.find(item => item.line.id === lineId)
  if (!entry?.application || moduleClosure(keys, entry.application.modules) === null) return
  const original = moduleChoice(entry.line)
  if (original.mode === 'unsupported' || (original.mode === 'selected' && moduleClosure(original.keys, entry.application.modules) === null)) return
  const next = new Map(changes.value)
  if (original.mode === 'selected' && JSON.stringify(original.keys) === JSON.stringify(keys)) next.delete(lineId)
  else next.set(lineId, [...keys])
  changes.value = next
  confirm.value = false
}
function limit(lineId: number, key: string, text: string) {
  if (!editing.value || locked.value) return
  const entry = entries.value.find(item => item.line.id === lineId)
  if (!entry?.application || limitsAmbiguous(entries.value, entry.application.id)) return
  const typed = new Map(limitChanges.value.get(lineId))
  if (text === String(entry.line.limits?.[key] ?? '')) typed.delete(key)
  else typed.set(key, text)
  const next = new Map(limitChanges.value)
  if (typed.size) next.set(lineId, typed)
  else next.delete(lineId)
  limitChanges.value = next
  confirm.value = false
}
async function save() {
  const limits = limitMaps.value
  if (!reviewed || !limits || !ready.value || fingerprint() !== baseline || (removed.value.length > 0 && !confirm.value)) return
  const token = owner
  const subscription = props.subscription
  const review = reviewed
  busy.value = true
  failure.value = null
  try {
    // The lines endpoint replaces all rows. Re-read before sending to refuse a revision already changed since this draft opened.
    const latest = await $api(`/api/v1/subscriptions/${subscription.id}`, { schema: SubscriptionSchema })
    if (token !== owner || !can('subscriptions.manage')) return
    if (fingerprint() !== baseline || !moduleSubscriptionCurrent(subscription, latest)) { stale.value = true; return }
    const body = SubscriptionSetLinesSchema.parse({ ...review, reason: reason.value.trim(), lines: modulePricingDraft(subscription.lines, entries.value, plans.value, changes.value, prices.value, subscription.currency, limits) })
    const saved = await mutation.mutateAsync({ id: subscription.id, action: 'lines', body })
    if (token !== owner || !can('subscriptions.manage') || props.subscription.id !== subscription.id || props.subscription.customer.id !== subscription.customer.id || saved.id !== subscription.id || saved.customer.id !== subscription.customer.id) return
    close()
    emit('saved')
  } catch (error) { if (token === owner) { failure.value = error; if ((error as { status?: number }).status === 409) stale.value = true } }
  finally { if (token === owner) busy.value = false }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterModules.title')" :description="t('platformCenterModules.hint')" data-testid="customer-modules">
    <SharedUnsavedChanges :dirty="dirty || busy" guard-route-updates />
    <div class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <SharedStatusBadge :label="t(`platformCenterModules.status.${subscription.status}`)" :tone="subscription.status === 'active' ? 'success' : 'neutral'" />
        <UButton v-if="!editing" type="button" color="neutral" variant="outline" :disabled="!hydrated || !!readOnly || !pricingAvailable || pricingInvalid" :label="t('platformCenterModules.edit')" @click="start" />
      </div>
      <UAlert v-if="readOnly && !awaitingState" color="neutral" variant="subtle" :title="t('platformCenterModules.readOnly')" :description="t(`platformCenterModules.blocked.${readOnly}`)" />
      <UAlert v-if="hold" :color="MOVING_HOLDS.includes(hold.reason) ? 'info' : 'warning'" variant="subtle" :title="t('platformCenterModules.hold.title')" :description="t(hold.refusal ? `platformCenterModules.hold.refusals.${hold.refusal}` : `platformCenterModules.hold.reasons.${hold.reason}`)" />
      <UAlert v-if="stale" color="warning" variant="subtle" :title="t('platformCenterModules.stale')" />
      <UAlert v-if="productsRead.isError.value || pricingInvalid" color="warning" variant="subtle" :title="t('platformCenterModules.pricingUnavailable')"><template #actions><UButton :label="t('platformCenterModules.retryPricing')" :disabled="!hydrated || busy" @click="productsRead.refetch()" /></template></UAlert>
      <p v-if="productsRead.isFetching.value" role="status" class="text-sm text-muted">{{ t('platformCenterModules.pricingLoading') }}</p>
      <p v-if="!registryAllowed || registryRead.isError.value" class="text-xs text-muted">{{ t('platformCenterModules.registryUnavailable') }}</p>
      <div v-show="!awaitingState" class="space-y-4"><CustomerModuleLine v-for="entry in visibleEntries" :key="`${subscription.id}:${entry.line.id}`" :line="entry.line" :application="entry.application" :delivered="matchingState?.applied?.features ?? null" :registry="registry" :selection="changes.get(entry.line.id)" :limit-edits="limitChanges.get(entry.line.id)" :limits-ambiguous="!!entry.application && limitsAmbiguous(entries, entry.application.id)" :pricing="plans.get(entry.line.id)" :prices="prices" :currency="subscription.currency" :editing="editing" :disabled="!hydrated || locked" @limit="(key, text) => limit(entry.line.id, key, text)" @change="keys => choose(entry.line.id, keys)" @price="price" /></div>
      <SharedEmptyState v-if="!entries.length" :title="t('platformCenterModules.noLines')" />
      <dl v-if="plans.size" class="flex flex-wrap gap-6 text-sm"><div><dt class="text-muted">{{ t('platformCenterModules.confirmedTotal') }}</dt><dd class="mt-1 font-semibold"><bdi>{{ money(subscription.amount) }}</bdi></dd></div><div v-if="editing"><dt class="text-muted">{{ t('platformCenterModules.draftTotal') }}</dt><dd class="mt-1 font-semibold"><bdi v-if="preview.valid">{{ money(preview.amount) }}</bdi><span v-else>{{ t('platformCenterModules.invalidPrice') }}</span></dd></div></dl>
      <div v-if="editing" class="space-y-3">
        <UFormField :label="t('platformCenterModules.reason')" required>
          <UTextarea v-model="reason" class="w-full" :rows="2" :maxlength="SUBSCRIPTION_REASON_MAX" :disabled="!hydrated || busy || stale || !!readOnly" />
        </UFormField>
        <UAlert v-if="removalBlocked" color="warning" variant="subtle" :title="t('platformCenterModules.removalBlocked')"><template #actions><UButton :label="t('platformCenterModules.retryRegistry')" :loading="registryRead.isFetching.value" :disabled="!hydrated || busy" @click="registryRead.refetch()" /></template></UAlert>
        <p v-if="failure" role="alert" class="text-sm text-error">{{ message }}</p>
        <SharedInlineConfirm v-if="confirm && removed.length && !removalBlocked" :title="t('platformCenterModules.confirmTitle')" :description="t('platformCenterModules.confirmHint')" :confirm-label="t('platformCenterModules.save')" :pending="busy" :disabled="!ready" @confirm="save" @cancel="confirm = false">
          <ul class="mt-2 list-disc space-y-2 ps-5 text-sm"><li v-for="item in removed" :key="item.id">{{ item.label }}<p v-if="item.warning" class="mt-1">{{ item.warning }}</p></li></ul>
        </SharedInlineConfirm>
        <SharedFormActions v-else>
          <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || busy" :label="t('app.cancel')" @click="close" />
          <UButton type="button" :disabled="!ready" :loading="busy" :label="t('platformCenterModules.save')" @click="removed.length ? confirm = true : save()" />
        </SharedFormActions>
      </div>
    </div>
  </SharedRecordSection>
</template>
