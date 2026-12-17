<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceFiscalPositionMapping } from '@liwan/contracts'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { returnToQuery, safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import RecordArchiveConfirm from '@/components/finance/records/RecordArchiveConfirm.vue'
import { canArchiveFiscalPosition, canEditFiscalPosition } from '@/components/finance/records/fiscalPositionForms'
import { useArchiveFiscalPosition, useFiscalPosition } from '@/composables/finance/useFiscalPositions'
import { queryPositiveInt } from '@/utils/routeQuery'

const LIST_PATH = '/settings/apps/finance/fiscal-positions'
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const hydrated = useHydrated()
const route = useRoute()
const canRead = computed(() => can('finance.taxes.read'))
const canManage = computed(() => can('finance.taxes.manage'))
const currentCompanyId = computed(() => me.value?.company.id ?? null)
const id = computed(() => queryPositiveInt(route.params.id))
const query = useFiscalPosition(id, canRead)
const position = computed(() => query.data.value)
const backTo = computed(() => safeReturnTo(route.query.returnTo, LIST_PATH, [LIST_PATH]))

const pageError = computed(() => {
  if (!canRead.value) return { status: 403 }
  if (id.value === null) return { status: 404 }
  return query.error.value
})

const canEdit = computed(() => !!position.value && canEditFiscalPosition(position.value, currentCompanyId.value, canManage.value))
const canArchive = computed(() => !!position.value && canArchiveFiscalPosition(position.value, currentCompanyId.value, canManage.value))
const isAncestorOwned = computed(() => !!position.value && currentCompanyId.value !== null && position.value.company.id !== currentCompanyId.value)

const tags = computed<PageHeaderTag[]>(() => {
  if (!position.value) return []
  return [
    {
      label: t(`financeRecords.fiscalPositions.modes.${position.value.auto_apply ? 'automatic' : 'manual'}`),
      tone: position.value.auto_apply ? 'primary' : 'neutral',
      testId: 'finance-fiscal-position-mode',
    },
    ...(position.value.protected
      ? [{ label: t('financeRecords.fiscalPositions.protectedBadge'), tone: 'primary' as const, icon: 'i-lucide-lock' as const, testId: 'finance-fiscal-position-protected' }]
      : []),
    {
      label: t(`financeRecords.states.${position.value.active ? 'active' : 'archived'}`),
      tone: position.value.active ? 'success' : 'neutral',
      testId: 'finance-fiscal-position-state',
    },
  ]
})

const mappingColumns = computed<TableColumn<FinanceFiscalPositionMapping>[]>(() => [
  { id: 'source', header: t('financeRecords.fiscalPositions.form.sourceTax') },
  { id: 'destination', header: t('financeRecords.fiscalPositions.form.destinationTax') },
  { id: 'protection', header: t('financeRecords.fiscalPositions.detail.protection') },
])

const confirmingArchive = ref(false)
const { mutateAsync: archivePosition, isPending: archiving } = useArchiveFiscalPosition()
</script>

<template>
  <SharedRecordPage
    :title="position?.name || t('financeRecords.fiscalPositions.recordTitle')"
    :tags="tags"
    :back-to="backTo"
    :back-label="t('financeRecords.fiscalPositions.title')"
    :keep-content="!!position"
    :loading="canRead && id !== null && query.isPending.value"
    :error="pageError"
    @retry="query.refetch()"
  >
    <template v-if="position && (canEdit || canArchive)" #actions>
      <UButton
        v-if="canEdit"
        color="primary"
        icon="i-lucide-pencil"
        :disabled="!hydrated"
        :to="{ path: `/settings/apps/finance/fiscal-positions/${position.id}/edit`, query: returnToQuery(route.fullPath) }"
        :label="t('app.edit')"
        data-testid="finance-fiscal-position-edit"
      />
      <UButton
        v-if="canArchive"
        color="neutral"
        variant="outline"
        :icon="position.active ? 'i-lucide-archive' : 'i-lucide-archive-restore'"
        :disabled="!hydrated || archiving"
        :label="t(`financeRecords.actions.${position.active ? 'archive' : 'unarchive'}`)"
        data-testid="finance-fiscal-position-archive-toggle"
        @click="confirmingArchive = !confirmingArchive"
      />
    </template>

    <template v-if="position">
      <RecordArchiveConfirm
        v-if="confirmingArchive"
        :key="position.id"
        scope="fiscalPositions"
        :name="position.name"
        :active="position.active"
        :pending="archiving"
        :send="archive => archivePosition({ id: position!.id, revision: position!.revision, archive })"
        @done="confirmingArchive = false"
        @cancel="confirmingArchive = false"
      />

      <UAlert
        v-if="position.protected"
        color="info"
        variant="subtle"
        icon="i-lucide-lock"
        :description="t('financeRecords.fiscalPositions.protectedEditNote')"
        data-testid="finance-fiscal-position-protected-banner"
      />

      <UAlert
        v-if="isAncestorOwned"
        color="info"
        variant="subtle"
        icon="i-lucide-building-2"
        :description="t('financeRecords.fiscalPositions.ancestorReadOnly')"
        data-testid="finance-fiscal-position-ancestor-banner"
      />

      <SharedRecordSection
        variant="list"
        :title="t('financeRecords.fiscalPositions.detail.mappingsTitle')"
        data-testid="finance-fiscal-position-mappings"
      >
        <SharedEmptyState
          v-if="!position.mappings.length"
          icon="i-lucide-arrow-left-right"
          class="m-(--liwan-card-pad-dense)"
          :title="t('financeRecords.fiscalPositions.detail.noMappings')"
        />
        <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,520px)]">
          <SharedDataTable
            bare
            :rows="position.mappings"
            :columns="mappingColumns"
            :row-key="row => `${row.source.id}-${row.destination.id}`"
            :caption="t('financeRecords.fiscalPositions.detail.mappingsTitle')"
          >
            <template #source-cell="{ row }">
              <span class="font-medium text-highlighted">{{ row.original.source.name }}</span>
            </template>
            <template #destination-cell="{ row }">
              <span class="font-medium text-highlighted">{{ row.original.destination.name }}</span>
            </template>
            <template #protection-cell="{ row }">
              <SharedStatusBadge
                size="sm"
                :tone="row.original.protected ? 'primary' : 'neutral'"
                :label="t(row.original.protected ? 'financeRecords.fiscalPositions.protectedEdge' : 'financeRecords.fiscalPositions.editableEdge')"
              />
            </template>
            <template #mobile-row="{ row }">
              <div class="flex flex-col gap-1">
                <span class="font-semibold text-highlighted">{{ row.source.name }}</span>
                <span class="flex items-center gap-1.5 text-sm text-muted">
                  <UIcon name="i-lucide-arrow-right" class="size-3.5 shrink-0 rtl:rotate-180" aria-hidden="true" />
                  <span>{{ row.destination.name }}</span>
                </span>
                <SharedStatusBadge
                  size="sm"
                  class="w-fit"
                  :tone="row.protected ? 'primary' : 'neutral'"
                  :label="t(row.protected ? 'financeRecords.fiscalPositions.protectedEdge' : 'financeRecords.fiscalPositions.editableEdge')"
                />
              </div>
            </template>
          </SharedDataTable>
        </div>
      </SharedRecordSection>

      <SharedRecordSection
        v-if="position.member_taxes.length"
        variant="panel"
        :title="t('financeRecords.fiscalPositions.detail.memberTaxesTitle')"
        :description="t('financeRecords.fiscalPositions.detail.memberTaxesHint')"
        data-testid="finance-fiscal-position-member-taxes"
      >
        <div class="flex flex-wrap gap-2">
          <SharedStatusBadge
            v-for="tax in position.member_taxes"
            :key="tax.id"
            size="sm"
            tone="neutral"
            :label="tax.name"
          />
        </div>
      </SharedRecordSection>
    </template>

    <template v-if="position" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t('financeRecords.fiscalPositions.columns.mode')" :value="t(`financeRecords.fiscalPositions.modes.${position.auto_apply ? 'automatic' : 'manual'}`)" />
        <SharedPropertyRow :label="t('financeRecords.fiscalPositions.columns.company')" :value="position.company.name || null" />
        <SharedPropertyRow :label="t('financeRecords.columns.state')" :value="t(`financeRecords.states.${position.active ? 'active' : 'archived'}`)" />
        <SharedPropertyRow :label="t('financeRecords.fiscalPositions.detail.mappingCount')">
          <bdi class="tabular-nums">{{ position.mappings.length }}</bdi>
        </SharedPropertyRow>
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
