<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { INVOICE_KINDS, type FinanceMoveType } from './invoiceKinds'
import {
  applyLineProduct,
  buildInvoiceCreate,
  buildInvoicePatch,
  emptyInvoiceDraft,
  hasInvoiceErrors,
  invoiceDraftDirty,
  offersAssetProfile,
  offersProduct,
  lineSubtotal,
  newLine,
  validateInvoiceDraft,
  type InvoiceFormDraft,
} from './invoiceLines'
import { formatAmount } from './formatAmount'
import InvoiceLineProduct from './InvoiceLineProduct.vue'
import PartnerPicker from './PartnerPicker.vue'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from './invoiceErrors'
import { useCreateFinanceInvoice, usePatchFinanceInvoice } from '@/composables/finance/useFinanceInvoices'
import { useSetupPaymentTerms, useSetupTaxes } from '@/composables/finance/useFinanceRecords'
import { useFinanceAssetProfiles } from '@/composables/finance/useFinanceAssets'

// The editor of a document: the create panel (a new draft) and the record page's edit mode (the draft's header and
// lines; the lines sent replace the draft's lines). Numbers stay as typed until validated; taxes follow the account's
// defaults unless a line says "no tax".
const props = defineProps<{
  moveType: FinanceMoveType
  backTo: RouteLocationRaw
  /** The draft being edited; omitted when a new document is created. */
  recordId?: number
  initial?: InvoiceFormDraft
  knownPartner?: { id: number; name: string } | null
}>()
const emit = defineEmits<{ saved: [id: number]; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const kind = computed(() => INVOICE_KINDS[props.moveType])
const create = useCreateFinanceInvoice()
const patch = usePatchFinanceInvoice()
const pending = computed(() => create.isPending.value || patch.isPending.value)

const { can } = useAccess()
const terms = useSetupPaymentTerms({ archived: 'false', limit: 100, offset: 0 }, () => can('finance.payment_terms.read'))
const taxUse = computed(() => props.moveType === 'out_invoice' || props.moveType === 'out_refund' ? 'sale' : 'purchase')
const taxes = useSetupTaxes({ archived: 'false', limit: 100, offset: 0 }, () => can('finance.taxes.read'))
const defaultTaxRate = computed(() => {
  const list = (taxes.data.value?.items ?? []).filter(tax => tax.active && tax.type_tax_use === taxUse.value && tax.amount_type === 'percent')
  return list.find(tax => tax.amount > 0)?.amount ?? null
})

const NO_TERM = 'none'
const termItems = computed(() => [
  { value: NO_TERM, label: t('financeDocuments.form.noPaymentTerm') },
  ...(terms.data.value?.items ?? []).map(term => ({ value: String(term.id), label: term.name })),
])
// A chosen term derives the due date on the server unless a date is typed too, so picking one clears the typed date.
function pickTerm(value: unknown) {
  draft.paymentTermId = value === NO_TERM ? null : Number(value)
  if (draft.paymentTermId) draft.invoiceDateDue = null
}

// A vendor-bill line may capitalise into an asset: the select is for fixed-asset managers, who may also read the profiles.
const showAssetProfile = computed(() => offersAssetProfile(props.moveType, can('finance.assets.manage')))
const profiles = useFinanceAssetProfiles(showAssetProfile)
const NO_PROFILE = 'none'
const profileItems = computed(() => [
  { value: NO_PROFILE, label: t('financeDocuments.form.noAssetProfile') },
  ...(profiles.data.value?.items ?? []).map(profile => ({ value: String(profile.id), label: profile.name })),
])
function pickProfile(line: InvoiceFormDraft['lines'][number], value: unknown) {
  line.assetProfileId = value === NO_PROFILE ? null : Number(value)
}

// A customer invoice or credit note line may name a product of the products service; a vendor bill line may not.
const showProduct = computed(() => offersProduct(props.moveType))

const baseline = props.initial ?? emptyInvoiceDraft()
const draft = reactive<InvoiceFormDraft>(structuredClone(toRaw(baseline)))
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const formHost = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
const dirty = computed(() => !saved.value && invoiceDraftDirty(draft, baseline))
const errors = computed(() => validateInvoiceDraft(draft))
const shown = computed(() => attempted.value ? errors.value : null)
const subtotal = computed(() => draft.lines.reduce((sum, line) => sum + lineSubtotal(line), 0))
const taxableSubtotal = computed(() => draft.lines.reduce((sum, line) => sum + (line.noTax ? 0 : lineSubtotal(line)), 0))
const estimatedTax = computed(() => defaultTaxRate.value !== null ? taxableSubtotal.value * (defaultTaxRate.value / 100) : null)
const estimatedTotal = computed(() => estimatedTax.value !== null ? subtotal.value + estimatedTax.value : null)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!shown.value) return []
  const list: ErrorSummaryItem[] = []
  if (shown.value.partner) list.push({ field: 'finance-invoice-partner', message: t('financeDocuments.form.partnerRequired') })
  if (shown.value.dueBeforeDate) list.push({ field: 'finance-invoice-due', message: t('financeDocuments.form.dueBeforeDate') })
  shown.value.lines.forEach((lineErr, index) => {
    if (lineErr.name) list.push({ field: `finance-line-name-${index}`, message: t('financeDocuments.form.lineNameRequired') })
    if (lineErr.quantity) list.push({ field: `finance-line-quantity-${index}`, message: t('financeDocuments.form.quantityInvalid') })
    if (lineErr.priceUnit) list.push({ field: `finance-line-price-${index}`, message: t('financeDocuments.form.priceInvalid') })
    if (lineErr.discount) list.push({ field: `finance-line-discount-${index}`, message: t('financeDocuments.form.discountInvalid') })
  })
  return list
})

