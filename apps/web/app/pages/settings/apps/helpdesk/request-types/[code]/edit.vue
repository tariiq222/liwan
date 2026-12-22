<script setup lang="ts">
import { REQUEST_TYPE_CODES } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import HelpdeskRequestTypeForm from '@/components/helpdesk/settings/HelpdeskRequestTypeForm.vue'
import { useHelpdeskRequestTypes } from '@/composables/helpdesk/useHelpdeskIntake'
import { useHelpdeskResources } from '@/composables/helpdesk/useHelpdeskResources'

const DEFAULT_BACK_TO = '/settings/apps/helpdesk#intakes'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('helpdesk.settings.manage'))
const code = computed(() => REQUEST_TYPE_CODES.find(value => value === route.params.code) ?? null)
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/settings/apps/helpdesk']))
const enabled = () => canManage.value && code.value !== null
const requestTypes = useHelpdeskRequestTypes(enabled)
const resources = useHelpdeskResources(enabled)
const requestType = computed(() => requestTypes.data.value?.items.find(row => row.code === code.value) ?? null)
const teams = computed(() => (resources.data.value?.teams ?? []).filter(row => row.active || row.id === requestType.value?.team?.id))
const loading = computed(() => code.value !== null && (requestTypes.isPending.value || resources.isPending.value))
const error = computed(() => code.value === null
  ? { status: 404 }
  : (requestTypes.error.value ?? resources.error.value ?? (!loading.value && requestTypes.data.value && !requestType.value ? { status: 404 } : null)))

function retry() {
  if (!hydrated.value) return
  void requestTypes.refetch()
  void resources.refetch()
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="code ? t(`helpdesk.requestTypes.${code}`) : t('helpdesk.settings.requestTypes.title')" :back-to="backTo" :back-label="t('helpdesk.settings.requestTypes.title')" />
    <SharedForbiddenState v-if="!canManage" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="loading" :error="error" @retry="retry">
      <SharedFormSection v-if="requestType && resources.data.value" panel>
        <HelpdeskRequestTypeForm :key="requestType.code" :request-type="requestType" :teams="teams" @done="router.replace(backTo)" @cancel="router.push(backTo)" />
      </SharedFormSection>
    </SharedPageState>
  </SharedPageContainer>
</template>
