<script setup lang="ts">
import type { InventoryPickingRecordState } from '@/composables/inventory/useInventoryPickingRecord'

// The header actions of a picking's record page: exactly the moves the server says are open now (`actions`).
defineProps<{ record: InventoryPickingRecordState }>()
const { t } = useI18n()
</script>

<template>
  <template v-if="record.picking && !record.confirming">
    <UButton v-if="record.picking.actions.confirm" color="primary" icon="i-lucide-check" :disabled="!record.hydrated || record.busy" :loading="record.busy" :label="t('inventory.actions.confirm')" data-testid="inventory-picking-confirm" @click="record.confirmPicking()" />
    <UButton v-if="record.picking.actions.reserve" color="neutral" variant="outline" icon="i-lucide-lock" :disabled="!record.hydrated || record.busy" :label="t('inventory.actions.reserve')" data-testid="inventory-picking-reserve" @click="record.reserve()" />
    <UButton v-if="record.picking.actions.validate" color="primary" icon="i-lucide-package-check" :disabled="!record.hydrated || record.busy" :label="t('inventory.actions.validate')" data-testid="inventory-picking-validate" @click="record.ask('validate')" />
    <UButton v-if="record.picking.actions.cancel" color="neutral" variant="outline" icon="i-lucide-ban" :disabled="!record.hydrated || record.busy" :label="t('inventory.actions.cancel')" data-testid="inventory-picking-cancel" @click="record.ask('cancel')" />
  </template>
</template>
