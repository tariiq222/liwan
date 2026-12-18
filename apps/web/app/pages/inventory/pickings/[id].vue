<script setup lang="ts">
import { useInventoryPickingRecord } from '@/composables/inventory/useInventoryPickingRecord'

const record = useInventoryPickingRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.picking" #actions><InventoryPickingActions :record="record" /></template>
    <InventoryPickingBody :record="record" />
  </SharedRecordPage>
</template>
