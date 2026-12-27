<script setup lang="ts">
import type { SubscriptionCancellation } from '@liwan/commercial-contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { dayBefore } from '@/utils/subscription'
const props = defineProps<{ cancellation: SubscriptionCancellation | null; cancellable: boolean; renewalOn: string | null; canManage: boolean; vendorSupport?: boolean; pending?: boolean; hydrated?: boolean; error?: string }>()
const emit = defineEmits<{ cancel: [reason: string | undefined]; resume: [] }>()
const { t } = useI18n()
const confirming = ref(false)
const reason = ref('')
const effectiveOn = computed(() => props.cancellation?.effective_on ?? props.renewalOn)
const endDate = computed(() => formatDate(effectiveOn.value, 'Asia/Riyadh'))
const lastDay = computed(() => (effectiveOn.value ? formatDate(dayBefore(effectiveOn.value), 'Asia/Riyadh') : ''))
const blocked = computed(() => props.pending || props.hydrated === false)
function submitCancel() {
  if (blocked.value) return
  emit('cancel', reason.value.trim() || undefined)
}
watch(() => props.cancellation, (value) => {
  if (value) { confirming.value = false; reason.value = '' }
})
</script>
<template>
  <div class="space-y-3" data-slot="cancel-panel">
    <template v-if="cancellation">
      <p class="text-sm text-muted">{{ t(`subscription.cancel.${vendorSupport ? 'supportRequestedBy' : 'requestedBy'}.${cancellation.requested_by}`, { date: formatDate(cancellation.requested_at, 'Asia/Riyadh') }) }}</p>
      <p v-if="!canManage" class="text-sm text-muted">{{ t(vendorSupport ? 'subscription.support.title' : 'subscription.cancel.readOnly') }}</p>
      <UButton v-else :disabled="blocked" :loading="pending" @click="emit('resume')">{{ t('subscription.cancel.resume') }}</UButton>
    </template>
    <template v-else-if="cancellable">
      <p v-if="!vendorSupport" class="text-sm text-muted">{{ t('subscription.cancel.intro', { date: endDate }) }}</p>
      <p v-if="!canManage" class="text-sm text-muted">{{ t(vendorSupport ? 'subscription.support.title' : 'subscription.cancel.readOnly') }}</p>
      <UButton v-else-if="!confirming" color="neutral" variant="outline" :disabled="blocked" @click="confirming = true">{{ t('subscription.cancel.open') }}</UButton>
      <SharedInlineConfirm
        v-else
        data-slot="cancel-confirm"
        :title="t('subscription.cancel.confirmTitle')"
        :confirm-label="t('subscription.cancel.confirm')"
        :cancel-label="t('subscription.cancel.keep')"
        :pending="pending"
        :disabled="blocked"
        @confirm="submitCancel"
        @cancel="confirming = false"
      >
        <div class="mt-3 space-y-3">
          <ul class="list-disc space-y-1 ps-5 text-sm">
            <li>{{ t('subscription.cancel.keeps', { lastDay }) }}</li>
            <li>{{ t('subscription.cancel.after', { date: endDate }) }}</li>
            <li>{{ t('subscription.cancel.noRefund') }}</li>
            <li>{{ t('subscription.cancel.resumeAnytime', { date: endDate }) }}</li>
          </ul>
          <UFormField :label="t('subscription.cancel.reasonLabel')"><UTextarea v-model="reason" :maxlength="1000" :rows="2" :disabled="blocked" class="w-full" /></UFormField>
        </div>
      </SharedInlineConfirm>
    </template>
    <UAlert v-if="error" color="error" variant="subtle" role="alert" :title="error" />
  </div>
</template>
