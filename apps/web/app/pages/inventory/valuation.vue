<script setup lang="ts">
import { formatDate, localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { formatClosingAmount } from '@/composables/inventory/inventoryFormat'
import { INVENTORY_SETTINGS_PATH } from '@/composables/inventory/inventoryPaths'
import { useInventoryClosingPreview, useInventoryValuationState } from '@/composables/inventory/useInventoryValuation'
import { queryDay } from '@/utils/routeQuery'

// The periodic stock closing: where the valuation stands, the day to close at (in the address, so a refresh shows the same
// preview), the lines the closing would post and the one button that posts exactly that preview. Reading needs the stock and
// the finance closing reads; posting also needs both manage rights, which the state reports as `can_close`.
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const allowed = computed(() => can('inventory.stock.read') && can('finance.closing.read'))
const today = localIsoDay()
const date = computed(() => queryDay(route.query.date) ?? today)
const state = useInventoryValuationState(allowed)
const preview = useInventoryClosingPreview(date, allowed)
const shown = computed(() => preview.data.value)
const current = computed(() => !!shown.value && shown.value.date === date.value && !preview.isPlaceholderData.value)
const dash = computed(() => t('app.notAvailable'))
const closing = computed(() => state.data.value?.closing)

function setDate(value: string | null) {
  void router.replace({ path: route.path, query: { ...route.query, date: value && value !== today ? value : undefined } })
}
async function refresh() { await Promise.all([preview.refetch(), state.refetch()]) }
</script>

<template>
  <SharedListPage :title="t('inventory.valuation.title')" :description="t('inventory.valuation.description')">
    <template v-if="allowed && state.data.value" #kpis>
      <div class="liwan-auto-grid gap-(--liwan-gap-card)">
        <SharedMetricTile density="compact" icon="i-lucide-calculator" :label="t('inventory.valuation.state.valuation')" :value="t(`inventory.settings.valuation.${state.data.value.valuation}`)" data-testid="inventory-state-valuation" />
        <SharedMetricTile density="compact" icon="i-lucide-scale" :label="t('inventory.valuation.state.costMethod')" :value="t(`inventory.settings.costMethod.${state.data.value.cost_method}`)" data-testid="inventory-state-cost-method" />
        <SharedMetricTile density="compact" icon="i-lucide-calendar-check" :label="t('inventory.valuation.state.lastClosing')" :value="closing?.last_date ? formatDate(closing.last_date) : dash" data-testid="inventory-state-last-closing" />
        <SharedMetricTile density="compact" :tone="closing?.due ? 'warning' : 'success'" :icon="closing?.due ? 'i-lucide-hourglass' : 'i-lucide-circle-check'" :label="t('inventory.valuation.state.due')" :value="closing?.due ? t('inventory.valuation.state.dueYes', { amount: formatClosingAmount(closing.total_debit) }) : t('inventory.valuation.state.dueNo')" data-testid="inventory-state-due" />
      </div>
    </template>
    <SharedForbiddenState v-if="!allowed" :description="t('inventory.valuation.forbidden')" />
    <SharedPageState v-else :loading="state.isPending.value" :error="state.error.value" :empty="false" @retry="state.refetch">
      <div v-if="state.data.value" class="grid gap-(--liwan-gap-card)">
        <UAlert v-if="state.data.value.valuation === 'real_time' && !state.data.value.readiness.ready" role="alert" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('inventory.valuation.notReady')" data-testid="inventory-valuation-not-ready">
          <template #description>
            <ul class="grid gap-1"><li v-for="account in state.data.value.readiness.missing" :key="account">{{ t(`inventory.settings.valuation.accounts.${account}`) }}</li></ul>
          </template>
        </UAlert>
        <UAlert v-if="!state.data.value.deliveries_enabled" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('inventory.settings.valuation.noDeliveries')" data-testid="inventory-valuation-no-deliveries" />
        <SharedRecordSection variant="panel" :title="t('inventory.valuation.day.title')" :description="t('inventory.valuation.day.hint')">
          <UFormField :label="t('inventory.valuation.day.label')" name="inventory-closing-date">
            <SharedDateField id="inventory-closing-date" :model-value="date" :max-value="today" :disabled="!hydrated" data-testid="inventory-closing-date" @update:model-value="setDate" />
          </UFormField>
        </SharedRecordSection>
        <SharedPageState :loading="preview.isPending.value" :error="preview.error.value" :empty="false" :keep-content="!!shown" @retry="preview.refetch">
          <div v-if="shown" class="grid gap-(--liwan-gap-card)">
            <InventoryClosingPreview :preview="shown" :loading="preview.isFetching.value" />
            <InventoryClosingActions :preview="shown" :can-close="state.data.value.can_close" :current="current" @refresh="refresh" />
          </div>
        </SharedPageState>
        <p v-if="can('inventory.settings.manage')" class="text-sm text-muted">
          <NuxtLink :to="`${INVENTORY_SETTINGS_PATH}#valuation`" class="underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">{{ t('inventory.valuation.settingsLink') }}</NuxtLink>
        </p>
      </div>
    </SharedPageState>
  </SharedListPage>
</template>
