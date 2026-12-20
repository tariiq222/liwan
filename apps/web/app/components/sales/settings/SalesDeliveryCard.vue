<script setup lang="ts">
import { SalesDeliveredProductsDetailsSchema, SalesOpenDeliveriesDetailsSchema, type SalesDeliveryMode, type SalesGoodsInvoicePolicy, type SalesSettings } from '@liwan/contracts'
import { useSalesSettingsCard } from '@/composables/sales/useSalesSettingsCard'

// Whether a confirmed order makes deliveries (a delivery order in Inventory) and what a new goods product is invoiced on. The two
// are saved together, because invoicing on the quantity delivered only works while deliveries are made. A change applies to the
// orders confirmed and the products created after it; turning deliveries off is refused while any is still open, and the refusal
// lists them. The card is shown while the tenant has Inventory (the server leaves both values out otherwise), and it is editable
// only for a holder of both `sales.settings.manage` and `inventory.settings.manage`.
const props = defineProps<{ settings: SalesSettings; canEdit: boolean; reloadSettings: () => Promise<SalesSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const { draft, state, save, revert, reload, refusedField, refusal } = useSalesSettingsCard(['delivery_mode', 'goods_invoice_policy_default'] as const, { settings: () => props.settings, reload: () => props.reloadSettings() })
const modes: SalesDeliveryMode[] = ['none', 'picking']
const policies: SalesGoodsInvoicePolicy[] = ['ordered', 'delivered']
const mode = computed({ get: () => draft.value.delivery_mode ?? 'none', set: value => { draft.value.delivery_mode = value as SalesDeliveryMode } })
const policy = computed({ get: () => draft.value.goods_invoice_policy_default ?? 'ordered', set: value => { draft.value.goods_invoice_policy_default = value as SalesGoodsInvoicePolicy } })
const modeItems = computed(() => modes.map(value => ({ value, label: t(`sales.settings.delivery.${value}`), description: t(`sales.settings.delivery.${value}Hint`) })))
// Invoicing on the quantity delivered is offered only while deliveries are made, as the server refuses the other pair.
const policyItems = computed(() => policies.map(value => ({
  value,
  label: t(`sales.settings.delivery.policy.${value}`),
  description: t(`sales.settings.delivery.policy.${value}Hint`),
  disabled: value === 'delivered' && mode.value === 'none',
})))
const pairInvalid = computed(() => mode.value === 'none' && policy.value === 'delivered')
const policyError = computed(() => pairInvalid.value || refusedField.value === 'goods_invoice_policy_default' ? t('sales.settings.delivery.policy.needsPicking') : undefined)
const editable = computed(() => props.canEdit && can('inventory.settings.manage'))
const missingInventoryRight = computed(() => props.canEdit && !can('inventory.settings.manage'))
// What keeps the deliveries on: the open delivery moves (a transfer and its product each), or only that goods products are invoiced on delivery.
const blockers = computed(() => {
  const failure = refusal.value
  if (failure?.status !== 422) return null
  if (failure.code === 'open_deliveries') {
    const details = SalesOpenDeliveriesDetailsSchema.safeParse(failure.details)
    return details.success ? { key: 'openDeliveries', lines: details.data.items.map(item => `${item.picking.name} · ${item.product.name}`), hidden: details.data.hidden } : null
  }
  if (failure.code === 'delivered_products_exist') return SalesDeliveredProductsDetailsSchema.safeParse(failure.details).success ? { key: 'deliveredProductsExist', lines: [], hidden: 0 } : null
  return null
})
const submit = () => (pairInvalid.value ? undefined : save())
const locked = computed(() => !hydrated.value || !editable.value || state.value.saving || state.value.reloading)
</script>

<template>
  <SharedSettingsCard id="delivery" v-bind="state" :title="t('sales.settings.delivery.title')" :description="t('sales.settings.delivery.hint')" :can-edit="editable" @save="submit" @revert="revert" @reload="reload">
    <UAlert v-if="missingInventoryRight" color="info" variant="subtle" icon="i-lucide-lock" :title="t('sales.settings.delivery.needsInventory')" data-testid="sales-delivery-needs-inventory" />
    <UFormField :label="t('sales.settings.delivery.mode')" :help="t('sales.settings.delivery.modeHint')">
      <SharedOptionCards v-model="mode" :options="modeItems" :disabled="locked" :label="t('sales.settings.delivery.mode')" data-testid="sales-delivery-mode" />
    </UFormField>
    <UAlert v-if="blockers" role="alert" color="error" variant="subtle" icon="i-lucide-triangle-alert" :title="t(`sales.settings.delivery.errors.${blockers.key}`)" data-testid="sales-delivery-blockers">
      <template #description>
        <ul v-if="blockers.lines.length" class="grid gap-1">
          <li v-for="(line, index) in blockers.lines" :key="index" data-testid="sales-delivery-blocker"><bdi>{{ line }}</bdi></li>
        </ul>
        <p v-if="blockers.hidden > 0" data-testid="sales-delivery-blockers-hidden">{{ t('sales.settings.delivery.errors.more', { count: blockers.hidden }) }}</p>
      </template>
    </UAlert>
    <UFormField :label="t('sales.settings.delivery.policy.title')" :help="t('sales.settings.delivery.policy.hint')" :error="policyError">
      <SharedOptionCards v-model="policy" :options="policyItems" :disabled="locked" :label="t('sales.settings.delivery.policy.title')" data-testid="sales-delivery-policy" />
    </UFormField>
  </SharedSettingsCard>
</template>
