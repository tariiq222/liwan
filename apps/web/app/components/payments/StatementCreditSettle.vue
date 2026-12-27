<script setup lang="ts">
import { settleErrorKey, type StatementInvoiceLink } from '@/composables/paymentPay'
import { useSettleByCredit } from '@/composables/useStatement'

// An invoice the customer's credit covers: closing it is the customer's own word, never done by opening the page.
// Nothing is charged; the server applies the credit and the invoice is read again.
const props = defineProps<{ link: StatementInvoiceLink; refetch: () => Promise<unknown> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const settle = useSettleByCredit(() => props.link)
const failure = ref<string | null>(null)

async function settleInvoice() {
  if (!hydrated.value || settle.isPending.value) return
  failure.value = null
  try {
    await settle.mutateAsync(props.link.invoiceId)
  } catch (cause) {
    failure.value = t(settleErrorKey(cause))
  }
  // Read again after a refusal too: the credit may have been used, or the invoice paid, meanwhile.
  await props.refetch()
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <UAlert role="status" color="info" variant="subtle" icon="i-lucide-wallet" :title="t('payments.statement.settle.title')" :description="t('payments.statement.settle.body')" data-testid="pay-settleable" />
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="failure" data-testid="settle-error" />
    <UButton type="button" size="xl" class="w-full justify-center" icon="i-lucide-check" :loading="settle.isPending.value" :disabled="!hydrated" :label="t('payments.statement.settle.action')" data-testid="settle-submit" @click="settleInvoice" />
  </div>
</template>
