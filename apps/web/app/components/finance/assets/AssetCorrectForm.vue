<script setup lang="ts">
import type { FinanceAssetDetail } from '@liwan/contracts'
import type { RouteLocationRaw } from 'vue-router'
import { useCorrectFinanceAsset } from '@/composables/finance/useFinanceAssets'
import { ApiError } from '../../../composables/useApi'
import Money from '../invoices/Money.vue'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import { financeErrorMessage } from '../financeErrors'
import AssetAnalyticEditor from './AssetAnalyticEditor.vue'
import { assetCorrectDraft, buildAssetCorrection, changedAssetEstimates, validateAssetCorrection, type AssetCorrectDraft, type AssetCorrectErrors } from './assetCorrect'
import { assetErrorKey, lockedAssetDates } from './assetErrors'

const props = defineProps<{ asset: FinanceAssetDetail; backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [] }>()
const saving = defineModel<boolean>('saving', { required: true })
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const sections = useTenantSections()
const correction = useCorrectFinanceAsset()
const initial = assetCorrectDraft(props.asset)
const draft = reactive<AssetCorrectDraft>(structuredClone(initial))
const disabled = computed(() => !hydrated.value || saving.value)
const attempted = ref(false)
const saved = ref(false)
const failure = shallowRef<unknown>(null)
const dirty = computed(() => !saved.value && JSON.stringify(draft) !== JSON.stringify(initial))
const analyticEnabled = computed(() => sections.value['finance.analytic'] !== false && (can('finance.analytic.read') || !!initial.analyticShares.length))
const reasonRequired = computed(() => Object.keys(changedAssetEstimates(draft, initial)).length > 0)
const methodOptions = computed(() => {
  const editable = ['linear', 'degressive'] as const
  const locked = initial.method === 'linear' || initial.method === 'degressive' ? [] : [initial.method]
  return [...locked, ...editable].map(value => ({ value, label: t(`financeAssets.methods.${value}`) }))
})

const apiFields: Record<string, keyof AssetCorrectDraft> = {
  name: 'name', code: 'code', partner_id: 'partnerId', note: 'note', analytic_distribution: 'analyticShares',
  salvage_value: 'salvageValue', method: 'method', method_number: 'methodNumber', method_progress_factor: 'methodProgressFactor', reason: 'reason',
}
const errorFields: Record<string, keyof AssetCorrectDraft> = { reason_required: 'reason', base_below_depreciated: 'salvageValue', duration_before_posted: 'methodNumber' }
const backendField = computed(() => {
  const error = failure.value
  if (!(error instanceof ApiError)) return undefined
  const field = (error.field && apiFields[error.field]) || errorFields[error.code]
  if ((field === 'analyticShares' && !analyticEnabled.value) || (field === 'methodProgressFactor' && draft.method !== 'degressive')) return undefined
  return field
})
const errors = computed<AssetCorrectErrors>(() => {
  if (!attempted.value) return {}
  const fields = validateAssetCorrection(draft, initial, props.asset.purchase_value, analyticEnabled.value)
  if (backendField.value && failure.value) fields[backendField.value] = financeErrorMessage(failure.value, assetErrorKey, t)
  return fields
})
const errorText = (field: keyof AssetCorrectDraft) => {
  const message = errors.value[field]
  return backendField.value === field ? message : message && t(message)
}
const generalError = computed(() => failure.value && !backendField.value ? financeErrorMessage(failure.value, assetErrorKey, t) : '')
const lockedDates = computed(() => failure.value instanceof ApiError && failure.value.code === 'period_locked' ? lockedAssetDates(failure.value.details) : [])
watch(draft, () => { failure.value = null })

