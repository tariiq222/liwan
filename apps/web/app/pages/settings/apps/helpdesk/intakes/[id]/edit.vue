<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import HelpdeskIntakeForm from '@/components/helpdesk/settings/HelpdeskIntakeForm.vue'
import { useHelpdeskIntakes } from '@/composables/helpdesk/useHelpdeskIntake'
import { useHelpdeskResources } from '@/composables/helpdesk/useHelpdeskResources'
import { queryPositiveInt } from '@/utils/routeQuery'

const DEFAULT_BACK_TO = '/settings/apps/helpdesk#intakes'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('helpdesk.settings.manage'))
const id = computed(() => queryPositiveInt(route.params.id))
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/settings/apps/helpdesk']))
const enabled = () => canManage.value && id.value !== null
const intakes = useHelpdeskIntakes(enabled)
const resources = useHelpdeskResources(enabled)
const intake = computed(() => intakes.data.value?.items.find(row => row.id === id.value) ?? null)
const teams = computed(() => (resources.data.value?.teams ?? []).filter(row => row.active || row.id === intake.value?.team?.id))
const categories = computed(() => (resources.data.value?.categories ?? []).filter(row => row.active || row.id === intake.value?.category?.id))
const loading = computed(() => id.value !== null && (intakes.isPending.value || resources.isPending.value))
const error = computed(() => id.value === null
  ? { status: 404 }
  : (intakes.error.value ?? resources.error.value ?? (!loading.value && intakes.data.value && !intake.value ? { status: 404 } : null)))

function retry() {
  if (!hydrated.value) return
  void intakes.refetch()
  void resources.refetch()
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('helpdesk.settings.intakes.editTitle')" :back-to="backTo" :back-label="t('helpdesk.settings.intakes.title')" />
    <SharedForbiddenState v-if="!canManage" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="loading" :error="error" @retry="retry">
      <SharedFormSection v-if="intake && resources.data.value" panel>
        <HelpdeskIntakeForm :key="intake.id" :intake="intake" :teams="teams" :categories="categories" @done="router.replace(backTo)" @cancel="router.push(backTo)" />
      </SharedFormSection>
    </SharedPageState>
  </SharedPageContainer>
</template>
