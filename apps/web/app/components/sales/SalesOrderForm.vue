<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { SALES_LIMITS, type CustomerPick, type SalesOrder } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { saveErrorMessage } from '@/utils/formFeedback'
import { salesFormField, salesRefusalKey, salesRefusalParams, type SalesOrderField } from '@/composables/sales/salesErrors'
import { emptySalesDraft, hasSalesDraftErrors, salesCreateBody, salesDraftFromOrder, salesDraftSnapshot, salesPatchBody, salesPaymentWithDefaultPercent, validateSalesDraft, type SalesDraftErrors, type SalesOrderDraft, type SalesPaymentDraft } from '@/composables/sales/salesOrderDraft'
import { useCreateSalesOrder, useUpdateSalesOrder } from '@/composables/sales/useSalesOrders'
import { useSalesSettings } from '@/composables/sales/useSalesSettings'
import SalesPaymentChoice from './SalesPaymentChoice.vue'
import SalesTemplatePicker from './SalesTemplatePicker.vue'
import { useSalesLinesEditor } from '@/composables/sales/useSalesLinesEditor'

// The create form of the route-backed panel and the edit page of a quotation: the customer, the salesperson (for a
// holder of the assign right), the validity date, the terms, how it asks to be paid (while the tenant can take payments)
// and the lines, or a quotation template that gives them (a new quotation only). The body carries no price and no tax;
// the server prices every product line. A refusal on a field is
// shown at that field, any other at the top.
const props = defineProps<{ order?: SalesOrder | null; backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [order: SalesOrder] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const canAssign = computed(() => can('sales.documents.assign'))
// The settings say whether the tenant can take payments (both payment values are absent otherwise) and what a new quotation starts with.
const settings = useSalesSettings(computed(() => can('sales.read')))
const paymentOffered = computed(() => settings.data.value?.payment_to_confirm !== undefined)
const defaultPercent = computed(() => settings.data.value?.prepayment_percent ?? 50)

const draft = ref<SalesOrderDraft>(emptySalesDraft())
const savedState = ref('')
const dirty = computed(() => savedState.value !== salesDraftSnapshot(draft.value))
// A refetch hands the form the same order again: it must not wipe what the user typed.
let initialised = false
watch(() => props.order, (order, previous) => {
  if (initialised && previous?.id === order?.id && dirty.value) return
  initialised = true
  draft.value = order ? salesDraftFromOrder(order) : emptySalesDraft()
  savedState.value = salesDraftSnapshot(draft.value)
}, { immediate: true })

// What the payment control shows: the quotation's own choice, else the tenant's default a new quotation will take.
const payment = computed<SalesPaymentDraft>({
  get: () => draft.value.payment ?? { mode: settings.data.value?.payment_to_confirm ?? 'off', percent: defaultPercent.value },
  // Switching to a percentage takes the tenant's default unless the draft already holds a percentage of its own.
  set: value => { draft.value.payment = salesPaymentWithDefaultPercent(value, draft.value.payment, defaultPercent.value) },
})

const checked = ref<SalesDraftErrors | null>(null)
const errors = computed<SalesDraftErrors>(() => checked.value ? validateSalesDraft(draft.value) : { customer: false, noLines: false, payment: false, lines: [] })
const formError = ref<unknown>(null)
const formHost = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
watch(draft, () => { formError.value = null }, { deep: true })
const refusedField = computed(() => salesFormField(formError.value))
const refusalMessage = computed(() => {
  if (!formError.value) return ''
  const key = salesRefusalKey(formError.value)
  return key ? t(key, salesRefusalParams(formError.value)) : saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain'))
})
const refusedLine = computed(() => refusedField.value?.kind === 'line' && refusedField.value.index < draft.value.lines.length
  ? { index: refusedField.value.index, field: refusedField.value.field, message: refusalMessage.value }
  : null)
const draftLines = computed({ get: () => draft.value.lines, set: lines => { draft.value.lines = lines } })
const lineErrors = computed(() => errors.value.lines)
const { editorProps: linesProps, pick: pickLineProduct } = useSalesLinesEditor(draftLines, lineErrors, refusedLine)
const headerError = (field: SalesOrderField) => refusedField.value?.kind === 'order' && refusedField.value.field === field ? refusalMessage.value : undefined
const alertVisible = computed(() => !!formError.value && !refusedLine.value && !(refusedField.value?.kind === 'order' && (refusedField.value.field !== 'salesperson_id' || canAssign.value)))

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!checked.value) return []
  const list: ErrorSummaryItem[] = []
  if (errors.value.customer) list.push({ field: 'sales-customer', message: t('sales.form.customerRequired') })
  if (errors.value.payment) list.push({ field: 'sales-payment', message: t('sales.form.payment.shareRequired') })
  if (errors.value.noLines) list.push({ field: 'sales-lines', message: t('sales.lines.errors.none') })
  errors.value.lines.forEach((lineErr, index) => {
    if (lineErr.product) list.push({ field: `sales-line-product-${index}`, message: t('sales.lines.errors.product') })
    if (lineErr.quantity) list.push({ field: `sales-line-quantity-${index}`, message: t('sales.lines.errors.quantity') })
    if (lineErr.discount) list.push({ field: `sales-line-discount-${index}`, message: t('sales.lines.errors.discount') })
    if (lineErr.name) list.push({ field: `sales-line-name-${index}`, message: t('sales.lines.errors.name') })
  })
  return list
})

