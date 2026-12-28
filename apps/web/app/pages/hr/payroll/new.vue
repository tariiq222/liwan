<script setup lang="ts">
import PayrollRunCreateForm from '@/components/hr/payroll/PayrollRunCreateForm.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import type { HrPayrollRun } from '@liwan/contracts'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()

const sourcePaths = useRecordListPaths(['/hr/payroll'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const canManage = computed(() => can('hr.payroll.manage'))

function saved(run: HrPayrollRun) {
  void navigateTo({ path: `/hr/payroll/${run.id}`, query: { returnTo: router.resolve(backTo.value).fullPath } }, { replace: true })
}
</script>

<template>
  <SharedActionModal size="md" :title="t('hrPayroll.runs.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" />
    <PayrollRunCreateForm v-else :back-to="backTo" @saved="saved" />
  </SharedActionModal>
</template>
