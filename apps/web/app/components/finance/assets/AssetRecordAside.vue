<script setup lang="ts">
import Money from '../invoices/Money.vue'
import { assetDuration } from './assetMethod'
import type { AssetRecordState } from './useAssetRecord'

// The aside of an asset's record page: its properties and the depreciation method it follows.
defineProps<{ record: AssetRecordState }>()
const { t, n } = useI18n()
const sections = useTenantSections()
</script>

<template>
  <SharedPropertiesPanel v-if="record.asset">
    <SharedPropertyRow :label="t('financeAssets.columns.code')"><bdi class="tabular-nums">{{ record.asset.code || t('app.notAvailable') }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeAssets.columns.profile')" :value="record.asset.profile.name" />
    <SharedPropertyRow :label="t('financeAssets.record.partner')" :value="record.asset.partner?.name ?? null" />
    <SharedPropertyRow :label="t('financeAssets.columns.dateStart')"><bdi class="tabular-nums">{{ record.asset.date_start }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="record.asset.opening_date" :label="t('financeAssets.form.openingDate')"><bdi dir="ltr" class="tabular-nums">{{ record.asset.opening_date }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeAssets.record.method')" :value="t(`financeAssets.methods.${record.asset.method}`)" />
    <SharedPropertyRow v-if="record.asset.method === 'degressive'" :label="t('financeAssets.record.progressFactor')" :value="n(record.asset.method_progress_factor)" />
    <SharedPropertyRow :label="t('financeAssets.record.duration')" :value="assetDuration(record.asset, t)" />
    <SharedPropertyRow :label="t('financeAssets.record.period')" :value="t(`financeAssets.periods.${record.asset.method_period}`)" />
    <SharedPropertyRow :label="t('financeAssets.record.prorata')" :value="t(record.asset.prorata ? 'financeAssets.record.prorataYes' : 'financeAssets.record.prorataNo')" />
    <SharedPropertyRow :label="t('financeAssets.record.currency')" :value="record.asset.currency" />
    <SharedPropertyRow :label="t('financeAssets.columns.purchaseValue')"><Money :amount="record.asset.purchase_value" :currency="record.asset.currency" /></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeAssets.record.salvageValue')"><Money :amount="record.asset.salvage_value" :currency="record.asset.currency" /></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeAssets.record.depreciationBase')"><Money :amount="record.asset.depreciation_base" :currency="record.asset.currency" /></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeAssets.record.valueDepreciated')"><Money :amount="record.asset.value_depreciated" :currency="record.asset.currency" /></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeAssets.columns.valueResidual')"><Money :amount="record.asset.value_residual" :currency="record.asset.currency" /></SharedPropertyRow>
    <SharedPropertyRow v-if="record.asset.bill_linked" :label="t('financeAssets.record.billLinked')" :value="t('financeAssets.record.billLinkedHint')" />
    <SharedPropertyRow v-if="sections['finance.analytic'] !== false && record.asset.analytic_distribution.length" :label="t('financeAssets.analytic.title')">
      <ul>
        <li v-for="share in record.asset.analytic_distribution" :key="share.account.id">{{ share.account.name }} · <bdi>{{ n(share.percent / 100, { style: 'percent', maximumFractionDigits: 2 }) }}</bdi></li>
      </ul>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
