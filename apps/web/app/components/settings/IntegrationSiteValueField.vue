<script setup lang="ts">
import type { IntegrationSiteField } from '@liwan/contracts'
import { useIntegrationSiteOptions } from '@/composables/useIntegrationSites'
import { siteFieldHint, siteLabel, type IntegrationSiteValue } from '@/utils/integrationSites'

// One field of a component, or one column of a row, drawn by its declared type. A record or selection field asks the
// server for its options under `path` (`field` or `field.column`). `known` names what is already saved, so a reader
// who may not list the options still reads it.
const props = defineProps<{
  componentKey: string
  path: string
  field: Pick<IntegrationSiteField, 'name' | 'type' | 'label' | 'required'>
  known?: readonly { id: number; name: string }[]
  error?: string
  disabled?: boolean
}>()
const model = defineModel<IntegrationSiteValue | number[]>({ required: true })
const { t, te } = useI18n()

const picks = computed(() => ['selection', 'relation', 'relations'].includes(props.field.type))
const options = useIntegrationSiteOptions(() => props.componentKey, () => (picks.value ? props.path : null), () => !props.disabled)
const items = computed(() => {
  const listed = options.data.value?.items ?? []
  const saved = (props.known ?? []).filter(item => !listed.some(option => option.id === item.id))
  return [...listed, ...saved].map(option => ({ value: option.id, label: option.name }))
})
const label = computed(() => siteLabel(props.field.label, t, te))
const hint = computed(() => siteFieldHint(props.componentKey, props.path, t, te))
const testId = computed(() => `integration-site-value-${props.path}`)
</script>

<template>
  <UFormField :label="label" :description="hint" :name="path" :required="field.required" :error="error">
    <USwitch v-if="field.type === 'boolean'" :model-value="model === true" :aria-label="label" :disabled="disabled" :data-testid="testId" @update:model-value="model = $event" />
    <USelect v-else-if="field.type === 'relations'" multiple :model-value="(model as number[])" :items="items" :loading="options.isLoading.value" :placeholder="t('integrations.sites.components.choose')" class="w-full" :disabled="disabled" :data-testid="testId" @update:model-value="model = $event as number[]" />
    <USelect v-else-if="picks" :model-value="(model as string | number | null) ?? undefined" :items="items" :loading="options.isLoading.value" :placeholder="t('integrations.sites.components.choose')" class="w-full" :disabled="disabled" :data-testid="testId" @update:model-value="model = $event as string | number" />
    <UInput v-else :model-value="String(model ?? '')" :type="field.type === 'integer' ? 'number' : 'text'" class="w-full" :disabled="disabled" :data-testid="testId" @update:model-value="model = String($event)" />
    <UAlert v-if="options.error.value && !options.data.value" role="alert" color="error" variant="subtle" class="mt-2" :title="t('integrations.sites.components.optionsFailed')">
      <template #actions>
        <UButton color="neutral" variant="outline" size="sm" :label="t('app.retry')" :data-testid="`integration-site-options-retry-${path}`" @click="options.refetch()" />
      </template>
    </UAlert>
  </UFormField>
</template>
