<script setup lang="ts">
import { isInvalidLink } from '@/composables/paymentPay'

// Why a part of the statement portal could not be read: the link no longer works, the visitor asked too often, or the
// service did not answer. Only the last two can be tried again.
const props = defineProps<{ error: unknown; fetching?: boolean }>()
defineEmits<{ retry: [] }>()

const { t } = useI18n()
const hydrated = useHydrated()
const invalid = computed(() => props.error === null || isInvalidLink(props.error))
const state = computed(() => {
  const status = (props.error as { status?: unknown } | null)?.status
  return status === 429 ? 'busy' : 'unavailable'
})
</script>

<template>
  <UAlert v-if="invalid" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('payments.statement.invalidLink.title')" :description="t('payments.statement.invalidLink.body')" data-testid="statement-invalid" />
  <div v-else class="grid gap-(--liwan-gap-card)">
    <UAlert role="alert" color="warning" variant="subtle" :icon="state === 'busy' ? 'i-lucide-hourglass' : 'i-lucide-cloud-off'" :title="t(`payments.statement.${state}.title`)" :description="t(`payments.statement.${state}.body`)" :data-testid="`statement-${state}`" />
    <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="fetching" :disabled="!hydrated" :label="t('payments.pay.retry')" data-testid="statement-retry" @click="$emit('retry')" />
  </div>
</template>
