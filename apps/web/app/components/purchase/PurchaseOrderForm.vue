<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { PURCHASE_LIMITS, type CustomerPick, type PurchaseOrder } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { saveErrorMessage } from '@/utils/formFeedback'
import { purchaseFormField, purchaseRefusalKey, type PurchaseOrderField } from '@/composables/purchase/purchaseErrors'
import { emptyPurchaseDraft, hasPurchaseDraftErrors, purchaseCreateBody, purchaseDraftFromOrder, purchaseDraftSnapshot, purchaseLineAmount, purchasePatchBody, validatePurchaseDraft, type PurchaseDraftErrors, type PurchaseOrderDraft } from '@/composables/purchase/purchaseOrderDraft'
import { usePurchaseLinesEditor } from '@/composables/purchase/usePurchaseLinesEditor'
import { useCreatePurchaseOrder, useUpdatePurchaseOrder } from '@/composables/purchase/usePurchaseOrders'

// The create form of the route-backed panel and the edit page of a draft order: the vendor, the expected date, the vendor's
// reference, a note and the product lines with their quantity and, when typed, their price. A line left without a price takes
// the product's purchase price on the server; the body carries no tax and no discount. A refusal on a field is shown at that
// field, any other at the top. An edit sends the revision it read, so a change made meanwhile is refused instead of lost.
const props = defineProps<{ order?: PurchaseOrder | null; backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [order: PurchaseOrder] }>()
const { t } = useI18n()
const hydrated = useHydrated()

const draft = ref<PurchaseOrderDraft>(emptyPurchaseDraft())
const savedState = ref('')
const dirty = computed(() => savedState.value !== purchaseDraftSnapshot(draft.value))
// A refetch hands the form the same order again: it must not wipe what the user typed.
let initialised = false
watch(() => props.order, (order, previous) => {
  if (initialised && previous?.id === order?.id && dirty.value) return
  initialised = true
  draft.value = order ? purchaseDraftFromOrder(order) : emptyPurchaseDraft()
  savedState.value = purchaseDraftSnapshot(draft.value)
}, { immediate: true })

const checked = ref<PurchaseDraftErrors | null>(null)
const errors = computed<PurchaseDraftErrors>(() => checked.value ? validatePurchaseDraft(draft.value) : { vendor: false, noLines: false, lines: [] })
const formError = ref<unknown>(null)
const formHost = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
watch(draft, () => { formError.value = null }, { deep: true })
const refusedField = computed(() => purchaseFormField(formError.value))
const refusalMessage = computed(() => {
  if (!formError.value) return ''
  const key = purchaseRefusalKey(formError.value)
  return key ? t(key) : saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain'))
})
const refusedLine = computed(() => refusedField.value?.kind === 'line' && refusedField.value.index < draft.value.lines.length
  ? { index: refusedField.value.index, field: refusedField.value.field, message: refusalMessage.value }
  : null)
// A refused vendor or product of a non-422 answer names no field: the product refusal is shown on the lines, the vendor one at the vendor.
const headerError = (field: PurchaseOrderField) => refusedField.value?.kind === 'order' && refusedField.value.field === field ? refusalMessage.value : undefined
const vendorRefusal = computed(() => headerError('vendor_id') ?? (purchaseRefusalKey(formError.value) === 'purchase.errors.vendor_unavailable' ? refusalMessage.value : undefined))
const alertVisible = computed(() => !!formError.value && !refusedLine.value && !(refusedField.value?.kind === 'order' && refusedField.value.field !== 'lines') && !vendorRefusal.value)

const draftLines = computed({ get: () => draft.value.lines, set: lines => { draft.value.lines = lines } })
const lineErrors = computed(() => errors.value.lines)
const currency = computed(() => props.order?.currency.name ?? null)
const { editorProps: linesProps, pick: pickLineProduct, money } = usePurchaseLinesEditor(draftLines, lineErrors, refusedLine, currency)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!checked.value) return []
  const list: ErrorSummaryItem[] = []
  if (errors.value.vendor) list.push({ field: 'purchase-vendor', message: t('purchase.form.vendorRequired') })
  if (errors.value.noLines) list.push({ field: 'purchase-lines', message: t('purchase.lines.errors.none') })
  errors.value.lines.forEach((lineErr, index) => {
    if (lineErr.product) list.push({ field: `purchase-line-product-${index}`, message: t('purchase.lines.errors.product') })
    if (lineErr.quantity) list.push({ field: `purchase-line-quantity-${index}`, message: t('purchase.lines.errors.quantity') })
    if (lineErr.priceUnit) list.push({ field: `purchase-line-price-${index}`, message: t('purchase.lines.errors.priceUnit') })
  })
  return list
})

