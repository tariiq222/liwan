<script setup lang="ts">
import { useIntegrationSiteOptions } from '@/composables/useIntegrationSites'

// Says once per field or column that its options did not load, with a new try. It reads the same cached request as the
// selects of that field, so a try that works fills them all.
const props = defineProps<{ componentKey: string; path: string; name: string; disabled?: boolean }>()
const { t } = useI18n()
const options = useIntegrationSiteOptions(() => props.componentKey, () => props.path, () => !props.disabled)
</script>

<template>
  <UAlert v-if="options.error.value && !options.data.value" role="alert" color="error" variant="subtle" :title="t('integrations.sites.components.optionsFailed', { name })">
    <template #actions>
      <UButton color="neutral" variant="outline" size="sm" :loading="options.isFetching.value" :label="t('app.retry')" :data-testid="`integration-site-options-retry-${path}`" @click="options.refetch()" />
    </template>
  </UAlert>
</template>
