<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { AppointmentType } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useAppointmentTypeMutation, useAppointmentTypes } from '@/composables/appointments/useAppointmentTypes'
import { APPOINTMENT_PAGE_SIZE, APPOINTMENT_SEARCH_LIMIT, appointmentListQuery, paginateClientFilter } from '@/utils/appointmentList'
import { lastPageOffset, parseOffset } from '@/utils/routeQuery'

const props = defineProps<{ background?: boolean }>()

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const { can } = useAccess()
const hydrated = useHydrated()

const PAGE_SIZE = APPOINTMENT_PAGE_SIZE
const scope = computed<'active' | 'archived'>(() => route.query.scope === 'archived' ? 'archived' : 'active')
const searchQuery = computed(() => typeof route.query.q === 'string' ? route.query.q : '')
const needle = computed(() => searchQuery.value.trim().toLowerCase())
const searching = computed(() => needle.value.length > 0)
const offset = computed(() => parseOffset(route.query.offset))

const canRead = computed(() => hydrated.value && can('appointments.bookings.read'))
const canManage = computed(() => can('appointments.bookings.manage'))

const types = useAppointmentTypes(() => ({
  active: scope.value === 'archived' ? 'false' : 'true',
  limit: searching.value ? APPOINTMENT_SEARCH_LIMIT : PAGE_SIZE,
  offset: searching.value ? 0 : offset.value,
}), canRead)
const mutation = useAppointmentTypeMutation()

const rawItems = computed(() => types.data.value?.items ?? [])
const serverTotal = computed(() => types.data.value?.total ?? 0)
const filteredItems = computed(() => {
  if (!searching.value) return rawItems.value
  return rawItems.value.filter(row =>
    row.name.toLowerCase().includes(needle.value)
    || (row.location?.toLowerCase().includes(needle.value) ?? false)
    || String(row.id).includes(needle.value),
  )
})
const clientPage = computed(() => paginateClientFilter(filteredItems.value, offset.value, PAGE_SIZE))
const items = computed(() => searching.value ? clientPage.value.items : rawItems.value)
const total = computed(() => searching.value ? clientPage.value.total : serverTotal.value)
const page = computed(() => searching.value ? clientPage.value.page : Math.floor(offset.value / PAGE_SIZE) + 1)
const pages = computed(() => searching.value ? clientPage.value.pages : Math.max(1, Math.ceil(serverTotal.value / PAGE_SIZE)))
const searchTruncated = computed(() => searching.value && serverTotal.value > APPOINTMENT_SEARCH_LIMIT)

const scopeItems = computed(() => [
  { value: 'active', label: t('appointments.types.active') },
  { value: 'archived', label: t('appointments.types.archived') },
])

const activeFilterCount = computed(() => Number(Boolean(searchQuery.value.trim())))

const confirming = ref<{ type: AppointmentType; action: 'archive' | 'unarchive' } | null>(null)
const failure = ref<string | null>(null)

function writeQuery(patch: Record<string, string | null | undefined>, resetOffset = true) {
  if (props.background) return
  void router.replace({ query: appointmentListQuery(route.query, patch, resetOffset) as Record<string, string | string[]> })
}

function setPage(nextPage: number) {
  if (!hydrated.value || types.isFetching.value || nextPage < 1 || nextPage > pages.value) return
  const nextOffset = (nextPage - 1) * PAGE_SIZE
  writeQuery({ offset: nextOffset > 0 ? String(nextOffset) : undefined }, false)
}

watch([total, offset, () => types.data.value, () => types.isFetching.value], () => {
  if (props.background || !types.data.value || types.isFetching.value) return
  if (offset.value === 0 || items.value.length > 0) return
  const next = lastPageOffset(total.value, PAGE_SIZE)
  if (next === offset.value) return
  writeQuery({ offset: next > 0 ? String(next) : undefined }, false)
})

const createTo = computed(() => canManage.value
  ? { path: '/appointments/types/new', query: returnToQuery(route.fullPath) }
  : undefined)

const editTo = (id: number) => ({ path: `/appointments/types/${id}/edit`, query: returnToQuery(route.fullPath) })

