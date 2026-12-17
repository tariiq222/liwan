<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import FiscalPositionsSection from '@/components/finance/records/FiscalPositionsSection.vue'

const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const allowed = computed(() => can('finance.taxes.read'))
const canManage = computed(() => can('finance.taxes.manage'))
</script>

<template>
  <SharedListPage
    :title="t('financeRecords.fiscalPositions.title')"
    :description="t('financeRecords.fiscalPositions.description')"
    :create-to="allowed && canManage ? { path: '/settings/apps/finance/fiscal-positions/new', query: returnToQuery(route.fullPath) } : undefined"
    :create-label="t('financeRecords.fiscalPositions.new')"
    create-test-id="finance-record-fiscal-position-new"
  >
    <SharedForbiddenState v-if="!allowed" :description="t('financeRecords.forbidden')" />
    <FiscalPositionsSection v-else />
  </SharedListPage>
</template>
