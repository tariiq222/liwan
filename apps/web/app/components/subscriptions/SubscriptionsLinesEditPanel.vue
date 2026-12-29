<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { SUBSCRIPTION_REASON_MAX, hasLineErrors, subscriptionLineErrors, subscriptionLinesBody, subscriptionLinesDraft, subscriptionLinesReview, type SubscriptionLineDraft, type SubscriptionLineErrors } from '@/composables/subscriptions/subscriptionsDraft'
import { subscriptionFormField, subscriptionRefusalKey } from '@/composables/subscriptions/subscriptionsErrors'
import { useSubscriptionAction } from '@/composables/subscriptions/useSubscriptions'
import SubscriptionsLinesEditor from './SubscriptionsLinesEditor.vue'

// Edits the lines of a subscription. The lines are replaced as a whole: what the editor holds is what the subscription
// has afterwards, so a line taken out is removed and a price left blank on a new line is read from its product. While the
// subscription is active the change bills from the next period; an invoice already made keeps its lines. The reason is
// kept in the activity log with every change it caused.
const props = defineProps<{ subscription: Subscription }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: run, isPending } = useSubscriptionAction()
const lines = ref<SubscriptionLineDraft[]>(subscriptionLinesDraft(props.subscription))
const review = subscriptionLinesReview(props.subscription)
const stale = ref(false)
const reason = ref('')
const failure = ref<unknown>(null)
const checked = ref(false)

const errors = computed<SubscriptionLineErrors>(() => checked.value ? subscriptionLineErrors(lines.value) : [])
const message = computed(() => {
  const key = subscriptionRefusalKey(failure.value)
  return key ? t(key) : saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
})
const refusedAt = computed(() => subscriptionFormField(failure.value))
const ready = computed(() => reason.value.trim().length > 0)
watch([lines, reason], () => { if (!stale.value) failure.value = null }, { deep: true })

async function save() {
  if (!hydrated.value || isPending.value || stale.value || !ready.value) return
  checked.value = true
  if (hasLineErrors(subscriptionLineErrors(lines.value))) return
  failure.value = null
  try {
    await run({ id: props.subscription.id, action: 'lines', body: { ...review, reason: reason.value.trim(), lines: subscriptionLinesBody(lines.value) } })
    emit('done')
  } catch (error) { failure.value = error; if ((error as { status?: number }).status === 409) stale.value = true }
}
</script>

<template>
  <SharedSubCard data-testid="subscriptions-panel-lines">
    <form class="grid gap-3" @submit.prevent="save">
      <p class="text-sm font-semibold text-highlighted">{{ t('subscriptions.panels.lines.title') }}</p>
      <p class="text-sm text-muted">{{ t(props.subscription.status === 'active' ? 'subscriptions.panels.lines.activeHint' : 'subscriptions.panels.lines.description') }}</p>
      <SubscriptionsLinesEditor v-model="lines" :errors="errors" :disabled="isPending" />
      <UFormField :label="t('subscriptions.panels.reason')" :help="t('subscriptions.panels.reasonHint')" :error="refusedAt === 'reason' ? message : undefined" required>
        <UTextarea v-model="reason" class="w-full" :rows="2" autoresize :maxlength="SUBSCRIPTION_REASON_MAX" :disabled="isPending" data-testid="subscriptions-panel-reason" />
      </UFormField>
      <p v-if="failure && refusedAt !== 'reason'" role="alert" class="text-sm text-error" data-testid="subscriptions-panel-error">{{ message }}</p>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :disabled="isPending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" color="primary" :loading="isPending" :disabled="!hydrated || stale || !ready" :label="t('subscriptions.panels.lines.confirm')" data-testid="subscriptions-panel-lines-save" />
      </SharedFormActions>
    </form>
  </SharedSubCard>
</template>
