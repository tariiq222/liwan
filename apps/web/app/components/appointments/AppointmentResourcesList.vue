<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { AppointmentResource } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useAppointmentResourceMutation, useAppointmentResources } from '@/composables/appointments/useAppointmentResources'
import { APPOINTMENT_PAGE_SIZE, appointmentListQuery } from '@/utils/appointmentList'
import { lastPageOffset, parseOffset } from '@/utils/routeQuery'

const props = defineProps<{ background?: boolean }>()

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const { can } = useAccess()
const hydrated = useHydrated()

const ALL = '__all__'
const PAGE_SIZE = APPOINTMENT_PAGE_SIZE
const scope = computed<'active' | 'archived'>(() => route.query.scope === 'archived' ? 'archived' : 'active')
const kind = computed<AppointmentResource['type'] | undefined>(() =>
  route.query.type === 'material' || route.query.type === 'user' ? route.query.type : undefined,
)
const searchQuery = computed(() => typeof route.query.q === 'string' ? route.query.q : '')
const offset = computed(() => parseOffset(route.query.offset))

const canRead = computed(() => hydrated.value && can('appointments.bookings.read'))
const canManage = computed(() => can('appointments.bookings.manage'))

const resources = useAppointmentResources(() => ({
  active: scope.value === 'archived' ? 'false' : 'true',
  ...(kind.value ? { type: kind.value } : {}),
  ...(searchQuery.value.trim() ? { q: searchQuery.value.trim() } : {}),
  limit: PAGE_SIZE,
  offset: offset.value,
}), canRead)
const mutation = useAppointmentResourceMutation()

const items = computed(() => resources.data.value?.items ?? [])
const total = computed(() => resources.data.value?.total ?? 0)
const page = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

const scopeItems = computed(() => [
  { value: 'active', label: t('appointments.resources.active') },
  { value: 'archived', label: t('appointments.resources.archived') },
])
const kindItems = computed(() => [
  { value: ALL, label: t('appointments.resources.allKinds') },
  { value: 'material', label: t('appointments.resources.kinds.material') },
  { value: 'user', label: t('appointments.resources.kinds.user') },
])

const activeFilterCount = computed(() => Number(Boolean(kind.value)) + Number(Boolean(searchQuery.value.trim())))

const editing = ref<AppointmentResource | null>(null)
const editName = ref('')
const editAttempted = ref(false)
const confirming = ref<{ resource: AppointmentResource; action: 'archive' | 'unarchive' } | null>(null)
const failure = ref<string | null>(null)

function writeQuery(patch: Record<string, string | null | undefined>, resetOffset = true) {
  if (props.background) return
  void router.replace({ query: appointmentListQuery(route.query, patch, resetOffset) as Record<string, string | string[]> })
}

function setPage(nextPage: number) {
  if (!hydrated.value || resources.isFetching.value || nextPage < 1 || nextPage > pages.value) return
  const nextOffset = (nextPage - 1) * PAGE_SIZE
  writeQuery({ offset: nextOffset > 0 ? String(nextOffset) : undefined }, false)
}

watch([total, offset, () => resources.data.value, () => resources.isFetching.value], () => {
  if (props.background || !resources.data.value || resources.isFetching.value) return
  if (offset.value === 0 || items.value.length > 0) return
  const next = lastPageOffset(total.value, PAGE_SIZE)
  if (next === offset.value) return
  writeQuery({ offset: next > 0 ? String(next) : undefined }, false)
})

function startRename(resource: AppointmentResource) {
  confirming.value = null
  failure.value = null
  editing.value = resource
  editName.value = resource.name
  editAttempted.value = false
}