const { mutateAsync: create, isPending: creating } = useCreatePurchaseOrder()
const { mutateAsync: update, isPending: updating } = useUpdatePurchaseOrder()
const pending = computed(() => creating.value || updating.value)
const off = computed(() => !hydrated.value || pending.value)

function vendorChosen(vendor: CustomerPick | null) { draft.value.vendorName = vendor?.name ?? '' }
const lineAmountText = (line: PurchaseOrderDraft['lines'][number]) => {
  const amount = purchaseLineAmount(line)
  return amount === null ? '—' : money(amount)
}

let submitting = false
async function submit() {
  if (off.value || submitting) return
  checked.value = validatePurchaseDraft(draft.value)
  if (hasPurchaseDraftErrors(checked.value)) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formHost.value && first && focusFormField(formHost.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  submitting = true
  formError.value = null
  try {
    const saved = props.order
      ? await update({ id: props.order.id, patch: purchasePatchBody(props.order, draft.value) })
      : await create(purchaseCreateBody(draft.value))
    savedState.value = purchaseDraftSnapshot(draft.value)
    emit('saved', saved)
  } catch (error) {
    formError.value = error
  } finally { submitting = false }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <div ref="formHost">
    <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
      <SharedErrorSummary ref="summaryRef" :title="t('purchase.form.errorSummary')" :errors="summaryErrors" />
      <UAlert v-if="alertVisible" role="alert" color="error" variant="subtle" :title="t('purchase.form.saveError')" :description="refusalMessage" data-testid="purchase-form-error" />
      <SharedFormSection panel :title="t('purchase.form.header')" :description="t('purchase.form.headerHint')">
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField class="liwan-span-full" data-field="purchase-vendor" :label="t('purchase.form.vendor')" name="purchase-vendor" required :error="errors.vendor ? t('purchase.form.vendorRequired') : vendorRefusal">
            <SharedCustomerPicker v-model="draft.vendorId" :selected="draft.vendorId ? { id: draft.vendorId, name: draft.vendorName } : null" :disabled="off" :aria-label="t('purchase.form.vendor')" @resolve="vendorChosen" />
          </UFormField>
          <div class="liwan-auto-grid [--liwan-auto-grid-min:16rem]">
            <UFormField :label="t('purchase.form.expectedDate')" name="purchase-expected-date" :error="headerError('expected_date')">
              <SharedDateField v-model="draft.expectedDate" :disabled="off" data-testid="purchase-expected-date" />
            </UFormField>
            <UFormField :label="t('purchase.form.vendorReference')" name="purchase-vendor-reference" :help="t('purchase.form.vendorReferenceHint')" :error="headerError('vendor_reference')">
              <UInput v-model="draft.vendorReference" class="w-full" :maxlength="PURCHASE_LIMITS.vendorReference" :disabled="off" data-testid="purchase-vendor-reference" />
            </UFormField>
          </div>
          <UFormField :label="t('purchase.form.note')" name="purchase-note" :error="headerError('note')">
            <UTextarea v-model="draft.note" class="w-full" :rows="3" autoresize :maxlength="PURCHASE_LIMITS.note" :disabled="off" data-testid="purchase-note" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection panel data-field="purchase-lines" :title="t('purchase.form.lines')" :description="t('purchase.form.linesHint')">
        <UAlert v-if="errors.noLines" role="alert" color="error" variant="subtle" :title="t('purchase.lines.errors.none')" />
        <SharedLinesEditor v-model="draft.lines" v-bind="linesProps" :disabled="off" @pick="pickLineProduct">
          <template #extra="{ line, index, disabled, patch }">
            <div class="liwan-auto-grid [--liwan-auto-grid-min:10rem]">
              <UFormField :data-field="`purchase-line-price-${index}`" :label="t('purchase.lines.unitPrice')" :help="t('purchase.lines.unitPriceHint')" :error="linesProps.errors[index]?.priceUnit">
                <UInput :model-value="line.priceUnit" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :placeholder="t('purchase.lines.priceFromProduct')" :disabled="disabled" :aria-label="`${t('purchase.lines.line')} ${index + 1}: ${t('purchase.lines.unitPrice')}`" :data-testid="`purchase-line-price-${index}`" @update:model-value="value => patch({ priceUnit: String(value) })" />
              </UFormField>
              <UFormField :label="t('purchase.lines.amount')">
                <p class="py-1.5 text-sm font-semibold text-highlighted tabular-nums" :data-testid="`purchase-line-amount-${index}`"><bdi dir="ltr">{{ lineAmountText(line) }}</bdi></p>
              </UFormField>
            </div>
          </template>
        </SharedLinesEditor>
      </SharedFormSection>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :icon="props.order ? undefined : 'i-lucide-plus'" :disabled="off" :loading="pending" :label="t(props.order ? 'app.saveChanges' : 'purchase.form.create')" data-testid="purchase-submit" />
      </SharedFormActions>
    </UForm>
  </div>
</template>
