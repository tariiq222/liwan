<script setup lang="ts">
import { recordParentTo } from '@/utils/recordListOrigin'
import PartnerCreditLimitForm from '@/components/finance/PartnerCreditLimitForm.vue'
import { ApiError } from '@/composables/useApi'
import { useFinancePartnerCreditLimit } from '@/composables/finance/useFinancePartnerCreditLimit'
import { useFinancePartner } from '@/composables/finance/useFinancePartners'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'

// The credit-limit editor of one partner, a full child page of the partner record (never an overlay). Reading needs
// both `finance.partners.read` and `finance.setup.read`; nothing is fetched without them, and the response's
// `can_manage` decides whether the form may be saved.
const route = useRoute()
const sourcePaths = useRecordListPaths(['/finance/partners'])
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => Number(route.params.partnerId))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canRead = computed(() => can('finance.partners.read') && can('finance.setup.read'))
const query = useFinancePartnerCreditLimit(computed(() => validId.value ? id.value : null), canRead)
const partnerQuery = useFinancePartner(computed(() => canRead.value && validId.value ? id.value : null))
const creditLimit = computed(() => query.data.value)
const partner = computed(() => partnerQuery.data.value)
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
// A child page always returns to its partner record, keeping the list origin the record carried.
const backTo = computed(() => recordParentTo(`/finance/partners/${id.value}`, {
  ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
}, sourcePaths.value, route.hash))
const headerTags = computed<PageHeaderTag[]>(() => partner.value
  ? [{ label: partner.value.name, kind: 'person', icon: 'i-lucide-user', testId: 'finance-partner-credit-limit-partner' }]
  : [])

async function reloadRecord() {
  const result = await query.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
function saved() { void navigateTo(backTo.value) }
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('finance.partners.creditLimit.editorTitle')" :tags="headerTags" :back-to="backTo" />
    <SharedForbiddenState v-if="!canRead" :description="t('errors.forbidden')" />
    <SharedPageState
      v-else
      empty-icon="i-lucide-gauge"
      :loading="query.isLoading.value"
      :error="pageError"
      :empty="!query.isLoading.value && !pageError && !creditLimit"
      @retry="query.refetch"
    >
      <PartnerCreditLimitForm
        v-if="creditLimit"
        :key="creditLimit.partner_id"
        :record="creditLimit"
        :back-to="backTo"
        :reload-record="reloadRecord"
        @saved="saved"
      />
    </SharedPageState>
  </SharedPageContainer>
</template>
