<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { PlatformFeatureListSchema, SubscriptionLineSchema, SubscriptionSchema, SubscriptionSetLinesSchema, type Subscription } from '@liwan/contracts'
import type { PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'
import { useSubscriptionAction } from '~/composables/subscriptions/useSubscriptions'
import { SUBSCRIPTION_REASON_MAX } from '~/composables/subscriptions/subscriptionsDraft'
import { saveErrorMessage } from '~/utils/formFeedback'
import CustomerModuleLine from './CustomerModuleLine.vue'
import { moduleApplication, moduleChoice, moduleClosure, moduleContractSupported, moduleDraftLines, moduleReadOnlyReason, moduleRegistry, moduleSubscriptionCurrent } from './moduleChoices'

const props = defineProps<{ subscription: Subscription; state: PlatformSubscriptionState | null }>()
const emit = defineEmits<{ saved: [] }>()
const { t, locale } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const hydrated = useHydrated()
const mutation = useSubscriptionAction()
const registryRead = useQuery({
  queryKey: computed(() => ['platform-center', 'module-features', me.value?.id, me.value?.company.id]),
  enabled: computed(() => can('settings.company.read')),
  queryFn: () => $api('/api/v1/platform/features', { schema: PlatformFeatureListSchema }),
  staleTime: 60_000,
})
// Each mounted session owns its query client. Revocation hides cached registry data immediately.
const registry = computed(() => can('settings.company.read') && registryRead.isSuccess.value ? registryRead.data.value?.items ?? [] : [])
const supported = computed(() => props.subscription.lines.length > 0 && moduleContractSupported(SubscriptionLineSchema, SubscriptionSetLinesSchema, { ...props.subscription.lines[0]! }))
const baseReadOnly = computed(() => moduleReadOnlyReason(props.subscription, props.state, can('subscriptions.manage'), supported.value))
const matchingState = computed(() => props.state?.subscription_id === props.subscription.id && props.state.revision === props.subscription.revision ? props.state : null)
const entries = computed(() => props.subscription.lines.map(line => ({ line, application: moduleApplication(line, matchingState.value) })))
const readOnly = computed(() => baseReadOnly.value ?? (entries.value.some(({ line, application }) => {
  if (!application?.modules.length) return false
  const choice = moduleChoice(line)
  return choice.mode !== 'unsupported' && moduleClosure(choice.mode === 'whole' ? application.modules.map(module => module.key) : choice.keys, application.modules) !== null
}) ? null : 'modules'))
const editing = ref(false)
const changes = ref(new Map<number, string[]>())
const reason = ref('')
const confirm = ref(false)
const busy = ref(false)
const failure = ref<unknown>(null)
const stale = ref(false)
let baseline = ''
let owner = 0
function fingerprint() {
  const state = props.state
  return JSON.stringify([props.subscription.id, props.subscription.customer.id, props.subscription.revision, props.subscription.status, props.subscription.lines, props.subscription.charges.map(charge => charge.invoice_id), state && [state.subscription_id, state.revision, state.source, state.mapping_available, state.product_lines, state.module_catalog]])
}
const dirty = computed(() => changes.value.size > 0 || Boolean(reason.value.trim()))
const ready = computed(() => hydrated.value && !busy.value && !stale.value && !readOnly.value && changes.value.size > 0 && reason.value.trim().length > 0 && reason.value.trim().length <= SUBSCRIPTION_REASON_MAX)
const message = computed(() => saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain')))
const removed = computed(() => entries.value.flatMap(({ line, application }) => {
  if (!application || !changes.value.has(line.id)) return []
  const chosen = moduleChoice(line)
  const before = chosen.mode === 'whole' ? application.modules.map(module => module.key) : chosen.keys
  const labels = moduleRegistry(application.modules, registry.value).labels
  return before.filter(key => !changes.value.get(line.id)!.includes(key)).map(key => ({ id: `${line.id}:${key}`, label: labels[key]?.[locale.value === 'ar' ? 'ar' : 'en'] ?? t('platformCenterModules.unknownModule', { key }) }))
}))
watch([() => props.subscription.id, () => props.subscription.customer.id, () => me.value?.id, () => me.value?.company.id, () => can('subscriptions.manage')], () => { owner++; close(); busy.value = false })
watch(() => fingerprint(), value => { if (editing.value && baseline !== value) stale.value = true })
onBeforeUnmount(() => { owner++ })
function close() { editing.value = false; changes.value = new Map(); reason.value = ''; confirm.value = false; failure.value = null; stale.value = false }
function start() { if (!hydrated.value || readOnly.value || busy.value) return; close(); baseline = fingerprint(); editing.value = true }
function choose(lineId: number, keys: string[]) {
  if (!editing.value || busy.value || stale.value || readOnly.value) return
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
async function save() {
  if (!ready.value || fingerprint() !== baseline || (removed.value.length > 0 && !confirm.value)) return
  const token = owner
  const subscription = props.subscription
  busy.value = true
  failure.value = null
  try {
    // The lines endpoint replaces all rows. Re-read before sending to refuse a revision already changed since this draft opened.
    const latest = await $api(`/api/v1/subscriptions/${subscription.id}`, { schema: SubscriptionSchema })
    if (token !== owner || !can('subscriptions.manage')) return
    if (fingerprint() !== baseline || !moduleSubscriptionCurrent(subscription, latest)) { stale.value = true; return }
    const body = SubscriptionSetLinesSchema.parse({ reason: reason.value.trim(), lines: moduleDraftLines(subscription.lines, changes.value) })
    const saved = await mutation.mutateAsync({ id: subscription.id, action: 'lines', body })
    if (token !== owner || !can('subscriptions.manage') || props.subscription.id !== subscription.id || props.subscription.customer.id !== subscription.customer.id || saved.id !== subscription.id || saved.customer.id !== subscription.customer.id) return
    close()
    emit('saved')
  } catch (error) { if (token === owner) failure.value = error }
  finally { if (token === owner) busy.value = false }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterModules.title')" :description="t('platformCenterModules.hint')" data-testid="customer-modules">
    <SharedUnsavedChanges :dirty="dirty || busy" guard-route-updates />
    <div class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <SharedStatusBadge :label="t(`platformCenterModules.status.${subscription.status}`)" :tone="subscription.status === 'active' ? 'success' : 'neutral'" />
        <UButton v-if="!editing" type="button" color="neutral" variant="outline" :disabled="!hydrated || !!readOnly" :label="t('platformCenterModules.edit')" @click="start" />
      </div>
      <UAlert v-if="readOnly" color="neutral" variant="subtle" :title="t('platformCenterModules.readOnly')" :description="t(`platformCenterModules.blocked.${readOnly}`)" />
      <UAlert v-if="stale" color="warning" variant="subtle" :title="t('platformCenterModules.stale')" />
      <p v-if="!can('settings.company.read') || registryRead.isError.value" class="text-xs text-muted">{{ t('platformCenterModules.registryUnavailable') }}</p>
      <CustomerModuleLine v-for="entry in entries" :key="`${subscription.id}:${entry.line.id}`" :line="entry.line" :application="entry.application" :delivered="matchingState?.applied?.features ?? null" :registry="registry" :selection="changes.get(entry.line.id)" :editing="editing" :disabled="!hydrated || busy || stale || !!readOnly" @change="keys => choose(entry.line.id, keys)" />
      <SharedEmptyState v-if="!entries.length" :title="t('platformCenterModules.noLines')" />
      <div v-if="editing" class="space-y-3">
        <UFormField :label="t('platformCenterModules.reason')" required>
          <UTextarea v-model="reason" class="w-full" :rows="2" :maxlength="SUBSCRIPTION_REASON_MAX" :disabled="!hydrated || busy || stale || !!readOnly" />
        </UFormField>
        <p v-if="failure" role="alert" class="text-sm text-error">{{ message }}</p>
        <SharedInlineConfirm v-if="confirm && removed.length" :title="t('platformCenterModules.confirmTitle')" :description="t('platformCenterModules.confirmHint')" :confirm-label="t('platformCenterModules.save')" :pending="busy" :disabled="!ready" @confirm="save" @cancel="confirm = false">
          <ul class="mt-2 list-inside list-disc text-sm"><li v-for="item in removed" :key="item.id">{{ item.label }}</li></ul>
        </SharedInlineConfirm>
        <SharedFormActions v-else>
          <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || busy" :label="t('app.cancel')" @click="close" />
          <UButton type="button" :disabled="!ready" :loading="busy" :label="t('platformCenterModules.save')" @click="removed.length ? confirm = true : save()" />
        </SharedFormActions>
      </div>
    </div>
  </SharedRecordSection>
</template>
