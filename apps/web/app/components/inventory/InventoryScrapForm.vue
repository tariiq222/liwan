<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { INVENTORY_LIMITS, type InventoryScrap, type InventoryProductPick } from '@liwan/contracts'
import { scrapBody, scrapDraftValid } from '@/composables/inventory/inventoryAdjustmentDraft'
import { nullableModel } from '@/composables/inventory/inventoryTable'
import { useCreateInventoryScrap, useInventoryLocationChoices } from '@/composables/inventory/useInventory'

// Scrapping stock: one product, one place and a number, with an optional reason. It is done as it is saved, so a scrap
// that would leave the place below zero is refused with the products and places listed (the block setting).
defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [scrap: InventoryScrap] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const locations = useInventoryLocationChoices()
const choices = computed(() => (locations.data.value?.items ?? []).map(location => ({ value: location.id, label: location.complete_name })))
const productId = ref<number | null>(null)
const productName = ref('')
const locationId = ref<number | null>(null)
const quantity = ref<number | null>(null)
const reason = ref('')
const locationModel = nullableModel(locationId)
const attempted = ref(false)
const error = ref<unknown>(null)
const { mutateAsync: create, isPending } = useCreateInventoryScrap()
const draft = computed(() => ({ productId: productId.value, locationId: locationId.value, quantity: quantity.value, reason: reason.value }))
const dirty = computed(() => !!productId.value || !!locationId.value || quantity.value !== null || !!reason.value.trim())
const locked = computed(() => !hydrated.value || isPending.value)
const onResolve = (product: InventoryProductPick | null) => { productName.value = product?.name ?? '' }

async function submit() {
  attempted.value = true
  if (!scrapDraftValid(draft.value) || locked.value) return
  error.value = null
  try {
    const saved = await create(scrapBody(draft.value))
    attempted.value = false
    productId.value = null; locationId.value = null; quantity.value = null; reason.value = ''
    emit('saved', saved)
  } catch (failure) {
    error.value = failure
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ productId, locationId }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <InventoryRefusal :error="error" :title="t('inventory.scrapForm.saveError')" />
    <SharedFormSection panel :title="t('inventory.scrapForm.what')" :description="t('inventory.scrapForm.whatHint')">
      <UFormField :label="t('inventory.scrapForm.product')" name="scrap-product" required :help="productName || undefined" :error="attempted && !productId ? t('inventory.scrapForm.productRequired') : undefined">
        <InventoryProductPicker v-model="productId" :disabled="locked" :aria-label="t('inventory.scrapForm.product')" @resolve="onResolve" />
      </UFormField>
      <div class="liwan-auto-grid [--liwan-auto-grid-min:16rem]">
        <UFormField :label="t('inventory.scrapForm.location')" name="scrap-location" required :error="attempted && !locationId ? t('inventory.scrapForm.locationRequired') : undefined">
          <USelect v-model="locationModel" :items="choices" class="w-full" :placeholder="t('inventory.transfer.choosePlace')" :loading="locations.isPending.value" :disabled="locked" data-testid="scrap-location" />
        </UFormField>
        <UFormField :label="t('inventory.scrapForm.quantity')" name="scrap-quantity" required :error="attempted && !(quantity !== null && quantity > 0) ? t('inventory.scrapForm.quantityRequired') : undefined">
          <UInputNumber :model-value="quantity ?? undefined" class="w-full" :min="0" :max="INVENTORY_LIMITS.quantity" :step="1" :disabled="locked" data-testid="scrap-quantity" @update:model-value="value => { quantity = value ?? null }" />
        </UFormField>
      </div>
      <UFormField :label="t('inventory.scrapForm.reason')" name="scrap-reason" :help="t('inventory.scrapForm.reasonHint')">
        <UTextarea v-model="reason" class="w-full" :rows="2" autoresize :maxlength="INVENTORY_LIMITS.reason" :disabled="locked" data-testid="scrap-reason" />
      </UFormField>
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" icon="i-lucide-trash-2" :disabled="locked" :loading="isPending" :label="t('inventory.scrapForm.apply')" data-testid="scrap-submit" />
    </SharedFormActions>
  </UForm>
</template>
