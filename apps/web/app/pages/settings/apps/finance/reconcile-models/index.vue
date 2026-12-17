<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import ReconcileModelsSection from '@/components/finance/records/ReconcileModelsSection.vue'

const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const allowed = computed(() => can('finance.bank.read'))
const canManage = computed(() => can('finance.bank.manage'))
</script>

<template>
  <SharedListPage
    :title="t('financeRecords.reconcileModels.title')"
    :description="t('financeRecords.reconcileModels.description')"
    :create-to="allowed && canManage ? { path: '/settings/apps/finance/reconcile-models/new', query: returnToQuery(route.fullPath) } : undefined"
    :create-label="t('financeRecords.reconcileModels.new')"
    create-test-id="finance-record-reconcile-model-new"
  >
    <SharedForbiddenState v-if="!allowed" :description="t('financeRecords.forbidden')" />
    <ReconcileModelsSection v-else />
  </SharedListPage>
</template>
