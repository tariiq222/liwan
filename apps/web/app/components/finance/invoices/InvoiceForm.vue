<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { refDebounced } from '@vueuse/core'
import type { FinanceInvoiceWithholdingOption, FinancePurchaseNature } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { ApiError } from '@/composables/useApi'
import { INVOICE_KINDS, type FinanceMoveType } from './invoiceKinds'
import {
  PURCHASE_NATURES,
  applyLineProduct,
  applyLinePurchaseNature,
  buildInvoiceCreate,
  buildInvoicePatch,
  buildTaxPreviewRequest,
  emptyInvoiceDraft,
  estimateInvoiceTotals,
  hasInvoiceErrors,
  invoiceDraftDirty,
  handTaxesToServer,
  hasPendingTaxes,
  lineTaxIds,
  taxKindOfTax,
  newLine,
  offersAssetProfile,
  offersProduct,
  offersPurchaseNature,
  resetLineTaxesOnPartnerChange,
  validateInvoiceDraft,
  type InvoiceFormDraft,
  type TaxKind,
} from './invoiceLines'
import { formatAmount } from './formatAmount'
import { lineAmount } from '@/components/shared/form/lineEditor'
import PartnerPicker from './PartnerPicker.vue'
import InvoiceLineWithholding from './InvoiceLineWithholding.vue'
import { applyLineWithholding, mergeResolvedVat, selectedWithholding, setLineNoTax } from './invoiceWithholding'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from './invoiceErrors'
import { useCreateFinanceInvoice, useFinanceInvoiceTaxPreview, usePatchFinanceInvoice } from '@/composables/finance/useFinanceInvoices'
import { useSetupPaymentTerms, useSetupTaxes } from '@/composables/finance/useFinanceRecords'
import { financeSetupScopeToken } from '@/composables/finance/financeFiscalSetup'
import { useFinanceSetupScope } from '@/composables/finance/useFinanceSetup'
import { useInvoiceWithholdingPrompt } from '@/composables/finance/useInvoiceWithholdingPrompt'
import { useFinanceAssetProfiles } from '@/composables/finance/useFinanceAssets'

// The editor of a document: the create panel (a new draft) and the record page's edit mode (the draft's header and
// lines; the lines sent replace the draft's lines). Live tax resolution runs against `POST /invoices/tax-preview` so
// fiscal positions and Saudi import VAT treatment appear before saving while the server remains the authority on save.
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

