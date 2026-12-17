<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import FinanceEntryTemplateForm from '@/components/finance/templates/FinanceEntryTemplateForm.vue'
import FinanceEntryTemplateList from '@/components/finance/templates/FinanceEntryTemplateList.vue'
import { TEMPLATES_PATH, templateRecordPath } from '@/components/finance/templates/templateModel'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('finance.entries.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, TEMPLATES_PATH, [TEMPLATES_PATH]))

function saved(id: number) {
  void navigateTo({ path: templateRecordPath(id), query: { returnTo: backTo.value } }, { replace: true })
}
</script>

<template>
  <SharedListPage :title="t('finance.recurring.templates.title')" hide-header>
    <FinanceEntryTemplateList background />
  </SharedListPage>
  <SharedCreatePanel size="wide" :title="t('finance.recurring.templates.new')" :back-to="backTo">
    <FinanceEntryTemplateForm v-if="canManage" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('financeAccounting.forbidden')" />
  </SharedCreatePanel>
</template>
