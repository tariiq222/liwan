<script setup lang="ts">
import type { IntegrationSite, IntegrationSiteComponentDefinition } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useIntegrationSiteComponents, useSetIntegrationSiteComponent } from '@/composables/useIntegrationSites'
import { integrationErrorText } from '@/utils/integrationLabels'
import { componentDraftOf, componentUpdateBodyFor, componentWrites, siteLabel, type IntegrationSiteComponentDraft } from '@/utils/integrationSites'
import IntegrationSiteComponentFields from './IntegrationSiteComponentFields.vue'

// What a website can do: one block per component the installed applications offer, with its switch, its fields and its
// own save. A component the viewer may not manage in its application is read only. A refusal about the human check
// account belongs to the site's settings, so it is handed to the page.
const props = defineProps<{ site: IntegrationSite; canManage: boolean }>()
const emit = defineEmits<{ connectionRefused: [message: string]; conflict: [] }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const definitions = useIntegrationSiteComponents()
const save = useSetIntegrationSiteComponent()
const items = computed(() => definitions.data.value?.items ?? [])

// Only what the user touched is held; everything else is read from the site, so an answer shows at once.
const drafts = ref<Record<string, IntegrationSiteComponentDraft>>({})
const errors = ref<Record<string, Record<string, string>>>({})
const failures = ref<Record<string, string>>({})

const stored = (key: string) => props.site.components.find(item => item.key === key)
const draftOf = (definition: IntegrationSiteComponentDefinition) => drafts.value[definition.key] ?? componentDraftOf(definition, stored(definition.key))
const locked = (definition: IntegrationSiteComponentDefinition) => !hydrated.value || !props.canManage || !definition.can_manage || save.isPending.value
const dirty = computed(() => items.value.some((definition) => {
  const draft = drafts.value[definition.key]
  return !!draft && JSON.stringify(draft) !== JSON.stringify(componentDraftOf(definition, stored(definition.key)))
}))

function edit(definition: IntegrationSiteComponentDefinition, change: Partial<IntegrationSiteComponentDraft>) {
  drafts.value = { ...drafts.value, [definition.key]: { ...draftOf(definition), ...change } }
}

function forget(key: string) {
  const { [key]: _gone, ...rest } = drafts.value
  drafts.value = rest
}

async function submit(definition: IntegrationSiteComponentDefinition) {
  if (locked(definition)) return
  const key = definition.key
  failures.value = { ...failures.value, [key]: '' }
  errors.value = { ...errors.value, [key]: {} }
  const checked = componentUpdateBodyFor(props.site, definition, draftOf(definition))
  if ('errors' in checked) {
    errors.value = { ...errors.value, [key]: Object.fromEntries(Object.entries(checked.errors).map(([field, code]) => [field, t(`integrations.sites.errors.${code}`)])) }
    return
  }
  try {
    await save.mutateAsync({ id: props.site.id, component: key, body: checked.body })
    forget(key)
    toast.add({ title: t('integrations.sites.components.saved'), color: 'success' })
  } catch (error) {
    const text = integrationErrorText(error, t)
    if (error instanceof ApiError && error.status === 409) {
      forget(key)
      emit('conflict')
    } else if (error instanceof ApiError && error.field === 'human_check_connection_id') {
      emit('connectionRefused', text)
    } else if (error instanceof ApiError && error.field?.startsWith('values.')) {
      errors.value = { ...errors.value, [key]: { [error.field.split('.')[1]!]: text } }
    } else failures.value = { ...failures.value, [key]: text }
  }
}
</script>

<template>
  <SharedRecordSection id="components" variant="panel" :title="t('integrations.sites.components.title')" :description="t('integrations.sites.components.hint')">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedPageState empty-icon="i-lucide-blocks" :loading="definitions.isLoading.value" :error="definitions.error.value" :empty="items.length === 0" :empty-text="t('integrations.sites.components.empty')" @retry="definitions.refetch()">
      <div class="grid gap-4 text-start">
        <SharedSubCard v-for="definition in items" :key="definition.key" :data-testid="`integration-site-component-${definition.key}`">
          <div class="grid gap-4">
            <SharedSettingRow :label="siteLabel(definition.label, t, te)" :disabled-reason="definition.can_manage ? undefined : t('integrations.sites.components.locked')">
              <USwitch
                :model-value="draftOf(definition).enabled"
                :aria-label="`${t('integrations.sites.components.enable')}: ${siteLabel(definition.label, t, te)}`"
                :disabled="locked(definition)"
                :data-testid="`integration-site-component-switch-${definition.key}`"
                :data-writes="componentWrites(definition) || undefined"
                @update:model-value="edit(definition, { enabled: $event })"
              />
            </SharedSettingRow>
            <IntegrationSiteComponentFields
              v-if="draftOf(definition).enabled && definition.fields.length"
              :component-key="definition.key"
              :fields="definition.fields"
              :saved="stored(definition.key)?.values"
              :errors="errors[definition.key]"
              :disabled="locked(definition)"
              :model-value="draftOf(definition).values"
              @update:model-value="edit(definition, { values: $event })"
            />
            <UAlert v-if="failures[definition.key]" role="alert" color="error" variant="subtle" :title="failures[definition.key]" />
            <div v-if="canManage && definition.can_manage" class="flex justify-end">
              <UButton color="primary" :disabled="locked(definition)" :loading="save.isPending.value" :label="t('integrations.sites.components.save')" :data-testid="`integration-site-component-save-${definition.key}`" @click="submit(definition)" />
            </div>
          </div>
        </SharedSubCard>
      </div>
    </SharedPageState>
  </SharedRecordSection>
</template>
