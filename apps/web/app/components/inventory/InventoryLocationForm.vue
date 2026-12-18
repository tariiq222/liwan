<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { INVENTORY_LIMITS, type InventoryLocation, type InventoryLocationPatch } from '@liwan/contracts'
import { nullableModel } from '@/composables/inventory/inventoryTable'
import { useCreateInventoryLocation, useInventoryLocationChoices, useUpdateInventoryLocation } from '@/composables/inventory/useInventory'

// The create and edit form of an internal location: its name and the place it sits under. Only internal, live locations
// are offered as the parent (never the location itself).
const props = defineProps<{ location?: InventoryLocation | null; backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [location: InventoryLocation] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const locations = useInventoryLocationChoices()
const parents = computed(() => (locations.data.value?.items ?? []).filter(item => item.id !== props.location?.id).map(item => ({ value: item.id, label: item.complete_name })))
const name = ref(props.location?.name ?? '')
const parentId = ref<number | null>(props.location?.parent?.id ?? null)
const parentModel = nullableModel(parentId)
const attempted = ref(false)
const error = ref<unknown>(null)
// A saved form leaves its page, so the unsaved-changes guard must not hold it back.
const saved = ref(false)
const { mutateAsync: create, isPending: creating } = useCreateInventoryLocation()
const { mutateAsync: update, isPending: updating } = useUpdateInventoryLocation()
const pending = computed(() => creating.value || updating.value)
const locked = computed(() => !hydrated.value || pending.value)
const dirty = computed(() => name.value.trim() !== (props.location?.name ?? '') || parentId.value !== (props.location?.parent?.id ?? null))
const nameInvalid = computed(() => !name.value.trim())

async function submit() {
  attempted.value = true
  if (nameInvalid.value || !parentId.value || locked.value) return
  error.value = null
  try {
    const result = props.location
      ? await update({ id: props.location.id, patch: patchOf(props.location) })
      : await create({ name: name.value.trim(), parent_id: parentId.value })
    saved.value = true
    // The guard reads the rendered `dirty`; let it see the saved form before the page navigates away.
    await nextTick()
    emit('saved', result)
  } catch (failure) {
    error.value = failure
  }
}
// Only what changed is sent; an edit that changes nothing leaves the form open.
function patchOf(current: InventoryLocation): InventoryLocationPatch {
  return {
    ...(name.value.trim() !== current.name ? { name: name.value.trim() } : {}),
    ...(parentId.value !== (current.parent?.id ?? null) ? { parent_id: parentId.value as number } : {}),
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty && !pending && !saved" />
  <UForm :state="{ name, parentId }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <InventoryRefusal :error="error" :title="t('inventory.locationForm.saveError')" />
    <SharedFormSection panel :title="t('inventory.locationForm.title')" :description="t('inventory.locationForm.hint')">
      <div class="liwan-auto-grid [--liwan-auto-grid-min:16rem]">
        <UFormField :label="t('inventory.locationForm.name')" name="location-name" required :error="attempted && nameInvalid ? t('inventory.locationForm.nameRequired') : undefined">
          <UInput id="location-name" v-model="name" class="w-full" :maxlength="INVENTORY_LIMITS.name" :disabled="locked" required data-testid="location-name" />
        </UFormField>
        <UFormField :label="t('inventory.locationForm.parent')" name="location-parent" required :error="attempted && !parentId ? t('inventory.locationForm.parentRequired') : undefined">
          <USelect v-model="parentModel" :items="parents" class="w-full" :placeholder="t('inventory.transfer.choosePlace')" :loading="locations.isPending.value" :disabled="locked" data-testid="location-parent" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :icon="location ? undefined : 'i-lucide-plus'" :disabled="locked || (!!location && !dirty)" :loading="pending" :label="t(location ? 'app.saveChanges' : 'app.create')" data-testid="location-submit" />
    </SharedFormActions>
  </UForm>
</template>
