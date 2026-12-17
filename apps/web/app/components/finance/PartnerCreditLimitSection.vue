<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { ApiError } from '@/composables/useApi'
import { useFinancePartnerCreditLimit } from '@/composables/finance/useFinancePartnerCreditLimit'
import Money from './invoices/Money.vue'

// The partner's configured credit limit: what is applied now and the company fallback it may follow. Only the server's
// `can_manage` offers the full-page editor; a partner that is hidden or not eligible for a limit answers 404 and the
// section stays out of the record.
const props = defineProps<{ partnerId: number; partnerName: string; editTo: RouteLocationRaw }>()
const { t } = useI18n()
const query = useFinancePartnerCreditLimit(() => props.partnerId)
const limit = computed(() => query.data.value)
const unavailable = computed(() => query.error.value instanceof ApiError && query.error.value.status === 404)
</script>

<template>
  <SharedRecordSection
    v-if="!unavailable"
    id="credit-limit"
    variant="panel"
    :title="t('finance.partners.creditLimit.title')"
    :description="t('finance.partners.creditLimit.hint')"
    data-testid="finance-partner-credit-limit"
  >
    <template v-if="limit?.can_manage" #actions>
      <UButton
        color="neutral"
        variant="outline"
        size="sm"
        icon="i-lucide-pencil"
        :to="editTo"
        :label="t('finance.partners.creditLimit.edit')"
        :aria-label="t('finance.partners.creditLimit.editAria', { name: partnerName })"
        data-testid="finance-partner-credit-limit-edit"
      />
    </template>
    <SharedPageState :loading="query.isLoading.value" :error="query.error.value" :keep-content="!!limit" @retry="query.refetch">
      <SharedPropertiesPanel v-if="limit">
        <SharedPropertyRow :label="t('finance.partners.creditLimit.current')">
          <span class="inline-flex flex-wrap items-center gap-2">
            <Money :amount="limit.credit_limit" :currency="limit.currency" data-testid="finance-partner-credit-limit-current" />
            <SharedStatusBadge
              size="sm"
              :tone="limit.use_partner_credit_limit ? 'info' : 'neutral'"
              :label="t(limit.use_partner_credit_limit ? 'finance.partners.creditLimit.custom' : 'finance.partners.creditLimit.usesDefault')"
              data-testid="finance-partner-credit-limit-kind"
            />
          </span>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('finance.partners.creditLimit.companyDefault')">
          <Money :amount="limit.account_default_credit_limit" :currency="limit.currency" data-testid="finance-partner-credit-limit-default" />
        </SharedPropertyRow>
        <SharedPropertyRow v-if="limit.open_cheque_amount" :label="t('finance.partners.creditLimit.openCheques')">
          <Money :amount="limit.open_cheque_amount" :currency="limit.currency" data-testid="finance-partner-credit-limit-open-cheques" />
          <p class="mt-1 text-xs text-muted" data-testid="finance-partner-credit-limit-open-cheques-hint">{{ t('finance.partners.creditLimit.openChequesHint') }}</p>
        </SharedPropertyRow>
      </SharedPropertiesPanel>
    </SharedPageState>
  </SharedRecordSection>
</template>
