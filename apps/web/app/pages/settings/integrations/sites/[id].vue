<script setup lang="ts">
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import IntegrationSiteDetails from '@/components/settings/IntegrationSiteDetails.vue'
import { useIntegrationSite } from '@/composables/useIntegrationSites'

// One website as a page of its own. Reading needs integrations.read; every action needs integrations.manage.
const BACK_TO = '/settings/integrations'
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const forbidden = computed(() => !can('integrations.read'))
const site = useIntegrationSite(id, () => !forbidden.value)
const record = computed(() => site.data.value)
const tags = computed<PageHeaderTag[]>(() => (record.value
  ? [statusTag({ tone: record.value.active ? 'success' : 'neutral', label: t(record.value.active ? 'integrations.sites.active' : 'integrations.sites.inactive') }, 'integration-site-state-tag')]
  : []))
</script>

<template>
  <SharedRecordPage
    :keep-content="!!record"
    :title="record?.name ?? ''"
    :tags="tags"
    :back-to="BACK_TO"
    :back-label="t('integrations.sites.record.back')"
    :loading="site.isLoading.value"
    :error="site.error.value"
    @retry="site.refetch()"
  >
    <SharedForbiddenState v-if="forbidden" :description="t('integrations.errors.forbidden')" />
    <IntegrationSiteDetails v-else-if="record" :key="record.id" :site="record" :can-manage="can('integrations.manage')" @deleted="navigateTo(BACK_TO, { replace: true })" />
  </SharedRecordPage>
</template>