async function submit() {
  if (disabled.value) return
  attempted.value = true
  failure.value = null
  if (Object.keys(errors.value).length) return
  const body = buildAssetCorrection(draft, initial, analyticEnabled.value)
  if (!Object.keys(body).length) {
    saved.value = true
    await nextTick()
    emit('saved')
    return
  }
  saving.value = true
  try {
    await correction.mutateAsync({ id: props.asset.id, body })
    saved.value = true
    await nextTick()
    emit('saved')
  } catch (cause) {
    failure.value = cause
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" guard-route-updates />
  <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-asset-correct-form" @submit="submit">
    <UAlert v-if="generalError" role="alert" color="error" variant="subtle" :title="generalError" data-testid="finance-asset-correct-error">
      <template v-if="lockedDates.length" #description>
        <p>{{ t('financeAssets.correct.lockedDates') }}</p>
        <ul class="flex flex-wrap gap-x-4 gap-y-1"><li v-for="date in lockedDates" :key="date"><bdi>{{ date }}</bdi></li></ul>
      </template>
    </UAlert>
    <SharedPropertiesPanel :title="t('financeAssets.correct.fixedSection')" data-testid="finance-asset-correct-fixed">
      <SharedPropertyRow :label="t('financeAssets.columns.profile')" :value="asset.profile.name" />
      <SharedPropertyRow :label="t('financeAssets.columns.purchaseValue')"><Money :amount="asset.purchase_value" :currency="asset.currency" /></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeAssets.columns.dateStart')"><bdi>{{ asset.date_start }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="asset.opening_date" :label="t('financeAssets.form.openingDate')"><bdi>{{ asset.opening_date }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeRecords.assetProfiles.form.methodTime')" :value="t(asset.method_time === 'year' ? 'financeRecords.assetProfiles.form.years' : 'financeRecords.assetProfiles.form.periods')" />
      <SharedPropertyRow :label="t('financeAssets.record.period')" :value="t(`financeAssets.periods.${asset.method_period}`)" />
      <SharedPropertyRow :label="t('financeAssets.record.prorata')" :value="t(asset.prorata ? 'financeAssets.record.prorataYes' : 'financeAssets.record.prorataNo')" />
      <SharedPropertyRow :label="t('financeAssets.record.valueDepreciated')"><Money :amount="asset.value_depreciated" :currency="asset.currency" /></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeAssets.columns.valueResidual')"><Money :amount="asset.value_residual" :currency="asset.currency" /></SharedPropertyRow>
    </SharedPropertiesPanel>
    <UAlert v-if="asset.bill_linked" color="info" variant="subtle" :title="t('financeAssets.record.billLinked')" :description="t('financeAssets.record.billLinkedHint')" />
    <SharedFormSection panel :title="t('financeAssets.form.details')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('financeAssets.form.name')" name="name" required :error="errorText('name')">
          <UInput id="finance-asset-correct-name" v-model="draft.name" class="w-full" maxlength="255" :disabled="disabled" />
        </UFormField>
        <UFormField :label="t('financeAssets.form.code')" name="code" :error="errorText('code')">
          <UInput id="finance-asset-correct-code" v-model="draft.code" class="w-full" dir="ltr" maxlength="32" :disabled="disabled" />
        </UFormField>
        <UFormField :label="t('financeAssets.form.partner')" name="partnerId" :error="errorText('partnerId')">
          <PartnerPicker id="finance-asset-correct-partner" v-model="draft.partnerId" kind="vendor" :known="asset.partner" :placeholder="t('financeAssets.form.partnerPlaceholder')" :disabled="disabled" />
          <UButton v-if="draft.partnerId !== null" type="button" color="neutral" variant="ghost" size="sm" :label="t('financeAssets.correct.clearPartner')" :disabled="disabled" @click="draft.partnerId = null" />
        </UFormField>
        <UFormField :label="t('financeAssets.form.note')" name="note" :error="errorText('note')">
          <UTextarea id="finance-asset-correct-note" v-model="draft.note" class="w-full" maxlength="255" :rows="3" :disabled="disabled" />
        </UFormField>
      </div>
      <AssetAnalyticEditor v-if="analyticEnabled" v-model="draft.analyticShares" class="mt-4" :disabled="disabled" :show-errors="attempted" :error="backendField === 'analyticShares' ? errorText('analyticShares') : undefined" />
    </SharedFormSection>
    <SharedFormSection panel :title="t('financeAssets.correct.estimatesSection')">
      <UAlert class="mb-4" color="info" variant="subtle" icon="i-lucide-info" :description="t('financeAssets.correct.hint')" />
      <div class="liwan-auto-grid">
        <UFormField :label="t('financeAssets.form.salvageValue')" name="salvageValue" :error="errorText('salvageValue')">
          <UInput id="finance-asset-correct-salvage" v-model="draft.salvageValue" inputmode="decimal" class="w-full tabular-nums" :disabled="disabled" />
        </UFormField>
        <UFormField :label="t('financeAssets.record.method')" name="method" :error="errorText('method')">
          <USelect id="finance-asset-correct-method" v-model="draft.method" :items="methodOptions" class="w-full" :disabled="disabled" />
        </UFormField>
        <UFormField :label="t(asset.method_time === 'year' ? 'financeRecords.assetProfiles.form.years' : 'financeRecords.assetProfiles.form.periods')" name="methodNumber" :error="errorText('methodNumber')">
          <UInput id="finance-asset-correct-duration" v-model="draft.methodNumber" inputmode="numeric" class="w-full tabular-nums" :disabled="disabled" />
        </UFormField>
        <UFormField v-if="draft.method === 'degressive'" :label="t('financeAssets.record.progressFactor')" name="methodProgressFactor" :help="t('financeAssets.correct.factorInvalid')" :error="errorText('methodProgressFactor')">
          <UInput id="finance-asset-correct-factor" v-model="draft.methodProgressFactor" inputmode="decimal" class="w-full tabular-nums" :disabled="disabled" />
        </UFormField>
        <UFormField class="liwan-span-full" :label="t('financeAssets.correct.reason')" name="reason" :required="reasonRequired" :error="errorText('reason')">
          <UTextarea id="finance-asset-correct-reason" v-model="draft.reason" class="w-full" maxlength="255" :rows="2" :required="reasonRequired" :disabled="disabled" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" :disabled="saving" />
        <UButton type="submit" :label="t('financeAssets.correct.submit')" :disabled="disabled" :loading="saving" data-testid="finance-asset-correct-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