function rowActions(row: AppointmentType): RowAction[] {
  if (!canManage.value) return []
  return [
    { label: t('app.edit'), icon: 'i-lucide-pencil', to: editTo(row.id) },
    row.active
      ? { label: t('appointments.types.actions.archive'), icon: 'i-lucide-archive', destructive: true, onSelect: () => { confirming.value = { type: row, action: 'archive' } } }
      : { label: t('appointments.types.actions.restore'), icon: 'i-lucide-archive-restore', onSelect: () => { confirming.value = { type: row, action: 'unarchive' } } },
  ]
}

async function runConfirm() {
  const target = confirming.value
  if (!target || !hydrated.value || mutation.isPending.value) return
  failure.value = null
  try {
    await mutation.mutateAsync({ action: target.action, id: target.type.id })
    confirming.value = null
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}

const columns = computed<TableColumn<AppointmentType>[]>(() => [
  { id: 'record', header: () => recordNumberHeader(t), meta: { class: { th: 'w-14 px-2', td: 'w-14 px-2' } } },
  { accessorKey: 'name', header: t('appointments.types.columns.name'), meta: { title: true, class: { th: 'min-w-48', td: 'max-w-0' } } },
  { accessorKey: 'duration_minutes', header: t('appointments.types.columns.duration'), meta: { class: { th: 'w-28', td: 'w-28 whitespace-nowrap' } } },
  { accessorKey: 'slot_minutes', header: t('appointments.types.columns.slot'), meta: { class: { th: 'w-28', td: 'w-28 whitespace-nowrap' } } },
  { accessorKey: 'modifications_deadline_hours', header: t('appointments.types.columns.deadline'), meta: { class: { th: 'w-44', td: 'w-44 whitespace-nowrap' } } },
  { accessorKey: 'location', header: t('appointments.types.columns.location'), meta: { class: { th: 'w-40', td: 'w-40 max-w-0' } } },
  { accessorKey: 'active', header: t('appointments.types.columns.status'), meta: { class: { th: 'w-28', td: 'w-28 whitespace-nowrap' } } },
  ...(canManage.value ? [{ id: 'actions', header: '', meta: { class: { th: 'w-14', td: 'w-14 text-end' } } }] : []),
])

defineExpose({ total, hasData: computed(() => Boolean(types.data.value)), createTo })
</script>

<template>
  <div class="liwan-page-stack">
    <UAlert
      v-if="searchTruncated"
      color="info"
      variant="subtle"
      icon="i-lucide-info"
      :title="t('appointments.list.searchTruncated', { limit: APPOINTMENT_SEARCH_LIMIT, total: serverTotal })"
      data-testid="appointment-types-search-truncated"
    />
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointment-types-error" />
    <SharedInlineConfirm
      v-if="confirming"
      :title="t(confirming.action === 'archive' ? 'appointments.types.actions.archiveConfirm' : 'appointments.types.actions.restoreConfirm', { name: confirming.type.name })"
      :confirm-label="t(confirming.action === 'archive' ? 'appointments.types.actions.archive' : 'appointments.types.actions.restore')"
      :color="confirming.action === 'archive' ? 'error' : 'primary'"
      :pending="mutation.isPending.value"
      :disabled="!hydrated"
      data-testid="appointment-types-confirm"
      @confirm="runConfirm"
      @cancel="confirming = null"
    />
    <SharedListCard>
      <template #filters>
        <SharedFilterBar
          embedded
          class="w-full"
          :active-count="activeFilterCount"
          :clear-label="t('appointments.list.clear')"
          :disabled="!hydrated"
          @clear="writeQuery({ q: undefined })"
        >
          <template #search>
            <UInput
              :model-value="searchQuery"
              icon="i-lucide-search"
              class="w-full"
              data-shortcut-search
              :placeholder="t('appointments.types.search')"
              :aria-label="t('appointments.types.search')"
              :disabled="!hydrated"
              data-testid="appointment-types-search"
              @update:model-value="value => writeQuery({ q: String(value) || undefined })"
            />
          </template>
          <template #scope>
            <SharedSegmentedControl
              :label="t('appointments.types.scope')"
              :items="scopeItems"
              :model-value="scope"
              :disabled="!hydrated"
              data-testid="appointment-types-scope"
              @update:model-value="value => writeQuery({ scope: value === 'archived' ? 'archived' : undefined })"
            />
          </template>
        </SharedFilterBar>
      </template>

      <SharedDataTable
        bare
        :rows="items"
        :columns="columns"
        row-key="id"
        :row-to="canManage ? row => editTo(row.id) : undefined"
        :loading="types.isLoading.value"
        :error="types.error.value"
        :empty-text="t(activeFilterCount ? 'app.noResults' : (scope === 'archived' ? 'appointments.types.emptyArchived' : 'appointments.types.empty'))"
        :caption="t('appointments.types.title')"
        data-testid="appointment-types-table"
        @retry="types.refetch()"
      >
        <template #record-cell="{ row }">
          <SharedRecordNumber :value="row.original.id" />
        </template>
        <template #name-cell="{ row }">
          <NuxtLink
            v-if="canManage"
            :to="editTo(row.original.id)"
            class="block min-w-0 truncate text-base font-semibold text-highlighted hover:underline"
            :title="row.original.name"
          >{{ row.original.name }}</NuxtLink>
          <span v-else class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.name">{{ row.original.name }}</span>
        </template>
        <template #duration_minutes-cell="{ row }">
          <span class="tabular-nums">{{ t('appointments.duration', { count: row.original.duration_minutes }, row.original.duration_minutes) }}</span>
        </template>
        <template #slot_minutes-cell="{ row }">
          <span class="tabular-nums">{{ t('appointments.duration', { count: row.original.slot_minutes }, row.original.slot_minutes) }}</span>
        </template>
        <template #modifications_deadline_hours-cell="{ row }">
          <span class="text-sm text-muted tabular-nums">
            {{ row.original.own_deadline_hours === null
              ? t('appointments.types.followsCompany', { hours: row.original.modifications_deadline_hours })
              : t('appointments.types.ownHours', { hours: row.original.own_deadline_hours }) }}
          </span>
        </template>
        <template #location-cell="{ row }">
          <span class="block truncate text-muted" :title="row.original.location ?? ''">{{ row.original.location || '—' }}</span>
        </template>
        <template #active-cell="{ row }">
          <SharedStatusBadge
            :tone="row.original.active ? 'success' : 'neutral'"
            :label="t(row.original.active ? 'appointments.types.statusActive' : 'appointments.types.statusArchived')"
          />
        </template>
        <template #actions-cell="{ row }">
          <SharedRowActions :actions="rowActions(row.original)" :label="row.original.name" :disabled="!hydrated" />
        </template>
        <template #mobile-row="{ row }">
          <div class="flex min-w-0 items-start justify-between gap-2">
            <div class="grid min-w-0 gap-1">
              <NuxtLink v-if="canManage" :to="editTo(row.id)" class="break-words font-semibold text-highlighted hover:underline">{{ row.name }}</NuxtLink>
              <span v-else class="break-words font-semibold text-highlighted">{{ row.name }}</span>
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted tabular-nums">
                <SharedRecordNumber :value="row.id" />
                <span>{{ t('appointments.duration', { count: row.duration_minutes }, row.duration_minutes) }}</span>
                <span v-if="row.location" class="truncate">{{ row.location }}</span>
              </div>
            </div>
            <div class="flex shrink-0 items-center gap-2">
              <SharedStatusBadge :tone="row.active ? 'success' : 'neutral'" :label="t(row.active ? 'appointments.types.statusActive' : 'appointments.types.statusArchived')" />
              <SharedRowActions v-if="canManage" :actions="rowActions(row)" :label="row.name" :disabled="!hydrated" />
            </div>
          </div>
        </template>
        <template #emptyAction>
          <UButton
            v-if="createTo && scope === 'active'"
            :to="createTo"
            icon="i-lucide-plus"
            :label="t('appointments.types.new')"
            :disabled="!hydrated"
            data-testid="appointment-types-empty-new"
          />
        </template>
      </SharedDataTable>

      <template v-if="!types.error.value && items.length" #footer>
        <SharedListFooter
          :count-label="t('appointments.types.footer', { shown: items.length, total }, total)"
          count-test-id="appointment-types-count"
          :page="page"
          :pages="pages"
          :disabled="types.isFetching.value || !hydrated"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </div>
</template>
