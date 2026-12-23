<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import HelpdeskIntakeForm from '@/components/helpdesk/settings/HelpdeskIntakeForm.vue'
import HelpdeskIntakesSection from '@/components/helpdesk/settings/HelpdeskIntakesSection.vue'
import { useHelpdeskIntakes } from '@/composables/helpdesk/useHelpdeskIntake'
import { useHelpdeskResources } from '@/composables/helpdesk/useHelpdeskResources'

const DEFAULT_BACK_TO = '/settings/apps/helpdesk#intakes'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('helpdesk.settings.manage'))
const canRead = computed(() => can('helpdesk.settings.read'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/settings/apps/helpdesk']))
const resources = useHelpdeskResources(() => canManage.value || canRead.value)
const intakes = useHelpdeskIntakes(canRead)
const teams = computed(() => (resources.data.value?.teams ?? []).filter(row => row.active))
const categories = computed(() => (resources.data.value?.categories ?? []).filter(row => row.active))

function retry() {
  if (!hydrated.value) return
  void resources.refetch()
}
</script>

<template>
  <SharedSettingsPage>
    <HelpdeskIntakesSection v-if="canRead && intakes.data.value" :rows="intakes.data.value.items" :can-edit="canManage" />
  </SharedSettingsPage>
  <SharedCreatePanel :title="t('helpdesk.settings.intakes.add')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="resources.isPending.value" :error="resources.error.value" @retry="retry">
      <HelpdeskIntakeForm v-if="resources.data.value" :teams="teams" :categories="categories" @done="router.replace(backTo)" @cancel="router.push(backTo)" />
    </SharedPageState>
  </SharedCreatePanel>
</template>