const { mutateAsync: create, isPending: creating } = useCreateSalesOrder()
const { mutateAsync: update, isPending: updating } = useUpdateSalesOrder()
const pending = computed(() => creating.value || updating.value)
const off = computed(() => !hydrated.value || pending.value)

function customerChosen(customer: CustomerPick | null) { draft.value.customerName = customer?.name ?? '' }

let submitting = false
async function submit() {
  if (off.value || submitting) return
  checked.value = validateSalesDraft(draft.value)
  if (hasSalesDraftErrors(checked.value)) {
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
      ? await update({ id: props.order.id, patch: salesPatchBody(props.order, draft.value, canAssign.value, paymentOffered.value) })
      : await create(salesCreateBody(draft.value, canAssign.value, paymentOffered.value))
    savedState.value = salesDraftSnapshot(draft.value)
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
      <SharedErrorSummary ref="summaryRef" :title="t('sales.form.errorSummary')" :errors="summaryErrors" />
      <UAlert v-if="alertVisible" role="alert" color="error" variant="subtle" :title="t('sales.form.saveError')" :description="refusalMessage" data-testid="sales-form-error" />
      <SharedFormSection panel :title="t('sales.form.header')" :description="t('sales.form.headerHint')">
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField class="liwan-span-full" data-field="sales-customer" :label="t('sales.form.customer')" name="sales-customer" required :error="errors.customer ? t('sales.form.customerRequired') : headerError('customer_id')">
            <SharedCustomerPicker v-model="draft.customerId" :selected="draft.customerId ? { id: draft.customerId, name: draft.customerName } : null" :disabled="off" :aria-label="t('sales.form.customer')" @resolve="customerChosen" />
          </UFormField>
          <div class="liwan-auto-grid [--liwan-auto-grid-min:16rem]">
            <UFormField v-if="canAssign" :label="t('sales.form.salesperson')" name="sales-salesperson" :help="t('sales.form.salespersonHint')" :error="headerError('salesperson_id')">
              <SharedPersonPicker v-model="draft.salespersonId" value-key="user_id" endpoint="/api/v1/sales/salespeople" :known="props.order?.salesperson ? [props.order.salesperson] : []" :placeholder="t('sales.form.salespersonPlaceholder')" :disabled="off" data-testid="sales-salesperson" />
            </UFormField>
            <UFormField :label="t('sales.form.validity')" name="sales-validity" :help="props.order ? undefined : t('sales.form.validityHint')" :error="headerError('validity_date')">
              <SharedDateField v-model="draft.validityDate" :disabled="off" data-testid="sales-validity" />
            </UFormField>
          </div>
          <UFormField :label="t('sales.form.terms')" name="sales-terms" :help="props.order ? undefined : t('sales.form.termsHint')" :error="headerError('terms')">
            <UTextarea v-model="draft.terms" class="w-full" :rows="3" autoresize :maxlength="SALES_LIMITS.terms" :disabled="off" data-testid="sales-terms" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection v-if="paymentOffered" panel data-field="sales-payment" :title="t('sales.form.payment.title')" :description="t('sales.form.payment.hint')">
        <SalesPaymentChoice v-model="payment" :disabled="off" :percent-error="errors.payment ? t('sales.form.payment.shareRequired') : headerError('prepayment_percent')" />
      </SharedFormSection>
      <SharedFormSection panel data-field="sales-lines" :title="t('sales.form.lines')" :description="t(draft.templateId ? 'sales.templates.picker.linesFromTemplate' : 'sales.form.linesHint')">
        <SalesTemplatePicker v-if="!props.order" v-model="draft.templateId" :disabled="off" :error="headerError('template_id')" />
        <template v-if="!draft.templateId">
          <UAlert v-if="errors.noLines" role="alert" color="error" variant="subtle" :title="t('sales.lines.errors.none')" />
          <SharedLinesEditor v-model="draft.lines" v-bind="linesProps" :disabled="off" @pick="pickLineProduct" />
        </template>
      </SharedFormSection>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :icon="props.order ? undefined : 'i-lucide-plus'" :disabled="off" :loading="pending" :label="t(props.order ? 'app.saveChanges' : 'sales.form.create')" data-testid="sales-submit" />
      </SharedFormActions>
    </UForm>
  </div>
</template>
