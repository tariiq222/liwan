<script setup lang="ts">
import type { HrPayrollRelationship } from '@liwan/contracts'

// The non-blocking notice for a relationship other than employee: the customer's classification stands, the text
// says whether GOSI and end of service are calculated for the person, and nothing here stops a run or a payment.
defineProps<{ relationship: HrPayrollRelationship; statutoryBenefits: boolean }>()

const { t } = useI18n()
</script>

<template>
  <UAlert
    v-if="relationship !== 'employee'" role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert"
    :title="t('hrPayroll.compensation.relationshipWarningTitle')" :description="t(statutoryBenefits ? 'hrPayroll.compensation.relationshipWarningBody' : 'hrPayroll.compensation.relationshipWarningBodyExcluded')"
    data-testid="hr-relationship-warning"
  />
</template>
