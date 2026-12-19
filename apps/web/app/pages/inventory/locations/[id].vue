<script setup lang="ts">
import { useInventoryLocationRecord } from '@/composables/inventory/useInventoryLocationRecord'

// A location's record page: the edit form of an internal location (for a holder of `inventory.stock.manage`), or its
// details read only, with archive and restore. The server refuses an archive while the place holds stock or open moves.
const { t } = useI18n()
const record = useInventoryLocationRecord()
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.location && record.editable && !record.confirming" #actions>
      <UButton color="neutral" variant="outline" :icon="record.location.active ? 'i-lucide-archive' : 'i-lucide-archive-restore'" :disabled="!record.hydrated || record.busy" :label="t(record.location.active ? 'inventory.locations.archive' : 'inventory.locations.restore')" data-testid="inventory-location-archive" @click="record.confirming = true" />
    </template>
    <div v-if="record.location" class="liwan-page-stack">
      <InventoryRefusal :error="record.error" :title="t('inventory.locations.archiveError')" />
      <SharedInlineConfirm
        v-if="record.confirming"
        color="warning"
        :title="t(record.location.active ? 'inventory.locations.archiveTitle' : 'inventory.locations.restoreTitle', { name: record.location.name })"
        :description="t(record.location.active ? 'inventory.locations.archiveBody' : 'inventory.locations.restoreBody')"
        :confirm-label="t(record.location.active ? 'inventory.locations.archive' : 'inventory.locations.restore')"
        :pending="record.busy"
        @cancel="record.confirming = false"
        @confirm="record.toggleArchive()"
      />
      <InventoryLocationForm v-if="record.editable" :key="record.location.id" :location="record.location" :back-to="record.backTo" @saved="record.saved" />
      <SharedRecordSection v-else :title="t('inventory.locations.details')">
        <dl class="grid gap-3 sm:grid-cols-2">
          <SharedPropertyRow :label="t('inventory.locations.columns.name')" :value="record.location.complete_name" />
          <SharedPropertyRow :label="t('inventory.locations.columns.usage')" :value="t(`inventory.usages.${record.location.usage}`)" />
          <SharedPropertyRow :label="t('inventory.locations.columns.warehouse')" :value="record.location.warehouse?.name ?? dash" />
          <SharedPropertyRow :label="t('inventory.locations.columns.company')" :value="record.location.company?.name ?? dash" />
        </dl>
        <p class="mt-3 text-sm text-muted">{{ t('inventory.locations.readOnlyHint') }}</p>
      </SharedRecordSection>
    </div>
  </SharedRecordPage>
</template>
