<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { saveErrorMessage } from '@/utils/formFeedback'
import type { SubscriptionReasonAction } from '@/composables/subscriptions/subscriptionsActions'
import { SUBSCRIPTION_REASON_MAX } from '@/composables/subscriptions/subscriptionsDraft'
import { subscriptionChangedPeriod, subscriptionFormField, subscriptionRefusalKey, subscriptionSettleRefusal } from '@/composables/subscriptions/subscriptionsErrors'
import { useSubscriptionAction, type SubscriptionActionRequest } from '@/composables/subscriptions/useSubscriptions'

// One of the seller's moves that needs a reason, asked inline on the record page: moving the first billing day, stopping or
// resuming the renewal, settling by hand (activate, cover) and ending. The reason is kept in the activity log. Ending says it is
// final. The server judges the state, so a refusal is shown in simple words here and nothing changes. `done` fires after the
// server accepted the move and the record is already replaced. A settlement names the period shown when the panel opened; if the
// server says that period changed, the panel can no longer be confirmed. A refusal whose reload closed the panel is a toast.
const props = defineProps<{ subscription: Subscription; kind: SubscriptionReasonAction | 'foundingEnd' }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const toast = useToast()
const { mutateAsync: run, isPending } = useSubscriptionAction()
const reason = ref('')
const day = ref<string | null>(null)
const failure = ref<unknown>(null)
// The panel's own finding, not a server refusal: the record has no period to settle, for a reason it does not say.
const NO_PERIOD = Symbol('no period')
// Read once: a refetch behind the open panel must not change which period the user is confirming.
const seenPeriod = props.subscription.settle_period
let closed = false
onBeforeUnmount(() => { closed = true })

const color = computed(() => props.kind === 'end' ? 'error' : 'primary')
const reasonReady = computed(() => reason.value.trim().length > 0)
// The first billing day must change, and it is never before today.
const dayReady = computed(() => props.kind !== 'foundingEnd' || (!!day.value && day.value !== props.subscription.founding_ends_on))
const changed = computed(() => subscriptionChangedPeriod(failure.value))
const periodDays = (start: string, end: string) => ({ start: formatDate(start), end: formatDate(end) })
const message = computed(() => {
  if (failure.value === NO_PERIOD) return t('subscriptions.errors.noSettlePeriod')
  const key = subscriptionRefusalKey(failure.value)
  if (!key) return saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
  const said = changed.value ? t(key, periodDays(changed.value.period_start, changed.value.period_end)) : t(key)
  // A refused settlement first names the period the request was about: the reason may be about another one.
  const refusal = subscriptionSettleRefusal(failure.value)
  return refusal ? `${t('subscriptions.errors.requestedPeriod', periodDays(refusal.requested_period_start, refusal.requested_period_end))} ${said}` : said
})
const refusedAt = computed(() => subscriptionFormField(failure.value))
watch([reason, day], () => { if (!changed.value) failure.value = null })

function request(): SubscriptionActionRequest {
  const id = props.subscription.id
  const trimmed = reason.value.trim()
  if (props.kind === 'foundingEnd') return { id, action: 'foundingEnd', body: { reason: trimmed, founding_ends_on: day.value! } }
  if (props.kind === 'activate' || props.kind === 'cover') return { id, action: props.kind, body: { reason: trimmed, ...seenPeriod! } }
  return { id, action: props.kind, body: { reason: trimmed } }
}

async function proceed() {
  if (isPending.value || changed.value || !reasonReady.value || !dayReady.value) return
  failure.value = null
  // A record with no period to settle cannot name one: nothing is sent.
  if ((props.kind === 'activate' || props.kind === 'cover') && !seenPeriod) {
    failure.value = NO_PERIOD
    return
  }
  try {
    await run(request())
    emit('done')
  } catch (error) {
    failure.value = error
    // The reload after a refusal can close the panel before the refusal gets here; without the toast it reads as success.
    if (closed) toast.add({ title: message.value, color: 'error' })
  }
}
</script>

<template>
  <SharedInlineConfirm
    :color="color"
    :title="t(`subscriptions.panels.${props.kind}.title`)"
    :description="t(`subscriptions.panels.${props.kind}.description`)"
    :confirm-label="t(`subscriptions.panels.${props.kind}.confirm`)"
    :pending="isPending"
    :disabled="!reasonReady || !dayReady || !!changed"
    :data-testid="`subscriptions-panel-${props.kind}`"
    @confirm="proceed"
    @cancel="emit('cancel')"
  >
    <div class="mt-3 grid gap-3">
      <UFormField v-if="props.kind === 'foundingEnd'" :label="t('subscriptions.panels.foundingEnd.date')" :help="t('subscriptions.panels.foundingEnd.dateHint')" :error="refusedAt === 'founding_ends_on' ? message : undefined" required>
        <SharedDateField v-model="day" :min-value="props.subscription.today" :disabled="isPending" data-testid="subscriptions-panel-date" />
      </UFormField>
      <UFormField :label="t('subscriptions.panels.reason')" :help="t('subscriptions.panels.reasonHint')" :error="refusedAt === 'reason' ? message : undefined" required>
        <UTextarea v-model="reason" class="w-full" :rows="2" autoresize :maxlength="SUBSCRIPTION_REASON_MAX" :disabled="isPending" data-testid="subscriptions-panel-reason" />
      </UFormField>
      <p v-if="failure && !refusedAt" role="alert" class="text-sm text-error" data-testid="subscriptions-panel-error">{{ message }}</p>
    </div>
  </SharedInlineConfirm>
</template>
