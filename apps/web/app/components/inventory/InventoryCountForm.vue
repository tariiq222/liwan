<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { INVENTORY_LIMITS, type InventoryAdjustment } from '@liwan/contracts'
import { countBody, countDraftValid } from '@/composables/inventory/inventoryAdjustmentDraft'
import type { DraftLine } from '@/composables/inventory/inventoryLines'
import { nullableModel } from '@/composables/inventory/inventoryTable'
import { useCreateInventoryAdjustment, useInventoryLocationChoices } from '@/composables/inventory/useInventory'

// A stock count: the counted number of each product in one place replaces what the system held, and the difference is
// written as a ledger move. It is applied as it is saved. When stock moved while it was being counted the server refuses
// with a conflict and writes nothing; the count is typed again from the current stock.
defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [lines: InventoryAdjustment[]] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const locations = useInventoryLocationChoices()
const choices = computed(() => (locations.data.value?.items ?? []).map(location => ({ value: location.id, label: location.complete_name })))
const locationId = ref<number | null>(null)
const note = ref('')
const lines = ref<DraftLine[]>([])
const locationModel = nullableModel(locationId)
const attempted = ref(false)
const error = ref<unknown>(null)
const { mutateAsync: create, isPending } = useCreateInventoryAdjustment()
const draft = computed(() => ({ locationId: locationId.value, note: note.value, lines: lines.value }))
const dirty = computed(() => !!locationId.value || !!note.value.trim() || lines.value.length > 0)
const locked = computed(() => !hydrated.value || isPending.value)

async function submit() {
  attempted.value = true
  if (!countDraftValid(draft.value) || locked.value) return
  error.value = null
  try {
    const saved = await create(countBody(draft.value))
    attempted.value = false
    locationId.value = null; note.value = ''; lines.value = []
    emit('saved', saved.items)
  } catch (failure) {
    error.value = failure
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ locationId }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <InventoryRefusal :error="error" :title="t('inventory.count.saveError')" />
    <SharedFormSection panel :title="t('inventory.count.place')" :description="t('inventory.count.placeHint')">
      <UFormField :label="t('inventory.count.location')" name="count-location" required :error="attempted && !locationId ? t('inventory.count.locationRequired') : undefined">
        <USelect v-model="locationModel" :items="choices" class="w-full" :placeholder="t('inventory.transfer.choosePlace')" :loading="locations.isPending.value" :disabled="locked" data-testid="count-location" />
      </UFormField>
      <UFormField :label="t('inventory.count.note')" name="count-note">
        <UTextarea v-model="note" class="w-full" :rows="2" autoresize :maxlength="INVENTORY_LIMITS.note" :disabled="locked" data-testid="count-note" />
      </UFormField>
    </SharedFormSection>
    <SharedFormSection panel :title="t('inventory.count.lines')" :description="t('inventory.count.linesHint')">
      <InventoryLinesEditor v-model:lines="lines" :initial="null" allow-zero :quantity-label="t('inventory.lines.counted')" :max-lines="INVENTORY_LIMITS.adjustmentLines" :disabled="locked" :submitted="attempted" />
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" icon="i-lucide-check" :disabled="locked" :loading="isPending" :label="t('inventory.count.apply')" data-testid="count-submit" />
    </SharedFormActions>
  </UForm>
</template>
