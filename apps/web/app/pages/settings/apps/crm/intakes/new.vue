<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import CrmIntakeForm from '@/components/crm/settings/CrmIntakeForm.vue'
import CrmIntakesSection from '@/components/crm/settings/CrmIntakesSection.vue'

// The create panel over the CRM settings: make a lead intake, then open its page, where its keys are made or its websites shown.
const DEFAULT_BACK_TO = '/settings/apps/crm#intakes'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('crm.settings.manage'))
const canRead = computed(() => can('crm.settings.read'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/settings/apps/crm']))
</script>

<template>
  <SharedSettingsPage>
    <CrmIntakesSection v-if="canRead" :can-edit="canManage" />
  </SharedSettingsPage>
  <SharedActionModal :title="t('crm.settings.intakes.add')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.forbidden')" />
    <CrmIntakeForm v-else @done="intake => router.replace({ path: `/settings/apps/crm/intakes/${intake.id}/edit`, query: { returnTo: backTo } })" @cancel="router.push(backTo)" />
  </SharedActionModal>
</template>
