<script setup lang="ts">
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import IntegrationSiteDetails from '@/components/settings/IntegrationSiteDetails.vue'
import { ApiError } from '@/composables/useApi'
import { useIntegrationSite } from '@/composables/useIntegrationSites'
import { useIntegrationSitesAccess } from '@/composables/useIntegrationSitesAccess'

// One website as a page of its own. Reading needs integrations.read; every action needs integrations.manage.
const BACK_TO = '/settings/integrations'
const route = useRoute()
const { t } = useI18n()
const { canRead, canManage, keptForReading, closedToRead } = useIntegrationSitesAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const site = useIntegrationSite(id, canRead)
const record = computed(() => site.data.value)
const pageError = computed(() => (canRead.value && id.value === null ? new ApiError(404, 'not_found', t('integrations.sites.record.notFound')) : site.error.value))
// A page without a record (closed, forbidden, missing) is still named.
const title = computed(() => record.value?.name ?? (site.isLoading.value ? '' : t('integrations.sites.title')))
const tags = computed<PageHeaderTag[]>(() => (record.value
  ? [statusTag({ tone: record.value.active ? 'success' : 'neutral', label: t(record.value.active ? 'integrations.sites.active' : 'integrations.sites.inactive') }, 'integration-site-state-tag')]
  : []))
</script>

<template>
  <SharedRecordPage
    :keep-content="!!record"
    :title="title"
    :tags="tags"
    :back-to="BACK_TO"
    :back-label="t('integrations.sites.record.back')"
    :loading="site.isLoading.value"
    :error="pageError"
    @retry="site.refetch()"
  >
    <SubscriptionLockedApplication v-if="closedToRead" v-bind="closedToRead" />
    <SharedForbiddenState v-else-if="!canRead" :description="t('integrations.errors.forbidden')" />
    <IntegrationSiteDetails v-else-if="record" :key="record.id" :site="record" :can-manage="canManage" :kept-for-reading="keptForReading" @deleted="navigateTo(BACK_TO, { replace: true })" />
  </SharedRecordPage>
</template>
