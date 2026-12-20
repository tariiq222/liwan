<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { INVENTORY_LIMITS, type InventoryPickingDetail } from '@liwan/contracts'
import { transferBody, transferDraftValid } from '@/composables/inventory/inventoryPickingDraft'
import type { DraftLine } from '@/composables/inventory/inventoryLines'
import { nullableModel } from '@/composables/inventory/inventoryTable'
import { useCreateInventoryPicking, useInventoryLocationChoices } from '@/composables/inventory/useInventory'

// The new internal transfer: from one place to another, with its product lines, saved as a draft the record page then
// confirms, reserves and validates. A negative-stock refusal is not possible here (nothing moves until validation).
defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [picking: InventoryPickingDetail] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const locations = useInventoryLocationChoices()
const choices = computed(() => (locations.data.value?.items ?? []).map(location => ({ value: location.id, label: location.complete_name })))
const sourceId = ref<number | null>(null)
const destinationId = ref<number | null>(null)
const scheduledDate = ref<string | null>(null)
const note = ref('')
const lines = ref<DraftLine[]>([])
const sourceModel = nullableModel(sourceId)
const destinationModel = nullableModel(destinationId)
const attempted = ref(false)
const error = ref<unknown>(null)
const { mutateAsync: create, isPending } = useCreateInventoryPicking()
const draft = computed(() => ({ sourceId: sourceId.value, destinationId: destinationId.value, scheduledDate: scheduledDate.value, note: note.value, lines: lines.value }))
const dirty = computed(() => !!sourceId.value || !!destinationId.value || !!scheduledDate.value || !!note.value.trim() || lines.value.length > 0)
const sameLocation = computed(() => !!sourceId.value && sourceId.value === destinationId.value)
const locked = computed(() => !hydrated.value || isPending.value)

async function submit() {
  attempted.value = true
  if (!transferDraftValid(draft.value) || locked.value) return
  error.value = null
  try {
    const saved = await create(transferBody(draft.value))
    attempted.value = false
    sourceId.value = null; destinationId.value = null; scheduledDate.value = null; note.value = ''; lines.value = []
    emit('saved', saved)
  } catch (failure) {
    error.value = failure
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ sourceId, destinationId }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <InventoryRefusal :error="error" :title="t('inventory.transfer.saveError')" />
    <SharedFormSection panel :title="t('inventory.transfer.route')" :description="t('inventory.transfer.routeHint')">
      <div class="liwan-auto-grid [--liwan-auto-grid-min:16rem]">
        <UFormField :label="t('inventory.transfer.source')" name="transfer-source" required :error="attempted && !sourceId ? t('inventory.transfer.sourceRequired') : undefined">
          <USelect v-model="sourceModel" :items="choices" class="w-full" :placeholder="t('inventory.transfer.choosePlace')" :loading="locations.isPending.value" :disabled="locked" data-testid="transfer-source" />
        </UFormField>
        <UFormField :label="t('inventory.transfer.destination')" name="transfer-destination" required :error="attempted && (!destinationId || sameLocation) ? t(sameLocation ? 'inventory.transfer.sameLocation' : 'inventory.transfer.destinationRequired') : undefined">
          <USelect v-model="destinationModel" :items="choices" class="w-full" :placeholder="t('inventory.transfer.choosePlace')" :loading="locations.isPending.value" :disabled="locked" data-testid="transfer-destination" />
        </UFormField>
        <UFormField :label="t('inventory.transfer.scheduled')" name="transfer-scheduled">
          <SharedDateField v-model="scheduledDate" :disabled="locked" :aria-label="t('inventory.transfer.scheduled')" />
        </UFormField>
      </div>
      <UFormField :label="t('inventory.transfer.note')" name="transfer-note">
        <UTextarea v-model="note" class="w-full" :rows="2" autoresize :maxlength="INVENTORY_LIMITS.note" :disabled="locked" data-testid="transfer-note" />
      </UFormField>
    </SharedFormSection>
    <SharedFormSection panel :title="t('inventory.transfer.lines')" :description="t('inventory.transfer.linesHint')">
      <InventoryLinesEditor v-model:lines="lines" :initial="1" :allow-zero="false" :quantity-label="t('inventory.lines.quantity')" :max-lines="INVENTORY_LIMITS.pickingLines" :disabled="locked" :submitted="attempted" />
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" icon="i-lucide-plus" :disabled="locked" :loading="isPending" :label="t('inventory.transfer.create')" data-testid="transfer-submit" />
    </SharedFormActions>
  </UForm>
</template>
