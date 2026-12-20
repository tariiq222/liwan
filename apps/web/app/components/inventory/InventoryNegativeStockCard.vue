<script setup lang="ts">
import type { InventoryNegativeStock, InventorySettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { negativeStockHidden, negativeStockItems } from '@/composables/inventory/inventoryErrors'
import { useSaveInventorySettings } from '@/composables/inventory/useInventorySettings'

// Whether a move may take a tracked product below zero in an internal place: `allow` lets it, `block` refuses the move
// with a 422 that lists the products. Turning `block` on is refused while a place already holds negative stock (422
// `negative_stock_exists`): the card lists those products so they can be corrected first. The card saves with the revision
// it was made from; a stale one (409) locks it until the manager reloads.
const props = defineProps<{ settings: InventorySettings; canEdit: boolean; reloadSettings: () => Promise<InventorySettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: saveSettings } = useSaveInventorySettings()
const refusal = ref<unknown>(null)
const { draft, state, save, revert, reload } = useSettingsForm({
  source: () => props.settings,
  read: (settings: InventorySettings) => ({ negative_stock: settings.negative_stock }),
  save: async (value, latest) => {
    refusal.value = null
    try {
      return await saveSettings({ ...value, revision: latest.revision })
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) refusal.value = error
      throw error
    }
  },
  reload: () => props.reloadSettings(),
})
const modes: InventoryNegativeStock[] = ['block', 'allow']
const items = computed(() => modes.map(value => ({ value, label: t(`inventory.settings.negativeStock.${value}`), description: t(`inventory.settings.negativeStock.${value}Hint`) })))
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
const existing = computed(() => negativeStockItems(refusal.value))
const hidden = computed(() => negativeStockHidden(refusal.value))
const message = computed(() => existing.value.length || hidden.value ? t('inventory.errors.negativeStockExists') : state.value.message)
watch(() => draft.value.negative_stock, () => { refusal.value = null })
</script>

<template>
  <SharedSettingsCard id="negative-stock" v-bind="state" :message="message" :title="t('inventory.settings.negativeStock.title')" :description="t('inventory.settings.negativeStock.hint')" :can-edit="canEdit" @save="save" @revert="revert" @reload="reload">
    <SharedOptionCards v-model="draft.negative_stock" :options="items" :disabled="locked" :label="t('inventory.settings.negativeStock.title')" data-testid="inventory-negative-stock" />
    <section v-if="existing.length" class="grid gap-2" :aria-label="t('inventory.settings.negativeStock.existsTitle')">
      <h3 class="text-sm font-medium text-highlighted">{{ t('inventory.settings.negativeStock.existsTitle') }}</h3>
      <InventoryNegativeItems :items="existing" />
    </section>
    <p v-if="hidden" class="text-sm text-muted" data-testid="inventory-negative-hidden">{{ t('inventory.settings.negativeStock.hiddenCount', { count: hidden }) }}</p>
  </SharedSettingsCard>
</template>
