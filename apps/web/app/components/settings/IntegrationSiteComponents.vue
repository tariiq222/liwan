<script setup lang="ts">
import type { IntegrationSite, IntegrationSiteComponentDefinition } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useIntegrationSiteComponents, useIntegrationSiteWriting, useSetIntegrationSiteComponent } from '@/composables/useIntegrationSites'
import { componentDraftOf, componentErrorText, componentUpdateBodyFor, isStaleSite, SITE_CONNECTION_FIELD, siteLabel, type IntegrationSiteComponentDraft } from '@/utils/integrationSites'
import IntegrationSiteComponentFields from './IntegrationSiteComponentFields.vue'

// What a website can do: one block per component the installed applications offer, with its switch, its fields and its
// own save. A component the viewer may not manage in its application is read only. A refusal about the human check
// account belongs to the site's settings, so it is handed to the page, which also holds the drafts: `site` is the record
// they were made from, and its revision is the one a save sends.
const props = defineProps<{ site: IntegrationSite; canManage: boolean }>()
const emit = defineEmits<{ saved: [site: IntegrationSite]; connectionRefused: [message: string]; conflict: [] }>()
/** Only what differs from the site, by component key. */
const drafts = defineModel<Record<string, IntegrationSiteComponentDraft>>('drafts', { default: () => ({}) })
const { t, te } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const definitions = useIntegrationSiteComponents()
const save = useSetIntegrationSiteComponent()
const writing = useIntegrationSiteWriting()
const items = computed(() => definitions.data.value?.items ?? [])

const errors = ref<Record<string, Record<string, string>>>({})
const failures = ref<Record<string, string>>({})

const stored = (key: string) => props.site.components.find(item => item.key === key)
const savedDraftOf = (definition: IntegrationSiteComponentDefinition) => componentDraftOf(definition, stored(definition.key))
const draftOf = (definition: IntegrationSiteComponentDefinition) => drafts.value[definition.key] ?? savedDraftOf(definition)
const locked = (definition: IntegrationSiteComponentDefinition) => !hydrated.value || !props.canManage || !definition.can_manage || writing.value

function forget(key: string) {
  const { [key]: _gone, ...rest } = drafts.value
  drafts.value = rest
}

function edit(definition: IntegrationSiteComponentDefinition, change: Partial<IntegrationSiteComponentDraft>) {
  const draft = { ...draftOf(definition), ...change }
  if (JSON.stringify(draft) === JSON.stringify(savedDraftOf(definition))) forget(definition.key)
  else drafts.value = { ...drafts.value, [definition.key]: draft }
}

async function submit(definition: IntegrationSiteComponentDefinition) {
  if (locked(definition)) return
  const key = definition.key
  failures.value = { ...failures.value, [key]: '' }
  errors.value = { ...errors.value, [key]: {} }
  const checked = componentUpdateBodyFor(props.site, definition, draftOf(definition))
  if ('errors' in checked) {
    const found = Object.fromEntries(Object.entries(checked.errors).map(([field, code]) => [field, t(`integrations.sites.errors.${code}`)]))
    errors.value = { ...errors.value, [key]: found }
    if (found[SITE_CONNECTION_FIELD]) emit('connectionRefused', found[SITE_CONNECTION_FIELD])
    return
  }
  try {
    const saved = await save.mutateAsync({ id: props.site.id, component: key, body: checked.body })
    forget(key)
    emit('saved', saved)
    toast.add({ title: t('integrations.sites.components.saved'), color: 'success' })
  } catch (error) {
    const text = componentErrorText(error, t)
    if (isStaleSite(error)) emit('conflict')
    else if (error instanceof ApiError && error.field === SITE_CONNECTION_FIELD) {
      emit('connectionRefused', text)
    } else if (error instanceof ApiError && error.field?.startsWith('values.')) {
      errors.value = { ...errors.value, [key]: { [error.field.split('.')[1]!]: text } }
    } else failures.value = { ...failures.value, [key]: text }
  }
}
</script>

<template>
  <SharedRecordSection id="components" variant="panel" :title="t('integrations.sites.components.title')" :description="t('integrations.sites.components.hint')">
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
