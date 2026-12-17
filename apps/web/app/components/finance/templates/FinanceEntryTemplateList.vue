<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceEntryTemplate } from '@liwan/contracts'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { useFinanceEntryTemplateList } from '@/composables/finance/useFinanceRecurring'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo, useListLocation } from '../invoices/listLocation'
import {
  TEMPLATE_PAGE_SIZE,
  TEMPLATES_PATH,
  templateActiveFilterCount,
  templateFiltersFromQuery,
  templateListParams,
  templateRecordPath,
} from './templateModel'

// The list card of recurring entry templates, also used as the background of `/finance/accounting/templates/new`.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('finance.entries.read'))
const { hydrated, filterQuery, search, update } = useRouteListFilters({
  background: () => props.background,
  fallbackPath: () => TEMPLATES_PATH,
  safeReturnTo: listReturnTo(TEMPLATES_PATH),
})
const filters = computed(() => templateFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => templateActiveFilterCount(filters.value))
const query = useFinanceEntryTemplateList(() => templateListParams(filters.value), allowed)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / TEMPLATE_PAGE_SIZE)))
const showEmpty = computed(() => !query.isPending.value && !query.error.value && items.value.length === 0)

const listLocation = useListLocation(TEMPLATES_PATH, props.background)
const createTo = computed(() => can('finance.entries.manage') && !props.background ? { path: `${TEMPLATES_PATH}/new`, query: { returnTo: listLocation.value } } : undefined)
const recordTo = (template: FinanceEntryTemplate) => ({ path: templateRecordPath(template.id), query: { returnTo: listLocation.value } })

function clearFilters() {
  search.value = ''
  void update({ q: undefined, page: undefined })
}

const columns = computed<TableColumn<FinanceEntryTemplate>[]>(() => [
  { id: 'record_number', header: () => recordNumberHeader(t), meta: { class: { th: 'w-[48px] min-w-[48px] px-2', td: 'w-[48px] min-w-[48px] px-2' } } },
  { id: 'name', header: t('finance.recurring.templates.columns.name'), meta: { title: true } },
  { id: 'journal', header: t('finance.recurring.templates.columns.journal') },
  { id: 'ref', header: t('finance.recurring.templates.columns.ref') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('financeAccounting.forbidden')" />
  <SharedListCard v-else>
    <template #filters>
      <SharedFilterBar embedded class="w-full" :active-count="activeCount" :disabled="!hydrated" @clear="clearFilters">
        <template #search>
          <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
            <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('finance.recurring.templates.search')" :aria-label="t('finance.recurring.templates.search')" :disabled="!hydrated" data-testid="finance-template-search" />
          </form>
        </template>
      </SharedFilterBar>
    </template>
    <SharedPageState :error="query.error.value" :keep-content="items.length > 0" @retry="query.refetch">
      <SharedEmptyState
        v-if="showEmpty"
        :icon="activeCount ? 'i-lucide-filter-x' : 'i-lucide-file-spreadsheet'"
        class="m-(--liwan-card-pad-dense)"
        :title="t(activeCount ? 'app.noResults' : 'finance.recurring.templates.empty')"
        :description="activeCount ? undefined : t('finance.recurring.templates.emptyHint')"
      >
        <template v-if="activeCount" #action>
          <UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('finance.partners.clear')" @click="clearFilters" />
        </template>
        <template v-else-if="createTo" #action>
          <UButton :to="createTo" icon="i-lucide-plus" :disabled="!hydrated" :label="t('finance.recurring.templates.new')" />
        </template>
      </SharedEmptyState>
      <div v-else class="min-w-0">
        <SharedDataTable bare fill-title :rows="items" :columns="columns" row-key="id" :row-to="recordTo" :loading="query.isPending.value" :caption="t('finance.recurring.templates.title')">
          <template #record_number-cell="{ row }"><SharedRecordNumber :value="row.original.id" /></template>
          <template #name-cell="{ row }">
            <NuxtLink :to="recordTo(row.original)" class="block min-w-0 truncate font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :title="row.original.name" :data-testid="`finance-template-row-${row.original.id}`" @click="!hydrated && $event.preventDefault()">{{ row.original.name }}</NuxtLink>
          </template>
          <template #journal-cell="{ row }">{{ row.original.journal.name }}</template>
          <template #ref-cell="{ row }">{{ row.original.ref || dash }}</template>
          <template #mobile-row="{ row }">
            <NuxtLink :to="recordTo(row)" class="flex min-w-0 flex-col gap-1.5">
              <span class="min-w-0 truncate font-semibold text-highlighted">{{ row.name }}</span>
              <span class="truncate text-sm text-muted">{{ row.journal.name }}<template v-if="row.ref"> · {{ row.ref }}</template></span>
            </NuxtLink>
          </template>
        </SharedDataTable>
      </div>
    </SharedPageState>
    <template v-if="query.data.value && !showEmpty" #footer>
      <SharedListFooter :count-label="t('finance.recurring.templates.footer', { shown: items.length, total }, total)" :page="filters.page" :pages="pages" :disabled="!hydrated || query.isFetching.value" count-test-id="finance-template-count" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" />
    </template>
  </SharedListCard>
</template>
