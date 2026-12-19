<script setup lang="ts">
import type { InventoryCostMethod, InventorySettings, InventorySettingsPatch, InventoryValuation, InventoryValuationState } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { stockAccountsMissing, valuationInUse } from '@/composables/inventory/inventoryErrors'
import { VALUATION_PATH } from '@/composables/inventory/inventoryPaths'
import { useSaveInventorySettings } from '@/composables/inventory/useInventorySettings'

// How stock is valued, for the whole tenant: `valuation` (periodic posts nothing until a closing, real-time posts with each
// valued move) and `cost_method` (standard, average or FIFO). Switching either is refused (422 `valuation_in_use`) while stock
// is held or valued moves sit in an open period and the books are not closed: the card shows the counts and links to the
// closing page. Real-time needs the stock journal and accounts (422 `stock_accounts_missing`), which the card lists. The state
// is optional: without it the card still edits, it only leaves out the delivery warning. Saves with the revision it was made from.
const props = defineProps<{ settings: InventorySettings; state?: InventoryValuationState | null; canEdit: boolean; reloadSettings: () => Promise<InventorySettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: saveSettings } = useSaveInventorySettings()
const refusal = ref<unknown>(null)
const { draft, state: form, save, revert, reload } = useSettingsForm({
  source: () => props.settings,
  read: (settings: InventorySettings): { valuation: InventoryValuation; cost_method: InventoryCostMethod } => ({ valuation: settings.valuation ?? 'periodic', cost_method: settings.cost_method ?? 'standard' }),
  save: async (value, latest) => {
    refusal.value = null
    // Only what changed is sent: the other value is not a change the manager asked for.
    const patch: InventorySettingsPatch = { revision: latest.revision }
    if (value.valuation !== latest.valuation) patch.valuation = value.valuation
    if (value.cost_method !== latest.cost_method) patch.cost_method = value.cost_method
    try {
      return await saveSettings(patch)
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) refusal.value = error
      throw error
    }
  },
  reload: () => props.reloadSettings(),
})
const valuations: InventoryValuation[] = ['periodic', 'real_time']
const methods: InventoryCostMethod[] = ['standard', 'average', 'fifo']
const choices = <Value extends string>(namespace: string, values: Value[]) => values.map(value => ({ value, label: t(`inventory.settings.${namespace}.${value}`), description: t(`inventory.settings.${namespace}.${value}Hint`) }))
const valuationItems = computed(() => choices('valuation', valuations))
const methodItems = computed(() => choices('costMethod', methods))
const locked = computed(() => !hydrated.value || !props.canEdit || form.value.saving || form.value.reloading)
const inUse = computed(() => valuationInUse(refusal.value))
const missing = computed(() => stockAccountsMissing(refusal.value))
const message = computed(() => {
  if (inUse.value) return t('inventory.errors.valuationInUse')
  if (missing.value.length) return t('inventory.errors.stockAccountsMissing')
  return form.value.message
})
// Sales only reduce stock once deliveries are on, so any valuation overstates stock until then.
const noDeliveries = computed(() => props.state?.deliveries_enabled === false)
watch(draft, () => { refusal.value = null }, { deep: true })
</script>

<template>
  <SharedSettingsCard id="valuation" v-bind="form" :message="message" :title="t('inventory.settings.valuation.title')" :description="t('inventory.settings.valuation.hint')" :can-edit="canEdit" @save="save" @revert="revert" @reload="reload">
    <UAlert v-if="noDeliveries" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('inventory.settings.valuation.noDeliveries')" data-testid="inventory-valuation-no-deliveries" />
    <UFormField :label="t('inventory.settings.valuation.title')">
      <SharedOptionCards v-model="draft.valuation" :options="valuationItems" :disabled="locked" :label="t('inventory.settings.valuation.title')" data-testid="inventory-valuation" />
    </UFormField>
    <UFormField :label="t('inventory.settings.costMethod.title')" :help="t('inventory.settings.costMethod.hint')">
      <SharedOptionCards v-model="draft.cost_method" :options="methodItems" :disabled="locked" :label="t('inventory.settings.costMethod.title')" data-testid="inventory-cost-method" />
    </UFormField>
    <p v-if="draft.cost_method === 'standard'" class="text-sm text-muted" data-testid="inventory-standard-cost-note">{{ t('inventory.settings.costMethod.standardNote') }}</p>
    <section v-if="inUse" class="grid gap-2 rounded-control border border-default px-3 py-2" :aria-label="t('inventory.settings.valuation.inUseTitle')" data-testid="inventory-valuation-in-use">
      <h3 class="text-sm font-medium text-highlighted">{{ t('inventory.settings.valuation.inUseTitle') }}</h3>
      <ul class="grid gap-1 text-sm">
        <li class="flex justify-between gap-4"><span>{{ t('inventory.settings.valuation.stockOnHand') }}</span><bdi dir="ltr" class="font-medium tabular-nums">{{ inUse.stock_on_hand }}</bdi></li>
        <li class="flex justify-between gap-4"><span>{{ t('inventory.settings.valuation.openMoves') }}</span><bdi dir="ltr" class="font-medium tabular-nums">{{ inUse.open_period_moves }}</bdi></li>
        <li class="flex justify-between gap-4"><span>{{ t('inventory.settings.valuation.unclosed') }}</span><bdi dir="ltr" class="font-medium tabular-nums">{{ inUse.unclosed_companies }}</bdi></li>
      </ul>
      <NuxtLink :to="VALUATION_PATH" class="text-sm font-medium text-primary underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" data-testid="inventory-valuation-closing-link">{{ t('inventory.settings.valuation.closingLink') }}</NuxtLink>
    </section>
    <section v-if="missing.length" class="grid gap-2 rounded-control border border-default px-3 py-2" :aria-label="t('inventory.settings.valuation.missingTitle')" data-testid="inventory-valuation-missing">
      <h3 class="text-sm font-medium text-highlighted">{{ t('inventory.settings.valuation.missingTitle') }}</h3>
      <ul class="grid gap-1 text-sm">
        <li v-for="account in missing" :key="account">{{ t(`inventory.settings.valuation.accounts.${account}`) }}</li>
      </ul>
    </section>
  </SharedSettingsCard>
</template>
