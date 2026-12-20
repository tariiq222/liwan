<script setup lang="ts">
import type { InboxCostReport } from '@liwan/contracts'
import InboxChartPanel from './InboxChartPanel.vue'
import {
  costByCategoryChart, dailyCostChart, hasCostCategories, hasCostSeries, hasVolumeByType, volumeByTypeChart,
} from '../../../composables/inbox/inboxReportCharts'
import { currencyLabel } from '../../../utils/formatCurrency'

// The three charts of the cost page: daily cost, cost by pricing category and volume by pricing type (Meta's figures).
const props = defineProps<{ report: InboxCostReport }>()
const { t, locale } = useI18n()

const currencyCode = computed(() => props.report.currency?.trim() || null)
const currencyUnit = computed(() => (currencyCode.value ? currencyLabel(currencyCode.value, locale.value) : null))
const dailyTitle = computed(() => currencyUnit.value
  ? `${t('inbox.reports.costs.charts.daily.title')} (${currencyUnit.value})`
  : t('inbox.reports.costs.charts.daily.title'))
const dailySeries = computed(() => currencyUnit.value
  ? `${t('inbox.reports.costs.charts.daily.series')} (${currencyUnit.value})`
  : t('inbox.reports.costs.charts.daily.series'))
const daily = computed(() => dailyCostChart(props.report.series, dailySeries.value))
const category = computed(() => costByCategoryChart(
  props.report.by_category, value => t(`inbox.reports.costs.category.${value}`), t('inbox.reports.costs.charts.category.centerSub'), props.report.currency, locale.value,
))
const type = computed(() => volumeByTypeChart(props.report.by_category, value => t(`inbox.reports.costs.type.${value}`), t('inbox.reports.costs.charts.type.series')))
</script>

<template>
  <InboxChartPanel
    test-id="inbox-chart-cost-daily" span="full" size="lg"
    :title="dailyTitle" :description="t('inbox.reports.costs.charts.daily.description')" :empty-text="t('inbox.reports.costs.charts.daily.empty')"
    :chart="daily" :has-data="hasCostSeries(report.series)"
  />
  <InboxChartPanel
    test-id="inbox-chart-cost-category" variant="donut-text"
    :title="t('inbox.reports.costs.charts.category.title')" :description="t('inbox.reports.costs.charts.category.description')" :empty-text="t('inbox.reports.costs.charts.category.empty')"
    :chart="category" :has-data="hasCostCategories(report.by_category)"
  />
  <InboxChartPanel
    test-id="inbox-chart-cost-type"
    :title="t('inbox.reports.costs.charts.type.title')" :description="t('inbox.reports.costs.charts.type.description')" :empty-text="t('inbox.reports.costs.charts.type.empty')"
    :chart="type" :has-data="hasVolumeByType(report.by_category)"
  />
</template>
