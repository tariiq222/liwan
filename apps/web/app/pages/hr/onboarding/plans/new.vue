<script setup lang="ts">
import PlanForm from '@/components/hr/lifecycle/PlanForm.vue'

const NAMESPACE = 'hrOnboarding'
const { t } = useI18n()
const { can } = useAccess()
const backTo = '/hr/onboarding/plans'
function saved() {
  void navigateTo({ path: backTo }, { replace: true })
}
</script>

<template>
  <SharedActionModal :title="t(`hrOnboarding.plans.new`)" :back-to="backTo">
    <SharedForbiddenState v-if="!can('hr.onboarding.manage')" :description="t(`hrOnboarding.errors.forbidden`)" />
    <PlanForm v-else area="onboarding" :namespace="NAMESPACE" :back-to="backTo" @saved="saved" />
  </SharedActionModal>
</template>
