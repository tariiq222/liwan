<script setup lang="ts">
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import IntegrationKeyDetails from '@/components/settings/IntegrationKeyDetails.vue'
import { ApiError } from '@/composables/useApi'
import { useIntegrationKeys } from '@/composables/useIntegrationKeys'

// One integration key as a page of its own. Reading needs integrations.read; every action needs integrations.manage.
// The list answer already carries every key of the company, so the page finds its key there.
const BACK_TO = '/settings/integrations'
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const forbidden = computed(() => !can('integrations.read'))
const keys = useIntegrationKeys(() => !forbidden.value)
const record = computed(() => keys.data.value?.items.find(item => item.id === id.value))
const pageError = computed(() => keys.error.value ?? (!forbidden.value && !keys.isLoading.value && !record.value ? new ApiError(404, 'not_found', t('integrations.keys.record.notFound')) : null))
const tags = computed<PageHeaderTag[]>(() => (record.value
  ? [statusTag({ tone: record.value.active ? 'success' : 'neutral', label: t(record.value.active ? 'integrations.keys.active' : 'integrations.keys.inactive') }, 'integration-key-state-tag'), { label: t(`integrations.keys.kind.${record.value.kind}`), kind: 'category' }]
  : []))
</script>

<template>
  <SharedRecordPage
    :keep-content="!!record"
    :title="record?.name ?? ''"
    :tags="tags"
    :back-to="BACK_TO"
    :back-label="t('integrations.keys.record.back')"
    :loading="keys.isLoading.value"
    :error="pageError"
    @retry="keys.refetch()"
  >
    <SharedForbiddenState v-if="forbidden" :description="t('integrations.errors.forbidden')" />
    <IntegrationKeyDetails v-else-if="record" :key-record="record" :can-manage="can('integrations.manage')" @deleted="navigateTo(BACK_TO, { replace: true })" />
  </SharedRecordPage>
</template>
