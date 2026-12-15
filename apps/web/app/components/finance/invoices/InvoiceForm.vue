<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { INVOICE_KINDS, type FinanceMoveType } from './invoiceKinds'
import {
  applyLineProduct,
  buildInvoiceCreate,
  buildInvoicePatch,
  emptyInvoiceDraft,
  estimateInvoiceTotals,
  hasInvoiceErrors,
  invoiceDraftDirty,
  offersAssetProfile,
  offersProduct,
  newLine,
  validateInvoiceDraft,
  type InvoiceFormDraft,
} from './invoiceLines'
import { formatAmount } from './formatAmount'
import { lineAmount } from '@/components/shared/form/lineEditor'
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
const taxUse = computed<'sale' | 'purchase'>(() => props.moveType === 'out_invoice' || props.moveType === 'out_refund' ? 'sale' : 'purchase')
const taxes = useSetupTaxes({ archived: 'false', limit: 100, offset: 0 }, () => can('finance.taxes.read'))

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
const sections = useTenantSections()
const showAssetProfile = computed(() => offersAssetProfile(props.moveType, can('finance.assets.manage'), sections.value['finance.assets'] !== false))
const profiles = useFinanceAssetProfiles(showAssetProfile)
const NO_PROFILE = 'none'
const profileItems = computed(() => [
  { value: NO_PROFILE, label: t('financeDocuments.form.noAssetProfile') },
  ...(profiles.data.value?.items ?? []).map(profile => ({ value: String(profile.id), label: profile.name })),
])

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
const subtotal = computed(() => draft.lines.reduce((sum, line) => sum + lineAmount(line), 0))
const taxEstimate = computed(() => taxes.data.value ? estimateInvoiceTotals(draft.lines, taxes.data.value.items, taxUse.value) : null)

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

// The messages the line editor shows at each field once a save was attempted.
const lineMessages = computed(() => (shown.value?.lines ?? []).map(lineErr => ({
  ...(lineErr.name ? { name: t('financeDocuments.form.lineNameRequired') } : {}),
  ...(lineErr.quantity ? { quantity: t('financeDocuments.form.quantityInvalid') } : {}),
  ...(lineErr.priceUnit ? { priceUnit: t('financeDocuments.form.priceInvalid') } : {}),
  ...(lineErr.discount ? { discount: t('financeDocuments.form.discountInvalid') } : {}),
})))
const lineTotals = computed(() => [
  { id: 'subtotal', label: t('financeDocuments.form.subtotal'), amount: taxEstimate.value ? taxEstimate.value.untaxed : subtotal.value },
  ...(taxEstimate.value ? [
    { id: 'tax', label: taxEstimate.value.rate !== null ? t('financeDocuments.form.estimatedTax', { rate: taxEstimate.value.rate }) : t('financeDocuments.form.estimatedTaxPlain'), amount: taxEstimate.value.tax },
    { id: 'total', label: t('financeDocuments.form.estimatedTotal'), amount: taxEstimate.value.total, strong: true },
  ] : []),
])
const lineActions = computed(() => [{ kind: 'line', label: t('financeDocuments.form.addLine') }])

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
        <SharedLinesEditor
          v-model="draft.lines"
          id-prefix="finance-line"
          :product-mode="showProduct ? 'optional' : 'none'"
          :product-hint="t('financeDocuments.form.productHint')"
          :price-placeholder="t('financeDocuments.form.priceFromProduct')"
          :errors="lineMessages"
          :add-actions="lineActions"
          :create-line="newLine"
          :min-lines="1"
          :format="formatAmount"
          :totals="lineTotals"
          :totals-note="t('financeDocuments.form.taxAtSave')"
          :disabled="!hydrated || pending"
          @pick="(index, product) => applyLineProduct(draft.lines[index]!, product, draft.currency)"
        >
          <template #tax="{ line, disabled, patch: patchLine }">
            <USwitch :model-value="line.noTax" :label="t('financeDocuments.form.noTax')" :disabled="disabled" @update:model-value="value => patchLine({ noTax: value })" />
          </template>
          <template v-if="showAssetProfile" #extra="{ line, index, disabled, patch: patchLine }">
            <UFormField :label="t('financeDocuments.form.assetProfile')" :name="`finance-line-asset-profile-${index}`" :description="t('financeDocuments.form.assetProfileHint')">
              <USelect :model-value="line.assetProfileId ? String(line.assetProfileId) : NO_PROFILE" :items="profileItems" class="w-full" :loading="profiles.isLoading.value" :disabled="disabled" :aria-label="t('sharedLines.aria', { number: index + 1, field: t('financeDocuments.form.assetProfile') })" :data-testid="`finance-line-asset-profile-${index}`" @update:model-value="value => patchLine({ assetProfileId: value === NO_PROFILE ? null : Number(value) })" />
            </UFormField>
          </template>
        </SharedLinesEditor>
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
