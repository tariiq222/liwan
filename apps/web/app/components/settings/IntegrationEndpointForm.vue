<script setup lang="ts">
import type { IntegrationEndpointWithSecret, IntegrationEventType } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useCreateIntegrationEndpoint } from '@/composables/useIntegrationEndpoints'
import { endpointCreateBodyFor, endpointServerField } from '@/utils/integrationEndpoints'
import { integrationErrorText } from '@/utils/integrationLabels'
import IntegrationEndpointEventTypes from './IntegrationEndpointEventTypes.vue'
import IntegrationKeyValueReveal from './IntegrationKeyValueReveal.vue'

// The form of the create panel: a name, the https address that receives the events and the event types it subscribes
// to. The same rules as the server run first (the contract's own schema); a server 422 names its field (the address
// rules are the server's) and shows beside it. After the create the secret shows once, from this component's state only,
// and is gone when the panel closes.
const FORM_FIELDS: ReadonlySet<string> = new Set(['name', 'url', 'event_types'])
defineProps<{ eventTypes: readonly IntegrationEventType[]; backTo: string }>()
const emit = defineEmits<{ done: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const create = useCreateIntegrationEndpoint()
const idBase = useId()

const name = ref('')
const url = ref('')
const chosen = ref<string[]>([])
const fieldErrors = ref<Record<string, string>>({})
const failure = ref('')
const created = ref<IntegrationEndpointWithSecret | null>(null)

const busy = computed(() => !hydrated.value || create.isPending.value)
const dirty = computed(() => created.value === null && Boolean(name.value.trim() || url.value.trim() || chosen.value.length))
// The secret is held here only: it is cleared when the form closes, and the mutation's own copy is dropped at once.
onBeforeUnmount(() => { created.value = null })

const fieldId = (field: string) => `${idBase}-${field}`
async function focusField(field: string) {
  await nextTick()
  document.getElementById(fieldId(field))?.focus()
}

async function submit() {
  if (busy.value) return
  failure.value = ''
  fieldErrors.value = {}
  const checked = endpointCreateBodyFor({ name: name.value, url: url.value, eventTypes: chosen.value })
  if ('errors' in checked) {
    fieldErrors.value = Object.fromEntries(Object.entries(checked.errors).map(([field, key]) => [field, t(`integrations.endpoints.errors.${key}`)]))
    await focusField(Object.keys(checked.errors)[0] ?? 'name')
    return
  }
  try {
    created.value = await create.mutateAsync(checked.body)
    create.reset()
  } catch (error) {
    const field = error instanceof ApiError ? endpointServerField(error.field) : null
    const text = integrationErrorText(error, t)
    if (field && FORM_FIELDS.has(field)) {
      fieldErrors.value = { [field]: text }
      await focusField(field)
    } else failure.value = text
  }
}
</script>

<template>
  <div v-if="created" class="grid gap-4" data-testid="integration-endpoint-created">
    <IntegrationKeyValueReveal :value="created.secret" :title="t('integrations.endpoints.reveal.createdTitle', { name: created.endpoint.name })" :warning="t('integrations.endpoints.reveal.warning')" @done="emit('done')" />
  </div>
  <UForm v-else :state="{ name, url }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="integration-endpoint-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedFormSection panel :title="t('integrations.endpoints.form.details')">
      <div class="grid gap-4">
        <UFormField :label="t('integrations.endpoints.form.name')" :description="t('integrations.endpoints.form.nameHint')" name="name" required :error="fieldErrors.name">
          <UInput :id="fieldId('name')" v-model="name" class="w-full" required :disabled="busy" data-testid="integration-endpoint-name" />
        </UFormField>
        <UFormField :label="t('integrations.endpoints.form.url')" :description="t('integrations.endpoints.form.urlHint')" name="url" required :error="fieldErrors.url">
          <UInput :id="fieldId('url')" v-model="url" type="url" dir="ltr" placeholder="https://example.com/liwan-events" class="w-full" required :disabled="busy" data-testid="integration-endpoint-url" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('integrations.endpoints.form.events')" :description="t('integrations.endpoints.form.eventsHint')">
      <UFormField name="event_types" required :error="fieldErrors.event_types">
        <IntegrationEndpointEventTypes v-model="chosen" :items="eventTypes" :disabled="busy" />
      </UFormField>
    </SharedFormSection>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-endpoint-form-error" />
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton :to="backTo" color="neutral" variant="outline" :disabled="create.isPending.value" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="busy || !eventTypes.length" :loading="create.isPending.value" :label="t('integrations.endpoints.form.submit')" data-testid="integration-endpoint-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