function addLine() { draft.lines.push(newLine()) }
function removeLine(index: number) { if (draft.lines.length > 1) draft.lines.splice(index, 1) }

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  error.value = ''
  if (hasInvoiceErrors(errors.value)) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formHost.value && first && focusFormField(formHost.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  try {
    const record = props.recordId
      ? await patch.mutateAsync({ id: props.recordId, body: buildInvoicePatch(draft) })
      : await create.mutateAsync(buildInvoiceCreate(props.moveType, draft))
    saved.value = true
    await nextTick()
    emit('saved', record.id)
  } catch (cause) {
    error.value = financeErrorMessage(cause, financeErrorKey, t)
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <div ref="formHost">
    <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-invoice-form" @submit="submit">
      <SharedErrorSummary ref="summaryRef" :title="t('financeDocuments.form.errorSummary')" :errors="summaryErrors" />
      <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="finance-invoice-form-error" />
      <SharedFormSection panel :title="t('financeDocuments.form.details')">
        <div class="grid gap-4">
          <UFormField data-field="finance-invoice-partner" :label="t(`financeDocuments.kinds.${moveType}.partner`)" name="finance-invoice-partner" required :error="shown?.partner ? t('financeDocuments.form.partnerRequired') : undefined">
            <PartnerPicker
              id="finance-invoice-partner"
              v-model="draft.partnerId"
              :kind="kind.partnerKind"
              :known="knownPartner"
              :disabled="!hydrated || pending"
              :invalid="!!shown?.partner"
              :placeholder="t(`financeDocuments.kinds.${moveType}.partnerPlaceholder`)"
            />
          </UFormField>
          <div class="liwan-auto-grid gap-4">
            <UFormField :label="t('financeDocuments.form.invoiceDate')" name="finance-invoice-date">
              <SharedDateField id="finance-invoice-date" v-model="draft.invoiceDate" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField v-if="can('finance.payment_terms.read')" :label="t('financeDocuments.form.paymentTerm')" name="finance-invoice-term">
              <USelect id="finance-invoice-term" class="w-full" :model-value="draft.paymentTermId ? String(draft.paymentTermId) : NO_TERM" :items="termItems" :disabled="!hydrated || pending" @update:model-value="pickTerm" />
            </UFormField>
            <UFormField data-field="finance-invoice-due" :label="t('financeDocuments.form.dueDate')" name="finance-invoice-due" :error="shown?.dueBeforeDate ? t('financeDocuments.form.dueBeforeDate') : undefined">
              <SharedDateField id="finance-invoice-due" v-model="draft.invoiceDateDue" :min-value="draft.invoiceDate" :disabled="!hydrated || pending || !!draft.paymentTermId" />
            </UFormField>
          </div>
          <UFormField :label="t('financeDocuments.form.ref')" name="finance-invoice-ref">
            <UInput id="finance-invoice-ref" v-model="draft.ref" class="w-full" maxlength="255" :disabled="!hydrated || pending" />
          </UFormField>
        </div>
      </SharedFormSection>

      <SharedFormSection panel :title="t('financeDocuments.form.lines')" :description="t('financeDocuments.form.linesHint')">
        <ol class="grid gap-4" data-testid="finance-invoice-lines">
          <li v-for="(line, index) in draft.lines" :key="line.key" :data-testid="`finance-invoice-line-${index}`">
            <SharedSubCard>
              <div class="grid gap-3 md:grid-cols-[minmax(0,1fr)_6rem_8rem_6rem] md:items-start">
                <UFormField v-if="showProduct" class="md:col-span-4" :label="t('financeDocuments.form.product')" :name="`finance-line-product-${index}`" :description="t('financeDocuments.form.productHint')">
                  <InvoiceLineProduct v-model:product-id="line.productId" :product-name="line.productName" :disabled="!hydrated || pending" @resolve="product => applyLineProduct(line, product, draft.currency)" />
                </UFormField>
                <UFormField :data-field="`finance-line-name-${index}`" :label="t('financeDocuments.form.lineName')" :name="`finance-line-name-${index}`" required :error="shown?.lines[index]?.name ? t('financeDocuments.form.lineNameRequired') : undefined" class="md:col-span-1">
                  <UInput v-model="line.name" class="w-full" maxlength="255" :disabled="!hydrated || pending" :aria-label="t('financeDocuments.form.lineAria', { number: index + 1, field: t('financeDocuments.form.lineName') })" />
                </UFormField>
                <UFormField :data-field="`finance-line-quantity-${index}`" :label="t('financeDocuments.form.quantity')" :name="`finance-line-quantity-${index}`" :error="shown?.lines[index]?.quantity ? t('financeDocuments.form.quantityInvalid') : undefined">
                  <UInput v-model="line.quantity" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="!hydrated || pending" :aria-label="t('financeDocuments.form.lineAria', { number: index + 1, field: t('financeDocuments.form.quantity') })" />
                </UFormField>
                <UFormField :data-field="`finance-line-price-${index}`" :label="t('financeDocuments.form.unitPrice')" :name="`finance-line-price-${index}`" :error="shown?.lines[index]?.priceUnit ? t('financeDocuments.form.priceInvalid') : undefined">
                  <UInput v-model="line.priceUnit" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :placeholder="line.productId ? t('financeDocuments.form.priceFromProduct') : undefined" :disabled="!hydrated || pending" :aria-label="t('financeDocuments.form.lineAria', { number: index + 1, field: t('financeDocuments.form.unitPrice') })" />
                </UFormField>
                <UFormField :data-field="`finance-line-discount-${index}`" :label="t('financeDocuments.form.discount')" :name="`finance-line-discount-${index}`" :error="shown?.lines[index]?.discount ? t('financeDocuments.form.discountInvalid') : undefined">
                  <UInput v-model="line.discount" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="!hydrated || pending" :aria-label="t('financeDocuments.form.lineAria', { number: index + 1, field: t('financeDocuments.form.discount') })" />
                </UFormField>
                <UFormField v-if="showAssetProfile" class="md:col-span-4" :label="t('financeDocuments.form.assetProfile')" :name="`finance-line-asset-profile-${index}`" :description="t('financeDocuments.form.assetProfileHint')">
                  <USelect :model-value="line.assetProfileId ? String(line.assetProfileId) : NO_PROFILE" :items="profileItems" class="w-full" :loading="profiles.isLoading.value" :disabled="!hydrated || pending" :aria-label="t('financeDocuments.form.lineAria', { number: index + 1, field: t('financeDocuments.form.assetProfile') })" :data-testid="`finance-line-asset-profile-${index}`" @update:model-value="value => pickProfile(line, value)" />
                </UFormField>
                <div class="flex flex-wrap items-center justify-between gap-3 md:col-span-4">
                  <USwitch v-model="line.noTax" :label="t('financeDocuments.form.noTax')" :disabled="!hydrated || pending" />
                  <div class="flex items-center gap-3">
                    <span class="text-sm text-muted">{{ t('financeDocuments.form.lineSubtotal') }} <span class="font-semibold text-highlighted tabular-nums"><bdi dir="ltr">{{ formatAmount(lineSubtotal(line)) }}</bdi></span></span>
                    <UButton type="button" color="error" variant="ghost" icon="i-lucide-trash-2" :disabled="!hydrated || pending || draft.lines.length === 1" :aria-label="t('financeDocuments.form.removeLine', { number: index + 1 })" @click="removeLine(index)" />
                  </div>
                </div>
              </div>
            </SharedSubCard>
          </li>
        </ol>
        <div class="mt-4 flex flex-wrap items-start justify-between gap-4">
          <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated || pending" :label="t('financeDocuments.form.addLine')" data-testid="finance-invoice-add-line" @click="addLine" />
          <dl class="ms-auto grid min-w-64 gap-1 text-sm tabular-nums" data-testid="finance-invoice-totals">
            <div class="flex items-center justify-between gap-6">
              <dt class="text-muted">{{ t('financeDocuments.form.subtotal') }}</dt>
              <dd class="font-medium text-highlighted"><bdi dir="ltr">{{ formatAmount(subtotal) }}</bdi></dd>
            </div>
            <div v-if="estimatedTax !== null && defaultTaxRate !== null" class="flex items-center justify-between gap-6">
              <dt class="text-muted">{{ t('financeDocuments.form.estimatedTax', { rate: defaultTaxRate }) }}</dt>
              <dd class="font-medium text-highlighted"><bdi dir="ltr">{{ formatAmount(estimatedTax) }}</bdi></dd>
            </div>
            <div v-if="estimatedTotal !== null" class="flex items-center justify-between gap-6 border-t border-default pt-1 font-semibold text-highlighted">
              <dt>{{ t('financeDocuments.form.estimatedTotal') }}</dt>
              <dd><bdi dir="ltr">{{ formatAmount(estimatedTotal) }}</bdi></dd>
            </div>
            <p class="text-xs text-muted">{{ t('financeDocuments.form.taxAtSave') }}</p>
          </dl>
        </div>
      </SharedFormSection>

      <SharedFormActions>
        <span class="text-xs text-muted">{{ t('financeDocuments.form.requiredHint') }}</span>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton v-if="recordId" type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
          <UButton v-else type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
          <UButton type="submit" color="primary" :icon="recordId ? undefined : 'i-lucide-plus'" :disabled="!hydrated || pending" :loading="pending" :label="recordId ? t('app.save') : t('financeDocuments.form.createDraft')" data-testid="finance-invoice-submit" />
        </div>
      </SharedFormActions>
    </UForm>
  </div>
</template>