// A vendor bill or vendor refund line carries an explicit supply nature for cross-border import VAT / customs vouchers.
const showPurchaseNature = computed(() => offersPurchaseNature(props.moveType))
const NO_NATURE = 'none'
const natureItems = computed(() => [
  { value: NO_NATURE, label: t('financeDocuments.purchaseNature.none') },
  ...PURCHASE_NATURES.map(value => ({ value, label: t(`financeDocuments.purchaseNature.${value}`) })),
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

// What the server says each tax is (withholding or VAT): from the loaded lines, the offered options and every resolved answer.
// The "No tax" switch keeps a withholding tax and drops only what is known to be VAT, so it must never guess.
const taxKinds = reactive(new Map<number, TaxKind>(baseline.lines.flatMap(line => Object.entries(line.taxKinds).map(([id, kind]) => [Number(id), kind] as const))))
const kindOf = (id: number) => taxKinds.get(id)

watch(() => draft.partnerId, (next, prev) => {
  if (prev !== undefined && next !== prev) resetLineTaxesOnPartnerChange(draft.lines, kindOf)
})

function pickPurchaseNature(index: number, value: unknown) {
  const line = draft.lines[index]
  if (!line) return
  const nature = value === NO_NATURE || !value ? null : (String(value) as FinancePurchaseNature)
  applyLinePurchaseNature(line, nature, kindOf)
}
function pickProduct(index: number, product: Parameters<typeof applyLineProduct>[1]) {
  applyLineProduct(draft.lines[index]!, product, draft.currency, kindOf)
}

const previewRequest = computed(() => buildTaxPreviewRequest(props.moveType, draft, props.recordId))
const debouncedPreviewRequest = refDebounced(previewRequest, 250)
const taxPreview = useFinanceInvoiceTaxPreview(debouncedPreviewRequest, () => hydrated.value && can('finance.invoices.manage'))
// Everything the server answered counts only for exactly the request now on screen: the debounce, a pending request or an
// edit that empties the request never leave an old answer feeding a total, a resolved tax, a missing mark or a pick.
const answersCurrentRequest = computed(() => previewRequest.value !== null && JSON.stringify(debouncedPreviewRequest.value) === JSON.stringify(previewRequest.value))
const livePreview = computed(() => answersCurrentRequest.value ? taxPreview.data.value ?? null : null)
const previewError = computed(() => answersCurrentRequest.value ? taxPreview.error.value ?? null : null)
const previewErrorMessage = computed(() => previewError.value ? financeErrorMessage(previewError.value, financeErrorKey, t) : '')
const previewErrorReason = computed(() => (previewError.value instanceof ApiError && typeof previewError.value.details?.reason === 'string'
  ? previewError.value.details.reason
  : null))
const previewErrorField = computed(() => (previewError.value instanceof ApiError ? previewError.value.field ?? null : null))

function linePreviewError(index: number, fieldName: 'purchase_nature' | 'tax_ids'): string | undefined {
  if (previewErrorField.value === `lines[${index}].${fieldName}`) return previewErrorMessage.value
  return undefined
}

// The withholding prompt the server resolved for this bill; the chosen tax becomes one of the line's tax ids. Only the
// answer to the request on screen marks lines or resolves taxes (`withholdingPrompt`); the control itself stays mounted
// from the last answer for the same vendor and company (`prompt.control`), also while a request loads or is refused.
const withholdingPrompt = computed(() => livePreview.value?.withholding ?? null)
const { scope: setupScope } = useFinanceSetupScope()
const promptKey = computed(() => `${setupScope.value ? financeSetupScopeToken(setupScope.value) : 'none'}:${props.moveType}:${draft.partnerId ?? 0}`)
const prompt = useInvoiceWithholdingPrompt({ fresh: withholdingPrompt, key: promptKey, lines: () => draft.lines })
watch(() => prompt.control.value?.options, (options) => {
  for (const option of options ?? []) taxKinds.set(option.tax.id, option.kind)
}, { immediate: true })
// Every answer for the request on screen teaches the kinds of the taxes it resolved, and settles a withholding tax a line
// was waiting to keep beside the VAT the server just resolved for it.
watch(livePreview, (answer) => {
  if (!answer) return
  answer.lines.forEach((resolved, index) => {
    for (const tax of resolved.taxes) taxKinds.set(tax.id, taxKindOfTax(tax))
    const line = draft.lines[index]
    if (line) mergeResolvedVat(line, resolved.taxes, kindOf)
  })
}, { immediate: true })
const canReadTaxes = computed(() => can('finance.taxes.read'))
// The control is usable on a fresh answer, or when the last request was refused (the user must be able to correct the line from
// the options last shown); never while an older answer merely holds it in place. A line whose taxes the server has not
// resolved for this request cannot be written blind either. While it is not usable the control keeps keyboard focus and
// ignores input (aria-disabled), because a disabled control would drop focus in the middle of the user's keystrokes.
const lineTaxesKnown = (line: InvoiceFormDraft['lines'][number], index: number) => lineTaxIds(line) !== null || !!livePreview.value?.lines[index]
const withholdingBusy = (line: InvoiceFormDraft['lines'][number], index: number) => !(lineTaxesKnown(line, index) && (!prompt.stale.value || previewError.value !== null))
function pickWithholding(index: number, option: FinanceInvoiceWithholdingOption | null) {
  const line = draft.lines[index]
  const options = prompt.control.value?.options
  if (!line || !options) return
  // Without the taxes the server resolved for this very request, its own default stays; the choice is not written blind.
  applyLineWithholding(line, options, option, livePreview.value?.lines[index]?.taxes.map(tax => tax.id) ?? null)
}
// A refused first answer with no options to show has no control: the line's taxes go back to the server's default instead,
// which also switches "No tax" off (the line says if a withholding tax went with them).
function resetLineTaxes(index: number) {
  const line = draft.lines[index]
  if (!line) return
  handTaxesToServer(line, 'defaults', kindOf)
  line.noTax = false
}
const usesDefaultTaxes = (line: InvoiceFormDraft['lines'][number]) => line.taxIds === null && !line.noTax
const dismissNotice = (index: number) => { delete draft.lines[index]?.notice }

const hasGoodsImport = computed(() => showPurchaseNature.value && draft.lines.some(line => line.purchaseNature === 'goods'))
const hasCustomsVat = computed(() => showPurchaseNature.value && draft.lines.some(line => line.purchaseNature === 'customs_vat'))
const hasServiceImport = computed(() => showPurchaseNature.value && draft.lines.some(line => line.purchaseNature === 'service'))

const taxEstimate = computed(() => {
  if (livePreview.value || previewError.value) return null
  return taxes.data.value ? estimateInvoiceTotals(draft.lines, taxes.data.value.items, taxUse.value) : null
})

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

const lineTotals = computed(() => {
  if (livePreview.value) {
    const untaxed = livePreview.value.lines.reduce((sum, item) => sum + item.untaxed, 0)
    const tax = livePreview.value.lines.reduce((sum, item) => sum + item.tax, 0)
    const total = livePreview.value.lines.reduce((sum, item) => sum + item.total, 0)
    return [
      { id: 'subtotal', label: t('financeDocuments.form.subtotal'), amount: untaxed },
      { id: 'tax', label: t('financeDocuments.record.tax'), amount: tax },
      { id: 'total', label: t('financeDocuments.record.total'), amount: total, strong: true },
    ]
  }
  return [
    { id: 'subtotal', label: t('financeDocuments.form.subtotal'), amount: taxEstimate.value ? taxEstimate.value.untaxed : subtotal.value },
    ...(taxEstimate.value ? [
      { id: 'tax', label: taxEstimate.value.rate !== null ? t('financeDocuments.form.estimatedTax', { rate: taxEstimate.value.rate }) : t('financeDocuments.form.estimatedTaxPlain'), amount: taxEstimate.value.tax },
      { id: 'total', label: t('financeDocuments.form.estimatedTotal'), amount: taxEstimate.value.total, strong: true },
    ] : []),
  ]
})
const totalsNote = computed(() => livePreview.value ? t('financeDocuments.taxPreview.serverComputedNote') : t('financeDocuments.form.taxAtSave'))
const lineActions = computed(() => [{ kind: 'line', label: t('financeDocuments.form.addLine') }])

// A line waiting for the server's VAT to put its withholding tax back is not a complete line: saving would send it without
// the withholding, so the bill waits (the line says why, and offers a retry when the answer failed).
const taxesPending = computed(() => hasPendingTaxes(draft))
// With no request (a line or the vendor is incomplete) nothing is being asked, so the wait cannot end by itself: the button
// stays enabled and submitting marks the missing fields; the bill is saved only once nothing is pending.
const waitingForFields = computed(() => taxesPending.value && previewRequest.value === null)
const saveBlocked = computed(() => taxesPending.value && !waitingForFields.value)

async function submit() {
  if (!hydrated.value || pending.value || saveBlocked.value) return
  attempted.value = true
  error.value = ''
  if (hasInvoiceErrors(errors.value)) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formHost.value && first && focusFormField(formHost.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  if (taxesPending.value) return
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
        <div class="grid gap-3">
          <div
            v-if="livePreview"
            class="flex flex-wrap items-center justify-between gap-2 rounded-control bg-elevated/40 px-3 py-2 text-sm"
            data-testid="finance-invoice-preview-fpos"
          >
            <span class="flex items-center gap-2 text-muted">
              <UIcon name="i-lucide-arrow-left-right" class="size-4 shrink-0" aria-hidden="true" />
              <span>{{ t('financeDocuments.taxPreview.fiscalPosition') }}:</span>
              <strong class="font-medium text-highlighted">{{ livePreview.fiscal_position?.name ?? t('financeDocuments.taxPreview.noFiscalPosition') }}</strong>
            </span>
            <span v-if="taxPreview.isFetching.value" class="text-xs text-muted">{{ t('financeDocuments.taxPreview.loading') }}</span>
          </div>

          <UAlert
            v-if="previewError"
            color="warning"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            :title="t('financeDocuments.taxPreview.errorTitle')"
            :description="previewErrorMessage"
            data-testid="finance-invoice-tax-preview-error"
          >
            <template v-if="(previewErrorField === 'partner_id' && draft.partnerId && can('finance.partners.manage')) || (previewErrorReason === 'tax_setup_missing' && can('finance.taxes.read'))" #actions>
              <UButton
                v-if="previewErrorField === 'partner_id' && draft.partnerId && can('finance.partners.manage')"
                color="neutral"
                variant="outline"
                size="sm"
                icon="i-lucide-contact"
                :to="`/finance/partners/${draft.partnerId}/edit`"
                :label="t('financeDocuments.taxPreview.fixPartnerCountry')"
                data-testid="finance-tax-preview-fix-partner"
              />
              <UButton
                v-if="previewErrorReason === 'tax_setup_missing' && can('finance.taxes.read')"
                color="neutral"
                variant="outline"
                size="sm"
                icon="i-lucide-percent"
                to="/settings/apps/finance/taxes"
                :label="t('financeDocuments.taxPreview.openTaxes')"
                data-testid="finance-tax-preview-open-taxes"
              />
            </template>
          </UAlert>

          <UAlert
            v-if="withholdingPrompt?.applicable && withholdingPrompt.missing_line_indexes.length"
            :color="withholdingPrompt.mode === 'enforce' ? 'error' : 'warning'"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            :title="t(withholdingPrompt.mode === 'enforce' ? 'financeDocuments.withholding.summaryRequired' : 'financeDocuments.withholding.summarySuggested')"
            :description="withholdingPrompt.missing_line_indexes.map(index => t('financeDocuments.withholding.lineMark', { number: index + 1 })).join(' · ')"
            data-testid="finance-invoice-withholding-summary"
          />
          <UAlert
            v-if="hasGoodsImport"
            color="info"
            variant="subtle"
            icon="i-lucide-ship"
            :title="t('financeDocuments.importGuidance.goodsTitle')"
            :description="t('financeDocuments.importGuidance.goodsBody')"
            data-testid="finance-import-goods-guidance"
          />
          <UAlert
            v-if="hasCustomsVat"
            color="info"
            variant="subtle"
            icon="i-lucide-receipt"
            :title="t('financeDocuments.importGuidance.customsVatTitle')"
            :description="t('financeDocuments.importGuidance.customsVatBody')"
            data-testid="finance-customs-vat-guidance"
          />
          <UAlert
            v-if="hasServiceImport"
            color="info"
            variant="subtle"
            icon="i-lucide-repeat"
            :title="t('financeDocuments.importGuidance.serviceTitle')"
            :description="t('financeDocuments.importGuidance.serviceBody')"
            data-testid="finance-import-service-guidance"
          />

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
            :totals-note="totalsNote"
            :disabled="!hydrated || pending"
            @pick="pickProduct"
          >
            <template #tax="{ line, index, disabled }">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <USwitch :model-value="line.noTax" :label="t('financeDocuments.form.noTax')" :disabled="disabled" @update:model-value="value => setLineNoTax(draft.lines[index]!, value, kindOf)" />
                <div v-if="livePreview?.lines[index]" class="flex flex-wrap items-center gap-1.5" :data-testid="`finance-line-preview-taxes-${index}`">
                  <span class="text-xs text-muted">{{ t('financeDocuments.taxPreview.resolvedTaxes') }}:</span>
                  <SharedStatusBadge
                    v-for="tax in livePreview.lines[index]!.taxes"
                    :key="tax.id"
                    size="sm"
                    tone="info"
                    :label="tax.name"
                  />
                  <SharedStatusBadge
                    v-if="!livePreview.lines[index]!.taxes.length"
                    size="sm"
                    tone="neutral"
                    :label="t('financeDocuments.taxPreview.noTaxes')"
                  />
                </div>
              </div>
            </template>
            <template v-if="showPurchaseNature || showAssetProfile" #extra="{ line, index, disabled, patch: patchLine }">
              <UAlert
                v-if="line.pendingWithholding?.length"
                :color="previewError ? 'warning' : 'info'"
                variant="subtle"
                :icon="previewError ? 'i-lucide-triangle-alert' : 'i-lucide-loader-circle'"
                :title="t(previewError ? 'financeDocuments.withholding.pendingFailed' : waitingForFields ? 'financeDocuments.withholding.pendingIncomplete' : 'financeDocuments.withholding.pendingTitle')"
                role="status"
                :data-testid="`finance-line-taxes-pending-${index}`"
              >
                <template v-if="previewError" #actions>
                  <UButton type="button" color="neutral" variant="outline" size="lg" :label="t('financeDocuments.withholding.pendingRetry')" :data-testid="`finance-line-taxes-pending-retry-${index}`" @click="taxPreview.refetch()" />
                  <UButton type="button" color="neutral" variant="outline" size="lg" icon="i-lucide-rotate-ccw" :label="t('financeDocuments.withholding.resetTaxes')" :data-testid="`finance-line-taxes-pending-reset-${index}`" @click="resetLineTaxes(index)" />
                </template>
              </UAlert>
              <UAlert
                v-if="line.notice"
                color="warning"
                variant="subtle"
                icon="i-lucide-info"
                :title="`${t(`financeDocuments.withholding.removed.${line.notice}`)}${prompt.state(line, index) ? ` ${t('financeDocuments.withholding.removedChooseAgain')}` : ''}`"
                :data-testid="`finance-line-withholding-removed-${index}`"
              >
                <template #actions>
                  <UButton type="button" color="neutral" variant="outline" size="lg" :label="t('financeDocuments.withholding.removedDismiss')" :data-testid="`finance-line-withholding-removed-dismiss-${index}`" @click="dismissNotice(index)" />
                </template>
              </UAlert>
              <InvoiceLineWithholding
                v-if="prompt.control.value && prompt.state(line, index)"
                :options="prompt.control.value.options"
                :mode="prompt.control.value.mode"
                :state="prompt.state(line, index)!"
                :selected="selectedWithholding(prompt.control.value.options, lineTaxIds(line))"
                :index="index"
                :disabled="disabled"
                :updating="withholdingBusy(line, index)"
                :can-read-taxes="canReadTaxes"
                :error="linePreviewError(index, 'tax_ids')"
                @select="option => pickWithholding(index, option)"
              />
              <UAlert
                v-else-if="linePreviewError(index, 'tax_ids')"
                color="error"
                variant="subtle"
                icon="i-lucide-octagon-alert"
                :title="t('financeDocuments.withholding.refusedTitle')"
                :description="linePreviewError(index, 'tax_ids')"
                :data-testid="`finance-line-taxes-refused-${index}`"
              >
                <template #actions>
                  <UButton v-if="!usesDefaultTaxes(line)" type="button" color="neutral" variant="outline" size="lg" icon="i-lucide-rotate-ccw" :disabled="disabled" :label="t('financeDocuments.withholding.resetTaxes')" :data-testid="`finance-line-taxes-reset-${index}`" @click="resetLineTaxes(index)" />
                  <UButton v-else-if="canReadTaxes" color="neutral" variant="outline" size="lg" icon="i-lucide-percent" to="/settings/apps/finance/taxes" :label="t('financeDocuments.taxPreview.openTaxes')" :data-testid="`finance-line-taxes-setup-${index}`" />
                  <p v-else class="text-sm" :data-testid="`finance-line-taxes-ask-${index}`">{{ t('financeDocuments.withholding.refusedAskTaxManager') }}</p>
                </template>
              </UAlert>
              <div class="liwan-auto-grid">
                <UFormField
                  v-if="showPurchaseNature"
                  :label="t('financeDocuments.purchaseNature.label')"
                  :description="t('financeDocuments.purchaseNature.hint')"
                  :name="`finance-line-purchase-nature-${index}`"
                  :error="linePreviewError(index, 'purchase_nature')"
                >
                  <USelect
                    :model-value="line.purchaseNature ?? NO_NATURE"
                    :items="natureItems"
                    class="w-full"
                    :disabled="disabled"
                    :aria-label="t('sharedLines.aria', { number: index + 1, field: t('financeDocuments.purchaseNature.label') })"
                    :data-testid="`finance-line-purchase-nature-${index}`"
                    @update:model-value="value => pickPurchaseNature(index, value)"
                  />
                </UFormField>
                <UFormField v-if="showAssetProfile" :label="t('financeDocuments.form.assetProfile')" :name="`finance-line-asset-profile-${index}`" :description="t('financeDocuments.form.assetProfileHint')">
                  <USelect :model-value="line.assetProfileId ? String(line.assetProfileId) : NO_PROFILE" :items="profileItems" class="w-full" :loading="profiles.isLoading.value" :disabled="disabled" :aria-label="t('sharedLines.aria', { number: index + 1, field: t('financeDocuments.form.assetProfile') })" :data-testid="`finance-line-asset-profile-${index}`" @update:model-value="value => patchLine({ assetProfileId: value === NO_PROFILE ? null : Number(value) })" />
                </UFormField>
              </div>
            </template>
          </SharedLinesEditor>
        </div>
      </SharedFormSection>

      <SharedFormActions>
        <span class="text-xs text-muted">{{ t('financeDocuments.form.requiredHint') }}</span>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton v-if="recordId" type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
          <UButton v-else type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
          <UButton type="submit" color="primary" :icon="recordId ? undefined : 'i-lucide-plus'" :disabled="!hydrated || pending || saveBlocked" :loading="pending" :label="recordId ? t('app.save') : t('financeDocuments.form.createDraft')" data-testid="finance-invoice-submit" />
        </div>
      </SharedFormActions>
    </UForm>
  </div>
</template>
