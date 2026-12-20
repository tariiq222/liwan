<script setup lang="ts">
import type { PurchaseOrder } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { purchaseRefusalKey } from '@/composables/purchase/purchaseErrors'
import { hasReceiveErrors, receiveBody, receiveDraftFor, validateReceive, type PurchaseReceiveLineDraft } from '@/composables/purchase/purchaseReceiveDraft'
import { useReceivePurchaseOrder } from '@/composables/purchase/usePurchaseOrders'

// The inline receipt of a confirmed order: one row per line with something still to receive, each starting at its whole
// remainder. A quantity of zero leaves the line out; more than the remainder is refused here and by the server. The order
// answers as saved, and the page closes the panel: its `receive` action says whether anything is still to come.
const props = defineProps<{ order: PurchaseOrder }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const lines = ref<PurchaseReceiveLineDraft[]>(receiveDraftFor(props.order))
const checked = ref(false)
const failure = ref<unknown>(null)
const errors = computed(() => validateReceive(lines.value))
const showErrors = computed(() => checked.value && hasReceiveErrors(errors.value))
const message = computed(() => {
  const key = purchaseRefusalKey(failure.value)
  return key ? t(key) : saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
})
const number = (value: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value, { numberingSystem: 'latn' }).format(value)
watch(lines, () => { failure.value = null }, { deep: true })

const { mutateAsync: receive, isPending } = useReceivePurchaseOrder()
const off = computed(() => !hydrated.value || isPending.value)
async function submit() {
  if (off.value) return
  checked.value = true
  if (hasReceiveErrors(errors.value)) return
  failure.value = null
  try {
    await receive({ id: props.order.id, receipt: receiveBody(props.order, lines.value) })
    emit('done')
  } catch (error) { failure.value = error }
}
function setQuantity(index: number, value: string | number) {
  lines.value = lines.value.map((line, at) => at === index ? { ...line, quantity: String(value) } : line)
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('purchase.receive.title')" :description="t('purchase.receive.hint')" data-testid="purchase-receive-panel">
    <form class="flex flex-col gap-3" novalidate @submit.prevent="submit">
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t('purchase.receive.error')" :description="message" data-testid="purchase-receive-error" />
      <UAlert v-if="showErrors && errors.nothing" role="alert" color="error" variant="subtle" :title="t('purchase.receive.errors.nothing')" data-testid="purchase-receive-nothing" />
      <p v-if="!lines.length" class="text-sm text-muted">{{ t('purchase.receive.nothingLeft') }}</p>
      <ul v-else class="flex flex-col divide-y divide-default">
        <li v-for="(line, index) in lines" :key="line.lineId" class="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 py-2" :data-testid="`purchase-receive-line-${index}`">
          <div class="min-w-0 flex-1">
            <p class="text-sm font-medium text-highlighted">{{ line.productName }}</p>
            <p class="text-xs text-muted">
              {{ t('purchase.receive.remaining') }} <bdi dir="ltr" class="tabular-nums">{{ number(line.remaining) }}</bdi> <bdi>{{ line.unit ?? '' }}</bdi>
              ({{ t('purchase.receive.ofOrdered', { ordered: number(line.ordered) }) }})
            </p>
          </div>
          <UFormField :label="t('purchase.receive.quantity')" :error="showErrors && errors.lines[index] ? t('purchase.receive.errors.quantity', { max: number(line.remaining) }) : undefined">
            <UInput :model-value="line.quantity" dir="ltr" inputmode="decimal" class="w-36 tabular-nums" :disabled="off" :aria-label="`${line.productName}: ${t('purchase.receive.quantity')}`" :data-testid="`purchase-receive-quantity-${index}`" @update:model-value="value => setQuantity(index, value)" />
          </UFormField>
        </li>
      </ul>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :disabled="off" :label="t('app.cancel')" data-testid="purchase-receive-cancel" @click="emit('cancel')" />
        <UButton type="submit" color="primary" icon="i-lucide-package-check" :disabled="off || !lines.length" :loading="isPending" :label="t('purchase.receive.submit')" data-testid="purchase-receive-submit" />
      </SharedFormActions>
    </form>
  </SharedRecordSection>
</template>
