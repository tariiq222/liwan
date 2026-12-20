<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { BACKUP_STATUS_PAGE_SIZE, backupStatusSchema, type BackupStatus } from '@liwan/commercial-contracts'
import { formatBusinessDateTime } from '@/utils/vendorTime'

definePageMeta({ capability: 'vendor.read' })
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const { request } = useVendorApi()
const page = computed(() => {
  const number = Number(route.query.page ?? 1)
  return Number.isInteger(number) && number >= 1 && number <= 10000 ? number : 1
})
const { data, pending, error, refresh } = await useAsyncData(
  () => `vendor:backup-status:${page.value}`,
  async () => backupStatusSchema.parse(await request('backup-status', { query: { page: page.value > 1 ? page.value : undefined } })),
)
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / BACKUP_STATUS_PAGE_SIZE)))
const checkedAt = computed(() => data.value?.checked_at ?? '')
type TenantRow = BackupStatus['items'][number]
type Row = Pick<TenantRow, 'scheduled' | 'drill' | 'watch'> & {
  id: string; label: string; to?: { path: string; query: { tab: string } }; manual?: TenantRow['manual']
}
const rows = computed<Row[]>(() => {
  if (!data.value || error.value) return []
  const workspaces = data.value.items.map((item) => ({
    id: item.tenant_id,
    label: item.tenant_name,
    to: { path: item.customer_id ? `/customers/${item.customer_id}` : `/tenants/${item.tenant_id}`, query: { tab: 'operations' } },
    scheduled: item.scheduled, drill: item.drill, watch: item.watch, manual: item.manual,
  }))
  return data.value.control ? [{ id: 'control-plane', label: t('vendor.backupStatus.control'), ...data.value.control }, ...workspaces] : workspaces
})
const sections = ['scheduled', 'watch', 'manual', 'drill'] as const
const columns = computed<TableColumn<Row>[]>(() => [
  { id: 'source', header: t('vendor.backupStatus.source') },
  ...sections.map(id => ({ id, header: t(`vendor.backupStatus.${id}`), meta: { class: { td: 'align-top whitespace-normal min-w-36' } } })),
])
function goToPage(next: number) {
  return router.replace({ path: '/backup-status', query: next > 1 ? { page: next } : {} })
}
</script>

<template>
  <SharedListPage :title="t('vendor.backupStatus.title')">
    <template #actions>
      <UButton variant="outline" color="neutral" icon="i-lucide-refresh-cw" :loading="pending" :label="t('vendor.backupStatus.refresh')" @click="refresh()" />
    </template>
    <p v-if="checkedAt && !error && !pending" class="text-sm text-muted">
      {{ t('vendor.backupStatus.checkedAt') }} <bdi>{{ formatBusinessDateTime(checkedAt) }}</bdi>
    </p>
    <SharedDataTable
      :rows="rows" :columns="columns" row-key="id" :loading="pending" :error="error"
      :empty-text="t('vendor.backupStatus.empty')" :caption="t('vendor.backupStatus.title')"
      :page="page" :pages="pages" @retry="refresh" @update:page="goToPage"
    >
      <template #source-cell="{ row: { original } }">
        <NuxtLink v-if="original.to" :to="original.to" class="font-medium text-primary hover:underline"><bdi>{{ original.label }}</bdi></NuxtLink>
        <span v-else class="font-medium">{{ original.label }}</span>
      </template>
      <template v-for="section in sections" :key="section" #[`${section}-cell`]="{ row: { original } }">
        <VendorBackupEvidence :section="section" :checked-at="checkedAt" :scheduled="original.scheduled" :manual="original.manual" :drill="original.drill" :watch="original.watch" />
      </template>
      <template #mobile-row="{ row }">
        <NuxtLink v-if="row.to" :to="row.to" class="font-medium text-primary hover:underline"><bdi>{{ row.label }}</bdi></NuxtLink>
        <span v-else class="font-medium">{{ row.label }}</span>
        <dl class="mt-2 space-y-2">
          <div v-for="section in sections" :key="section" class="space-y-1">
            <dt class="text-sm font-medium text-muted">{{ t(`vendor.backupStatus.${section}`) }}</dt>
            <dd><VendorBackupEvidence :section="section" :checked-at="checkedAt" :scheduled="row.scheduled" :manual="row.manual" :drill="row.drill" :watch="row.watch" /></dd>
          </div>
        </dl>
      </template>
    </SharedDataTable>
  </SharedListPage>
</template>
