<script setup lang="ts">
import { daysBetween, riyadhDate, type SubscriptionView } from '@liwan/commercial-contracts'
import { latinDigits } from '@/utils/digits'
import { commercialErrorKey } from '@/utils/vendorCommercial'
import { reopensTrial, trialEndAfter } from '@/utils/vendorSubscriptions'
import { formatBusinessDate } from '@/utils/vendorTime'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
const props = defineProps<{ subscription: SubscriptionView }>()
const emit = defineEmits<{ done: [] }>()
const { t } = useI18n(); const { can } = useVendorContext(); const api = useVendorSubscriptions(); const hydrated = useHydrated()
const open = ref(false); const days = ref('7'); const reason = ref('')
const busy = ref(false); const failure = ref<string | undefined>()
// Days remain only while the trial runs: an ended one has none, whatever date its end holds.
const daysLeft = computed(() => (props.subscription.state === 'trialing' && props.subscription.trial_ends_at ? Math.max(0, daysBetween(riyadhDate(new Date()), riyadhDate(new Date(props.subscription.trial_ends_at)))) : null))
// A read-only or cancelled account gets its trial back; a running one gets more days. The control plane counts from the old end, or from now when it has passed.
const reopening = computed(() => reopensTrial(props.subscription))
const actionKey = computed(() => (reopening.value ? 'reopen' : 'extend'))
// Time cannot be given while the customer owes for a period it used (`used_period_unpaid`), and a stopped or ended trial cannot be reopened once a period was paid:
// the panel names which of the two it is instead of going silent.
const blockedReason = computed<'usedPeriod' | 'paidPeriod' | null>(() => {
  if (props.subscription.used_period_unpaid) return 'usedPeriod'
  return props.subscription.state !== 'trialing' && props.subscription.trial_reopenable !== true ? 'paidPeriod' : null
})
const dayCount = computed(() => { const n = Number(latinDigits(days.value)); return Number.isInteger(n) && n >= 1 && n <= 365 ? n : null })
const oldEnd = computed(() => props.subscription.trial_ends_at)
const newEnd = computed(() => (dayCount.value === null ? null : trialEndAfter(oldEnd.value, dayCount.value)))
const valid = computed(() => reason.value.trim().length >= 3 && dayCount.value !== null)
const blocked = computed(() => !hydrated.value || busy.value || !can('vendor.subscriptions.manage'))
function choose() { open.value = true; reason.value = ''; failure.value = undefined }
function close() { open.value = false; reason.value = ''; failure.value = undefined }
async function perform() {
  if (blocked.value || !valid.value) return
  busy.value = true; failure.value = undefined
  try {
    await api.extendTrial(props.subscription.id, { days: dayCount.value!, reason: reason.value.trim() })
    open.value = false; reason.value = ''; emit('done')
  } catch (cause) { failure.value = t(commercialErrorKey(cause)) } finally { busy.value = false }
}
</script>
<template>
  <SharedRecordSection variant="panel" :title="t('vendor.customers.trial.title')">
    <dl class="grid gap-2 text-sm sm:grid-cols-3" data-testid="trial-facts">
      <div><dt class="text-muted">{{ t('vendor.customers.trial.ends') }}</dt><dd><bdi dir="ltr">{{ oldEnd ? formatBusinessDate(oldEnd) : '—' }}</bdi></dd></div>
      <div v-if="daysLeft !== null"><dt class="text-muted">{{ t('vendor.customers.trial.remaining') }}</dt><dd class="tabular-nums">{{ daysLeft }}</dd></div>
      <div><dt class="text-muted">{{ t('vendor.customers.trial.state') }}</dt><dd>{{ t(`vendor.customers.trial.states.${subscription.state}`) }}</dd></div>
    </dl>
    <UAlert v-if="failure && !open" class="mt-3" color="error" variant="subtle" :title="failure" />
    <p v-if="blockedReason" class="mt-3 text-sm text-muted" data-testid="trial-not-reopenable">{{ t(`vendor.customers.trial.blocked.${blockedReason}`) }}</p>
    <template v-else-if="!open">
      <div class="mt-4 flex flex-wrap gap-2">
        <UButton color="neutral" variant="outline" :disabled="blocked" data-testid="trial-extend" @click="choose">{{ t(`vendor.customers.trial.${actionKey}`) }}</UButton>
      </div>
      <p v-if="!can('vendor.subscriptions.manage')" class="mt-2 text-sm text-muted">{{ t('vendor.customers.trial.readOnly') }}</p>
    </template>
    <SharedInlineConfirm v-else-if="open" color="primary" :title="t(`vendor.customers.trial.${actionKey}`)" :description="t(`vendor.customers.trial.${actionKey}Hint`)" :confirm-label="t(`vendor.customers.trial.${actionKey}`)" :pending="busy" :disabled="blocked || !valid" @confirm="perform" @cancel="close">
      <div class="mt-3 space-y-4">
        <UFormField :label="t('vendor.customers.trial.days')" required><UInput v-model="days" inputmode="numeric" dir="ltr" class="w-full sm:w-40" :disabled="blocked" /></UFormField>
        <dl class="grid gap-2 text-sm sm:grid-cols-2" data-testid="trial-dates">
          <div><dt class="text-muted">{{ t('vendor.customers.trial.oldEnd') }}</dt><dd><bdi dir="ltr">{{ oldEnd ? formatBusinessDate(oldEnd) : '—' }}</bdi></dd></div>
          <div><dt class="text-muted">{{ t('vendor.customers.trial.newEnd') }}</dt><dd class="font-medium"><bdi dir="ltr">{{ newEnd ? formatBusinessDate(newEnd) : '—' }}</bdi></dd></div>
        </dl>
        <UFormField :label="t('vendor.customers.trial.reason')" required><UTextarea v-model="reason" :maxlength="1000" class="w-full" :disabled="blocked" /></UFormField>
        <UAlert v-if="failure" color="error" variant="subtle" role="alert" :title="failure" />
      </div>
    </SharedInlineConfirm>
  </SharedRecordSection>
</template>
