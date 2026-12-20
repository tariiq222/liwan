<script setup lang="ts">
import { useVendorAgreements } from '@/composables/useVendorAgreements'
import { useVendorCommercial } from '@/composables/useVendorCommercial'
import { appName, commercialErrorKey } from '@/utils/vendorCommercial'
import { tierLabel } from '@/utils/catalogLabels'
import { GUIDE_UNITS, guidePricesFromRows, guideRowProblem, guideRows, isCapacityItem, type GuideRowDraft, type GuideUnit } from '@/utils/vendorGuidePrices'
definePageMeta({ capability: 'vendor.subscriptions.manage' })
const { t, te, locale } = useI18n(); const hydrated = useHydrated(); const { can } = useVendorContext(); const api = useVendorAgreements()
const canEdit = computed(() => can('vendor.pricing.manage'))
const { data, error, pending, refresh } = await useAsyncData('vendor:guide-prices', async () => {
  const [prices, releases] = await Promise.all([api.guidePrices(), useVendorCommercial().releases()])
  return { prices: prices.items, release: releases[0] }
})
const unit = ref<GuideUnit>('month')
const unitItems = computed(() => GUIDE_UNITS.map(value => ({ value, label: t(`vendor.guidePrices.unit.${value}`), testId: `guide-unit-${value}` })))
const rows = ref<GuideRowDraft[]>([]); const original = ref(''); const reason = ref('')
const attempted = ref(false); const busy = ref(false); const failure = ref<unknown>(null)
const summary = ref<{ focus: () => void } | null>(null)
const locked = computed(() => !hydrated.value || busy.value || !canEdit.value)
const dirty = computed(() => original.value !== '' && JSON.stringify(rows.value) !== original.value)
function reset() {
  if (!data.value) return
  rows.value = guideRows(data.value.release, data.value.prices)
  original.value = JSON.stringify(rows.value); reason.value = ''; attempted.value = false; failure.value = null
}
watch(data, reset, { immediate: true })
const shown = computed(() => rows.value.filter(row => row.unit === unit.value))
const nameOf = (item: string) => {
  if (isCapacityItem(item)) return t(`vendor.guidePrices.item.${item}`)
  const id = item.slice('app:'.length)
  const app = data.value?.release?.applications.find(a => a.id === id)
  return app ? appName(app, locale.value) : tierLabel(id, undefined, t, te)
}
const fieldOf = (row: GuideRowDraft) => `${row.item}|${row.unit}`
const problemOf = (row: GuideRowDraft) => { const problem = guideRowProblem(row); return problem ? t(`vendor.guidePrices.invalid.${problem}`) : undefined }
const reasonError = computed(() => (reason.value.trim().length < 3 ? t('vendor.common.reasonRequired') : undefined))
const summaryErrors = computed(() => {
  if (!attempted.value) return []
  const items = rows.value.flatMap((row) => { const message = problemOf(row); return message ? [{ field: fieldOf(row), message: `${nameOf(row.item)} · ${t(`vendor.guidePrices.unit.${row.unit}`)}: ${message}` }] : [] })
  return reasonError.value ? [...items, { field: 'reason', message: reasonError.value }] : items
})
async function save() {
  if (locked.value || !dirty.value) return
  attempted.value = true; failure.value = null
  const wrong = rows.value.filter(row => guideRowProblem(row))
  if (wrong.length || reasonError.value) {
    // A wrong row of the other unit is brought on screen, so the summary's link finds its field.
    if (wrong.length && !wrong.some(row => row.unit === unit.value)) unit.value = wrong[0]!.unit
    await nextTick(); summary.value?.focus(); return
  }
  busy.value = true
  try {
    const { items } = await api.saveGuidePrices({ items: guidePricesFromRows(rows.value), reason: reason.value.trim() })
    data.value = { prices: items, release: data.value?.release }
  } catch (cause) { failure.value = cause } finally { busy.value = false }
}
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('vendor.guidePrices.title')" :description="t('vendor.guidePrices.hint')" />
    <SharedPageState :loading="pending && !data" :error="error" @retry="refresh">
      <div v-if="data" class="grid gap-(--liwan-gap-card)">
        <SharedUnsavedChanges :dirty="dirty" />
        <UAlert v-if="!data.prices.length" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.guidePrices.empty')" :description="t('vendor.guidePrices.emptyHint')" data-testid="guide-prices-empty" />
        <SharedSettingsCard id="guide-prices" :title="t('vendor.guidePrices.tableTitle')" :description="t('vendor.guidePrices.tableHint')" :can-edit="canEdit" :dirty="dirty" :saving="busy" :message="failure ? t(commercialErrorKey(failure)) : ''" data-testid="guide-prices-card" @save="save" @revert="reset">
          <SharedErrorSummary ref="summary" :title="t('vendor.guidePrices.errorSummary')" :errors="summaryErrors" />
          <div><SharedSegmentedControl v-model="unit" :items="unitItems" :label="t('vendor.guidePrices.unitLabel')" /></div>
          <p v-if="!canEdit" class="text-sm text-muted" data-testid="guide-prices-readonly">{{ t('vendor.guidePrices.readOnly') }}</p>
          <ul class="divide-y divide-default" data-testid="guide-prices-rows">
            <li v-for="row in shown" :key="fieldOf(row)" class="py-4">
              <SharedFormField :name="fieldOf(row)" :label="nameOf(row.item)" :error="problemOf(row)" :submitted="attempted">
                <div class="mt-1 grid gap-3 sm:grid-cols-3">
                  <label class="grid gap-1 text-sm text-muted">{{ t('vendor.agreements.guide') }} ({{ t('vendor.common.sar') }})<UInput v-model="row.guide" inputmode="decimal" dir="ltr" class="w-full" :disabled="locked" :aria-label="`${nameOf(row.item)}: ${t('vendor.agreements.guide')}`" /></label>
                  <label class="grid gap-1 text-sm text-muted">{{ t('vendor.agreements.floor') }} ({{ t('vendor.common.sar') }})<UInput v-model="row.floor" inputmode="decimal" dir="ltr" class="w-full" :disabled="locked" :aria-label="`${nameOf(row.item)}: ${t('vendor.agreements.floor')}`" /></label>
                  <label v-if="isCapacityItem(row.item)" class="grid gap-1 text-sm text-muted">{{ t('vendor.guidePrices.included') }}<UInput v-model="row.included" inputmode="numeric" dir="ltr" class="w-full" :disabled="locked" :aria-label="`${nameOf(row.item)}: ${t('vendor.guidePrices.included')}`" /></label>
                </div>
              </SharedFormField>
            </li>
          </ul>
          <SharedFormField v-if="canEdit" name="reason" :label="t('vendor.common.reason')" required :error="dirty ? reasonError : undefined" :submitted="attempted"><UTextarea v-model="reason" :maxlength="1000" class="w-full" :disabled="locked" /></SharedFormField>
        </SharedSettingsCard>
      </div>
    </SharedPageState>
  </SharedSettingsPage>
</template>
