<script setup lang="ts">
import FinanceEntryTemplateList from '@/components/finance/templates/FinanceEntryTemplateList.vue'
import { TEMPLATES_PATH, templateFiltersFromQuery, templateListParams } from '@/components/finance/templates/templateModel'
import { useListFilterQuery, useListLocation } from '@/components/finance/invoices/listLocation'
import { useFinanceEntryTemplateList } from '@/composables/finance/useFinanceRecurring'

const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('finance.entries.read'))
const filterQuery = useListFilterQuery(TEMPLATES_PATH, false)
const filters = computed(() => templateFiltersFromQuery(filterQuery.value))
const query = useFinanceEntryTemplateList(() => templateListParams(filters.value), allowed)
const location = useListLocation(TEMPLATES_PATH, false)
const total = computed(() => query.data.value?.total ?? 0)
const tags = computed(() => query.data.value ? [{ label: t('finance.recurring.templates.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
const createTo = computed(() => can('finance.entries.manage') ? { path: `${TEMPLATES_PATH}/new`, query: { returnTo: location.value } } : undefined)
</script>

<template>
  <SharedListPage :title="t('finance.recurring.templates.title')" :tags="tags" :create-to="createTo" :create-label="t('finance.recurring.templates.new')" create-test-id="finance-template-new">
    <FinanceEntryTemplateList />
  </SharedListPage>
</template>
