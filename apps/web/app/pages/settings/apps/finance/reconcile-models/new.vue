<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import ReconcileModelEditor from '@/components/finance/records/ReconcileModelEditor.vue'
import ReconcileModelsSection from '@/components/finance/records/ReconcileModelsSection.vue'

const LIST_PATH = '/settings/apps/finance/reconcile-models'
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const canRead = computed(() => can('finance.bank.read'))
const canManage = computed(() => can('finance.bank.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, LIST_PATH, [LIST_PATH]))
</script>

<template>
  <SharedListPage :title="t('financeRecords.reconcileModels.title')" hide-header>
    <ReconcileModelsSection v-if="canRead" background />
  </SharedListPage>
  <SharedCreatePanel :title="t('financeRecords.reconcileModels.new')" :back-to="backTo" size="wide">
    <ReconcileModelEditor v-if="canManage" @done="router.replace(backTo)" @cancel="router.push(backTo)" />
    <SharedForbiddenState v-else :description="t('financeRecords.forbidden')" />
  </SharedCreatePanel>
</template>
