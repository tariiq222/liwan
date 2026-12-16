<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { ApiError } from '@/composables/useApi'
import { useFinanceCurrencyRates } from '@/composables/finance/useFinanceCurrency'
import CurrencyRateForm from '@/components/finance/currency/CurrencyRateForm.vue'
import { currencyPath, rateEditable, routeCurrencyCode } from '@/components/finance/currency/currencyModel'
import { useCurrencyRecord } from '@/components/finance/currency/useCurrencyRecord'
import { queryDay, queryPositiveInt } from '@/utils/routeQuery'

// The edit page of one rate. The API reads rates by day, so the link carries the rate's `date`; one company rate exists per
// currency and day, and the id picks it out.
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const record = useCurrencyRecord(true)
const code = computed(() => routeCurrencyCode(route.params.code))
const id = computed(() => queryPositiveInt(route.params.id))
const day = computed(() => queryDay(route.query.date))
const canManage = computed(() => can('finance.currency.manage'))
const rates = useFinanceCurrencyRates(code, () => ({ date_from: day.value ?? undefined, date_to: day.value ?? undefined, limit: 10, offset: 0 }), () => canManage.value && !!day.value && !!id.value)
const rate = computed(() => rates.data.value?.items.find(item => item.id === id.value && rateEditable(item)) ?? null)
const recordPath = computed(() => currencyPath(code.value ?? ''))
const backTo = computed(() => safeReturnTo(route.query.returnTo, recordPath.value, [recordPath.value]))
const missing = computed(() => !code.value || !id.value || !day.value || (!!rates.data.value && !rate.value))
const pageError = computed(() => missing.value ? new ApiError(404, 'not_found', t('errors.generic')) : rates.error.value)
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('financeCurrency.rates.editTitle', { code: code ?? '' })" :back-to="backTo" :back-label="record.header.title" />
    <SharedForbiddenState v-if="!canManage" :description="t('financeCurrency.forbidden')" />
    <SharedPageState
      v-else
      :loading="!missing && rates.isPending.value"
      :error="pageError"
      @retry="rates.refetch()"
    >
      <SharedFormSection v-if="rate && code" panel>
        <CurrencyRateForm :key="rate.id" :code="code" :company-currency="record.companyCurrency" :rate="rate" :back-to="backTo" @saved="router.replace(backTo)" @conflict="rates.refetch()" />
      </SharedFormSection>
    </SharedPageState>
  </SharedPageContainer>
</template>
