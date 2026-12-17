<script setup lang="ts">
import { usePatchFinanceCurrency } from '@/composables/finance/useFinanceCurrency'
import { currencyErrorMessage, currencyPath } from './currencyModel'
import type { CurrencyRecordState } from './useCurrencyRecord'

// The header actions of a currency: add a rate (the primary action), and activate it again or ask to deactivate it. The
// company currency has neither: its rate is always one and it cannot be deactivated.
const props = defineProps<{ record: CurrencyRecordState }>()
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const hydrated = useHydrated()
const patch = usePatchFinanceCurrency()
const canManage = computed(() => can('finance.currency.manage') && !!props.record.currency && !props.record.currency.is_company_currency)
const newRateTo = computed(() => ({ path: `${currencyPath(props.record.code ?? '')}/rates/new`, query: { returnTo: route.fullPath } }))

async function activate() {
  const currency = props.record.currency
  if (!currency || patch.isPending.value) return
  props.record.message = ''
  try {
    await patch.mutateAsync({ code: currency.code, body: { active: true, expected_active: currency.active } })
  } catch (cause) {
    props.record.message = currencyErrorMessage(cause, t)
  }
}
</script>

<template>
  <template v-if="canManage && record.currency">
    <UButton v-if="!record.currency.active" color="neutral" variant="outline" icon="i-lucide-circle-check" :disabled="!hydrated || patch.isPending.value" :loading="patch.isPending.value" :label="t('financeCurrency.record.activate')" data-testid="finance-currency-activate" @click="activate" />
    <UButton v-else color="neutral" variant="outline" icon="i-lucide-circle-off" :disabled="!hydrated || record.deactivating" :label="t('financeCurrency.record.deactivate')" data-testid="finance-currency-deactivate" @click="record.deactivating = true" />
    <UButton icon="i-lucide-plus" :to="newRateTo" :disabled="!hydrated" :label="t('financeCurrency.rates.new')" data-testid="finance-currency-rate-new" />
  </template>
</template>
