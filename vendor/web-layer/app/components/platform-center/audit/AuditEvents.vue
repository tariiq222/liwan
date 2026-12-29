<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { PLATFORM_READ_PAGE_SIZE, platformAuditListSchema, type PlatformAuditItem } from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import AuditSubject from './AuditSubject.vue'
import { AUDIT_CATEGORIES, AUDIT_PATH, auditActionLabel, auditActorLabel, auditFilterCount, auditFilters } from './auditView'

const route = useRoute()
const router = useRouter()
const { t, te } = useI18n()
const hydrated = useHydrated()
const filters = computed(() => auditFilters(route.query))
const page = computed(() => listPageNumber(singleQueryValue(route.query.page)))
const { data, error, status, refresh } = usePlatformCenterApi('/audit', platformAuditListSchema, {
  query: () => ({ ...filters.value, page: page.value > 1 ? page.value : undefined }),
  lazy: true,
})
useLastPageClamp({ page: () => page.value, total: () => data.value?.total, pageSize: PLATFORM_READ_PAGE_SIZE })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE)))
const filtered = computed(() => auditFilterCount(filters.value) > 0)
function patch(change: Record<string, string | undefined>) {
  void router.replace({ path: AUDIT_PATH, query: { ...route.query, page: undefined, ...change } })
}
// The input keeps what is typed; the URL (the source of truth) follows after a pause so each keystroke does not refetch.
const actor = ref(filters.value.actor ?? '')
watch(() => filters.value.actor, value => { actor.value = value ?? '' })
const patchActor = useDebounceFn(() => patch({ actor: actor.value.trim() || undefined }), 300)

const ALL = 'all'
const actionLabel = (action: string) => auditActionLabel(action, t, te)
const actorLabel = (item: PlatformAuditItem) => auditActorLabel(item, t) ?? '—'
const at = (value: string) => formatDateTime(value, BUSINESS_TIME_ZONE)
const categoryItems = computed(() => {
  const current = filters.value.action
  const exact = !current || (AUDIT_CATEGORIES as readonly string[]).includes(current) ? [] : [{ value: current, label: actionLabel(current) }]
  return [{ value: ALL, label: t('platformCenterAudit.events.allCategories') }, ...exact, ...AUDIT_CATEGORIES.map(value => ({ value, label: actionLabel(value) }))]
})
const columns = computed<TableColumn<PlatformAuditItem>[]>(() => [
  { id: 'when', header: t('platformCenterAudit.when'), meta: { class: { th: 'w-44', td: 'w-44 whitespace-nowrap' } } },
  { id: 'action', header: t('platformCenterAudit.events.action'), meta: { class: { th: 'w-48', td: 'w-48 whitespace-normal' } } },
  { id: 'actor', header: t('platformCenterAudit.events.actor'), meta: { class: { th: 'w-40', td: 'w-40' } } },
  { id: 'subject', header: t('platformCenterAudit.events.subject'), meta: { class: { th: 'w-52', td: 'w-52 whitespace-normal' } } },
  { id: 'reason', header: t('platformCenterAudit.events.reason'), meta: { class: { th: 'min-w-52', td: 'min-w-52 whitespace-normal' } } },
])
</script>

<template>
  <SharedListCard>
    <template #filters>
      <SharedFilterBar embedded :active-count="auditFilterCount(filters)" :disabled="!hydrated" @clear="router.replace({ path: AUDIT_PATH })">
        <SharedFilterField :label="t('platformCenterAudit.events.category')" for="platform-audit-action">
          <USelect id="platform-audit-action" class="w-full md:w-48" :model-value="filters.action ?? ALL" :items="categoryItems" :disabled="!hydrated" @update:model-value="value => patch({ action: value && value !== ALL ? String(value) : undefined })" />
        </SharedFilterField>
        <SharedFilterField :label="t('platformCenterAudit.events.actor')" for="platform-audit-actor">
          <UInput id="platform-audit-actor" v-model="actor" class="w-full" :placeholder="t('platformCenterAudit.events.actorPlaceholder')" :disabled="!hydrated" @update:model-value="patchActor()" />
        </SharedFilterField>
        <SharedFilterField :label="t('platformCenterAudit.events.from')" for="platform-audit-from">
          <SharedDateField id="platform-audit-from" :model-value="filters.from ?? null" :max-value="filters.to ?? null" :disabled="!hydrated" @update:model-value="value => patch({ from: value || undefined })" />
        </SharedFilterField>
        <SharedFilterField :label="t('platformCenterAudit.events.to')" for="platform-audit-to">
          <SharedDateField id="platform-audit-to" :model-value="filters.to ?? null" :min-value="filters.from ?? null" :disabled="!hydrated" @update:model-value="value => patch({ to: value || undefined })" />
        </SharedFilterField>
        <template #active>
          <SharedFilterChip v-if="filters.action" :label="actionLabel(filters.action)" @remove="patch({ action: undefined })" />
          <SharedFilterChip v-if="filters.actor" :label="`${t('platformCenterAudit.events.actor')}: ${filters.actor}`" @remove="patch({ actor: undefined })" />
          <SharedFilterChip v-if="filters.customer_id" :label="t('platformCenterAudit.events.customerChip', { id: filters.customer_id })" @remove="patch({ customer_id: undefined })" />
          <SharedFilterChip v-if="filters.from" :label="`${t('platformCenterAudit.events.from')}: ${filters.from}`" @remove="patch({ from: undefined })" />
          <SharedFilterChip v-if="filters.to" :label="`${t('platformCenterAudit.events.to')}: ${filters.to}`" @remove="patch({ to: undefined })" />
        </template>
      </SharedFilterBar>
    </template>
    <SharedDataTable
      bare
      :rows="items"
      :columns="columns"
      row-key="id"
      :loading="status === 'pending'"
      :error="error"
      :empty-text="t(filtered ? 'platformCenterAudit.events.noResults' : 'platformCenterAudit.events.empty')"
      :caption="t('platformCenterAudit.tabs.events')"
      @retry="refresh"
    >
      <template #when-cell="{ row: { original: item } }"><time :datetime="item.created_at">{{ at(item.created_at) }}</time></template>
      <template #action-cell="{ row: { original: item } }">{{ actionLabel(item.action) }}</template>
      <template #actor-cell="{ row: { original: item } }"><bdi>{{ actorLabel(item) }}</bdi></template>
      <template #subject-cell="{ row: { original: item } }"><AuditSubject :item="item" /></template>
      <template #reason-cell="{ row: { original: item } }">{{ item.reason || '—' }}</template>
      <template #mobile-row="{ row: item }">
        <div class="flex flex-wrap justify-between gap-2">
          <h2 class="font-medium">{{ actionLabel(item.action) }}</h2>
          <time class="text-sm text-muted" :datetime="item.created_at">{{ at(item.created_at) }}</time>
        </div>
        <p v-if="item.reason" class="mt-2 text-sm">{{ item.reason }}</p>
        <p class="mt-1 text-xs text-muted">{{ t('platformCenterAudit.events.actor') }}: <bdi>{{ actorLabel(item) }}</bdi></p>
        <p class="mt-1 text-xs">{{ t('platformCenterAudit.events.subject') }}: <AuditSubject :item="item" /></p>
      </template>
    </SharedDataTable>
    <template v-if="data && data.total" #footer>
      <SharedListFooter :count-label="t('platformCenter.common.total', { total: data.total })" :page="page" :pages="pages" :disabled="status === 'pending'" @update:page="value => patch({ page: value > 1 ? String(value) : undefined })" />
    </template>
  </SharedListCard>
</template>
