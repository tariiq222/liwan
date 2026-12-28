<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import CurrencyRateForm from '@/components/finance/currency/CurrencyRateForm.vue'
import CurrencyRecordBody from '@/components/finance/currency/CurrencyRecordBody.vue'
import { currencyPath } from '@/components/finance/currency/currencyModel'
import { useCurrencyRecord } from '@/components/finance/currency/useCurrencyRecord'

// The rate create panel over its currency's record: the record stays drawn behind it, and closing returns to it.
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const record = useCurrencyRecord(true)
const recordPath = computed(() => currencyPath(record.code ?? ''))
const backTo = computed(() => safeReturnTo(route.query.returnTo, recordPath.value, [recordPath.value]))
const allowed = computed(() => can('finance.currency.manage') && !!record.currency && !record.currency.is_company_currency)
</script>

<template>
  <SharedRecordPage v-bind="record.header" hide-header @retry="record.retry">
    <CurrencyRecordBody :record="record" background />
  </SharedRecordPage>
  <SharedActionModal size="md" :title="t('financeCurrency.rates.new')" :back-to="backTo">
    <SharedPageState :loading="record.header.loading" :error="record.header.error" @retry="record.retry">
      <CurrencyRateForm v-if="allowed && record.code" :code="record.code" :company-currency="record.companyCurrency" :back-to="backTo" @saved="router.replace(backTo)" />
      <SharedForbiddenState v-else-if="record.currency" :description="t('financeCurrency.forbidden')" />
    </SharedPageState>
  </SharedActionModal>
</template>
