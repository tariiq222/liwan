<script setup lang="ts" generic="Row extends object">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'

// The card every inventory list draws: the filter bar (its `filters` slot holds the fields after the search box), the
// table with the cells the list's own slots fill, the empty and error states and the pager. The list owns its columns
// and filters; this owns the layout and the states, so the five lists behave alike.
const props = defineProps<{
  rows: Row[]
  columns: TableColumn<Row>[]
  rowKey: keyof Row | ((row: Row) => string | number)
  caption: string
  total: number
  page: number
  pageSize: number
  loading: boolean
  fetching: boolean
  error: unknown
  activeCount: number
  hydrated: boolean
  emptyIcon: string
  emptyTitle: string
  searchLabel?: string
  footerLabel: string
  rowTo?: (row: Row) => RouteLocationRaw
  testId: string
}>()
const search = defineModel<string>('search', { default: '' })
const emit = defineEmits<{ retry: []; clear: []; submit: []; 'update:page': [page: number] }>()
const { t } = useI18n()
const slots = useSlots()
// Only the `<column>-cell` slots reach the table; `filters` belongs to the bar.
const cellSlots = computed(() => Object.keys(slots).filter(name => name.endsWith('-cell')))
const pages = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)))
const showEmpty = computed(() => !props.loading && !props.error && props.rows.length === 0)
</script>

<template>
  <SharedListCard>
    <template #filters>
      <SharedFilterBar embedded class="w-full" :active-count="activeCount" :default-open="activeCount > Number(!!search)" :disabled="!hydrated" @clear="emit('clear')">
        <template v-if="searchLabel" #search>
          <form @submit.prevent="emit('submit')">
            <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="searchLabel" :aria-label="searchLabel" :disabled="!hydrated" />
          </form>
        </template>
        <slot name="filters" />
      </SharedFilterBar>
    </template>
    <SharedPageState :error="error" :keep-content="rows.length > 0" @retry="emit('retry')">
      <SharedEmptyState v-if="showEmpty" :icon="activeCount ? 'i-lucide-filter-x' : emptyIcon" class="m-(--liwan-card-pad-dense)" :title="activeCount ? t('app.noResults') : emptyTitle" />
      <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,720px)]">
        <SharedDataTable bare :rows="rows" :columns="columns" :row-key="rowKey" :row-to="rowTo" :loading="loading" :caption="caption" :data-testid="`${testId}-table`">
          <template v-for="name in cellSlots" :key="name" #[name]="slotProps">
            <slot :name="name" v-bind="slotProps ?? {}" />
          </template>
        </SharedDataTable>
      </div>
    </SharedPageState>
    <template v-if="!loading && !error && !showEmpty" #footer>
      <SharedListFooter :count-label="footerLabel" :page="page" :pages="pages" :disabled="!hydrated || fetching" :count-test-id="`${testId}-count`" @update:page="value => emit('update:page', value)" />
    </template>
  </SharedListCard>
</template>