async function saveRename() {
  editAttempted.value = true
  const target = editing.value
  if (!target || !hydrated.value || mutation.isPending.value || !editName.value.trim()) return
  failure.value = null
  try {
    await mutation.mutateAsync({ action: 'update', id: target.id, body: { name: editName.value.trim() } })
    editing.value = null
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}

async function runConfirm() {
  const target = confirming.value
  if (!target || !hydrated.value || mutation.isPending.value) return
  failure.value = null
  try {
    await mutation.mutateAsync({ action: target.action, id: target.resource.id })
    confirming.value = null
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}

const createTo = computed(() => canManage.value
  ? { path: '/appointments/resources/new', query: returnToQuery(route.fullPath) }
  : undefined)

function rowActions(row: AppointmentResource): RowAction[] {
  if (!canManage.value || row.type !== 'material') return []
  return [
    { label: t('appointments.resources.actions.rename'), icon: 'i-lucide-pencil', onSelect: () => startRename(row) },
    row.active
      ? { label: t('appointments.resources.actions.archive'), icon: 'i-lucide-archive', destructive: true, onSelect: () => { editing.value = null; confirming.value = { resource: row, action: 'archive' } } }
      : { label: t('appointments.resources.actions.restore'), icon: 'i-lucide-archive-restore', onSelect: () => { editing.value = null; confirming.value = { resource: row, action: 'unarchive' } } },
  ]
}

const columns = computed<TableColumn<AppointmentResource>[]>(() => [
  { id: 'record', header: () => recordNumberHeader(t), meta: { class: { th: 'w-14 px-2', td: 'w-14 px-2' } } },
  { accessorKey: 'name', header: t('appointments.resources.columns.name'), meta: { title: true, class: { th: 'min-w-48', td: 'max-w-0' } } },
  { accessorKey: 'type', header: t('appointments.resources.columns.kind'), meta: { class: { th: 'w-56', td: 'w-56 whitespace-nowrap' } } },
  { accessorKey: 'active', header: t('appointments.resources.columns.status'), meta: { class: { th: 'w-28', td: 'w-28 whitespace-nowrap' } } },
  ...(canManage.value ? [{ id: 'actions', header: '', meta: { class: { th: 'w-20', td: 'w-20 text-end' } } }] : []),
])

defineExpose({ total, hasData: computed(() => Boolean(resources.data.value)), createTo })
</script>

<template>
  <div class="liwan-page-stack">
    <SharedRecordSection variant="tinted">
      <p class="text-sm text-muted">{{ t('appointments.resources.hrReadOnlyHint') }}</p>
    </SharedRecordSection>

    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointment-resources-error" />

    <SharedRecordSection v-if="editing" variant="panel" :title="t('appointments.resources.form.renameTitle')" data-testid="appointment-resource-rename">
      <form class="liwan-form" novalidate @submit.prevent="saveRename">
        <SharedUnsavedChanges :dirty="editName !== editing.name" />
        <SharedFormField
          :label="t('appointments.resources.form.name')"
          name="resource-edit-name"
          required
          :error="editAttempted && !editName.trim() ? t('appointments.resources.form.nameRequired') : undefined"
          :submitted="editAttempted"
        >
          <UInput v-model="editName" class="w-full" :disabled="!hydrated || mutation.isPending.value" data-testid="appointment-resource-rename-input" />
        </SharedFormField>
        <SharedFormActions>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton type="button" color="neutral" variant="outline" :disabled="mutation.isPending.value" :label="t('app.cancel')" @click="editing = null" />
            <UButton type="submit" :disabled="!hydrated || mutation.isPending.value" :loading="mutation.isPending.value" :label="t('app.saveChanges')" data-testid="appointment-resource-rename-save" />
          </div>
        </SharedFormActions>
      </form>
    </SharedRecordSection>

    <SharedInlineConfirm
      v-if="confirming"
      :title="t(confirming.action === 'archive' ? 'appointments.resources.actions.archiveConfirm' : 'appointments.resources.actions.restoreConfirm', { name: confirming.resource.name })"
      :confirm-label="t(confirming.action === 'archive' ? 'appointments.resources.actions.archive' : 'appointments.resources.actions.restore')"
      :color="confirming.action === 'archive' ? 'error' : 'primary'"
      :pending="mutation.isPending.value"
      :disabled="!hydrated"
      data-testid="appointment-resources-confirm"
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
          @clear="writeQuery({ q: undefined, type: undefined })"
        >
          <template #search>
            <UInput
              :model-value="searchQuery"
              icon="i-lucide-search"
              class="w-full"
              data-shortcut-search
              :placeholder="t('appointments.resources.search')"
              :aria-label="t('appointments.resources.search')"
              :disabled="!hydrated"
              data-testid="appointment-resources-search"
              @update:model-value="value => writeQuery({ q: String(value) || undefined })"
            />
          </template>
          <USelect
            :model-value="kind ?? ALL"
            :items="kindItems"
            icon="i-lucide-filter"
            class="w-full md:w-44"
            :aria-label="t('appointments.resources.kindFilter')"
            :disabled="!hydrated"
            data-testid="appointment-resources-kind"
            @update:model-value="value => writeQuery({ type: value === ALL ? undefined : String(value) })"
          />
          <template #scope>
            <SharedSegmentedControl
              :label="t('appointments.resources.scope')"
              :items="scopeItems"
              :model-value="scope"
              :disabled="!hydrated"
              data-testid="appointment-resources-scope"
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
        :loading="resources.isLoading.value"
        :error="resources.error.value"
        :empty-text="t(activeFilterCount ? 'app.noResults' : (scope === 'archived' ? 'appointments.resources.emptyArchived' : 'appointments.resources.empty'))"
        :caption="t('appointments.resources.title')"
        data-testid="appointment-resources-table"
        @retry="resources.refetch()"
      >
        <template #record-cell="{ row }">
          <SharedRecordNumber :value="row.original.id" />
        </template>
        <template #name-cell="{ row }">
          <span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.name">{{ row.original.name }}</span>
        </template>
        <template #type-cell="{ row }">
          <div class="flex flex-wrap items-center gap-2">
            <SharedStatusBadge
              :tone="row.original.type === 'material' ? 'info' : 'neutral'"
              :label="t(`appointments.resources.kinds.${row.original.type}`)"
            />
            <span v-if="row.original.type === 'user'" class="text-xs text-muted">{{ t('appointments.resources.hrManaged') }}</span>
          </div>
        </template>
        <template #active-cell="{ row }">
          <SharedStatusBadge
            :tone="row.original.active ? 'success' : 'neutral'"
            :label="t(row.original.active ? 'appointments.resources.statusActive' : 'appointments.resources.statusArchived')"
          />
        </template>
        <template #actions-cell="{ row }">
          <SharedRowActions v-if="row.original.type === 'material'" :actions="rowActions(row.original)" :label="row.original.name" :disabled="!hydrated" />
          <span v-else class="text-xs text-muted">—</span>
        </template>
        <template #mobile-row="{ row }">
          <div class="flex min-w-0 items-start justify-between gap-2">
            <div class="grid min-w-0 gap-1">
              <span class="break-words font-semibold text-highlighted">{{ row.name }}</span>
              <div class="flex flex-wrap items-center gap-2 text-xs text-muted">
                <SharedRecordNumber :value="row.id" />
                <SharedStatusBadge :tone="row.type === 'material' ? 'info' : 'neutral'" :label="t(`appointments.resources.kinds.${row.type}`)" />
                <span v-if="row.type === 'user'">{{ t('appointments.resources.hrManaged') }}</span>
              </div>
            </div>
            <div class="flex shrink-0 items-center gap-2">
              <SharedStatusBadge :tone="row.active ? 'success' : 'neutral'" :label="t(row.active ? 'appointments.resources.statusActive' : 'appointments.resources.statusArchived')" />
              <SharedRowActions v-if="canManage && row.type === 'material'" :actions="rowActions(row)" :label="row.name" :disabled="!hydrated" />
            </div>
          </div>
        </template>
        <template #emptyAction>
          <UButton
            v-if="createTo && scope === 'active'"
            :to="createTo"
            icon="i-lucide-plus"
            :label="t('appointments.resources.new')"
            :disabled="!hydrated"
            data-testid="appointment-resources-empty-new"
          />
        </template>
      </SharedDataTable>

      <template v-if="!resources.error.value && items.length" #footer>
        <SharedListFooter
          :count-label="t('appointments.resources.footer', { shown: items.length, total }, total)"
          count-test-id="appointment-resources-count"
          :page="page"
          :pages="pages"
          :disabled="resources.isFetching.value || !hydrated"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </div>
</template>
