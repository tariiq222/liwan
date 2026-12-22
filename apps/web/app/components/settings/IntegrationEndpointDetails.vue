<script setup lang="ts">
import type { IntegrationEndpoint, IntegrationEndpointWithSecret, IntegrationEventType } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import { useDeleteIntegrationEndpoint, useRotateIntegrationEndpoint, useUpdateIntegrationEndpoint } from '@/composables/useIntegrationEndpoints'
import { ENDPOINT_STATE_TONE, endpointDraftChanged, endpointServerField, endpointUpdateBodyFor, integrationEventTypeLabel } from '@/utils/integrationEndpoints'
import { integrationErrorText } from '@/utils/integrationLabels'
import IntegrationEndpointEventTypes from './IntegrationEndpointEventTypes.vue'
import IntegrationKeyValueReveal from './IntegrationKeyValueReveal.vue'

// The body of an endpoint's page: its state with the actions on it (switch off or on, rotate the secret, delete), the
// reason an endpoint was switched off by itself, and the name, address and event types that change in place. A rotated
// secret shows once, from this component's state only. Every answer replaces the cached endpoint, so the page always
// shows what the server holds. Its delivery log is the card the page draws below.
const FORM_FIELDS: ReadonlySet<string> = new Set(['name', 'url', 'event_types'])
const props = defineProps<{ endpoint: IntegrationEndpoint; eventTypes: readonly IntegrationEventType[]; canManage: boolean }>()
const emit = defineEmits<{ deleted: [] }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const update = useUpdateIntegrationEndpoint()
const rotate = useRotateIntegrationEndpoint()
const remove = useDeleteIntegrationEndpoint()
const idBase = useId()

const working = computed(() => update.isPending.value || rotate.isPending.value || remove.isPending.value)
const locked = computed(() => !hydrated.value || !props.canManage || working.value)
const failure = ref('')
const fieldErrors = ref<Record<string, string>>({})
const confirming = ref<'rotate' | 'delete' | null>(null)
const revealed = ref<IntegrationEndpointWithSecret | null>(null)

const draft = reactive({ name: props.endpoint.name, url: props.endpoint.url, eventTypes: [...props.endpoint.event_types] })
const resetDraft = (saved: IntegrationEndpoint) => {
  draft.name = saved.name
  draft.url = saved.url
  draft.eventTypes = [...saved.event_types]
}
const checked = computed(() => endpointUpdateBodyFor(props.endpoint, draft))
const dirty = computed(() => endpointDraftChanged(props.endpoint, draft))
onBeforeUnmount(() => { revealed.value = null })

const fieldId = (field: string) => `${idBase}-${field}`
const stateLabel = computed(() => t(`integrations.endpoints.state.${props.endpoint.state}`))

async function run(task: () => Promise<void>) {
  if (locked.value) return
  failure.value = ''
  fieldErrors.value = {}
  try { await task() } catch (error) {
    const field = error instanceof ApiError ? endpointServerField(error.field) : null
    const text = integrationErrorText(error, t)
    if (field && FORM_FIELDS.has(field)) fieldErrors.value = { [field]: text }
    else failure.value = text
  }
}

const save = () => run(async () => {
  const result = checked.value
  if ('errors' in result) {
    fieldErrors.value = Object.fromEntries(Object.entries(result.errors).map(([field, key]) => [field, t(`integrations.endpoints.errors.${key}`)]))
    return
  }
  resetDraft(await update.mutateAsync({ id: props.endpoint.id, body: result.body }))
  toast.add({ title: t('integrations.endpoints.record.saved'), color: 'success' })
})
const setActive = (active: boolean) => run(async () => {
  await update.mutateAsync({ id: props.endpoint.id, body: { active } })
  toast.add({ title: t(active ? 'integrations.endpoints.record.enabled' : 'integrations.endpoints.record.disabled'), color: 'success' })
})
const rotateSecret = () => run(async () => {
  try {
    revealed.value = await rotate.mutateAsync(props.endpoint.id)
    rotate.reset()
  } finally {
    confirming.value = null
  }
})
const deleteEndpoint = () => run(async () => {
  try {
    await remove.mutateAsync(props.endpoint.id)
  } finally {
    confirming.value = null
  }
  // The record is gone: a draft of its fields is nothing to ask about on the way out.
  resetDraft(props.endpoint)
  await nextTick()
  emit('deleted')
})
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="integration-endpoint-record">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedRecordSection id="status" variant="panel" :title="t('integrations.endpoints.record.status')">
      <div class="grid gap-3 text-start">
        <div class="flex flex-wrap items-center gap-3">
          <SharedStatusBadge :tone="ENDPOINT_STATE_TONE[endpoint.state]" :label="stateLabel" data-testid="integration-endpoint-state" />
        </div>
        <UAlert v-if="endpoint.state === 'disabled_failing'" role="status" color="error" variant="subtle" icon="i-lucide-triangle-alert" :title="t('integrations.endpoints.record.failingTitle')" :description="t('integrations.endpoints.record.failingDescription', { at: endpoint.disabled_at ? formatDateTime(endpoint.disabled_at) : '' })" data-testid="integration-endpoint-failing" />
        <p v-else-if="endpoint.state === 'disabled'" class="text-sm text-muted" data-testid="integration-endpoint-disabled-note">{{ t('integrations.endpoints.record.disabledDescription') }}</p>
        <dl class="grid gap-2 text-sm sm:grid-cols-[max-content_1fr] sm:gap-x-6">
          <dt class="text-muted">{{ t('integrations.endpoints.record.failures') }}</dt>
          <dd data-testid="integration-endpoint-failures">{{ endpoint.consecutive_failures }}</dd>
          <dt class="text-muted">{{ t('integrations.endpoints.record.lastSuccess') }}</dt>
          <dd>{{ endpoint.last_success_at ? formatDateTime(endpoint.last_success_at) : t('integrations.endpoints.neverSucceeded') }}</dd>
          <template v-if="endpoint.disabled_at">
            <dt class="text-muted">{{ t('integrations.endpoints.record.disabledAt') }}</dt>
            <dd>{{ formatDateTime(endpoint.disabled_at) }}</dd>
          </template>
        </dl>
        <div v-if="canManage" class="flex flex-wrap gap-2">
          <UButton v-if="endpoint.state === 'active'" color="neutral" variant="outline" icon="i-lucide-circle-pause" :disabled="locked" :label="t('integrations.endpoints.record.disable')" data-testid="integration-endpoint-disable" @click="setActive(false)" />
          <UButton v-else color="neutral" variant="outline" icon="i-lucide-circle-play" :disabled="locked" :label="t('integrations.endpoints.record.enable')" data-testid="integration-endpoint-enable" @click="setActive(true)" />
          <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :disabled="locked || confirming !== null" :label="t('integrations.endpoints.record.rotate')" data-testid="integration-endpoint-rotate" @click="confirming = 'rotate'" />
          <UButton color="error" variant="outline" icon="i-lucide-trash-2" :disabled="locked || confirming !== null" :label="t('integrations.endpoints.record.delete')" data-testid="integration-endpoint-delete" @click="confirming = 'delete'" />
        </div>
        <SharedInlineConfirm
          v-if="confirming === 'rotate'"
          color="warning"
          :title="t('integrations.endpoints.record.confirmRotateTitle')"
          :description="t('integrations.endpoints.record.confirmRotateDescription')"
          :confirm-label="t('integrations.endpoints.record.confirmRotate')"
          :pending="rotate.isPending.value"
          @confirm="rotateSecret"
          @cancel="confirming = null"
        />
        <SharedInlineConfirm
          v-if="confirming === 'delete'"
          :title="t('integrations.endpoints.record.confirmDeleteTitle')"
          :description="t('integrations.endpoints.record.confirmDeleteDescription')"
          :confirm-label="t('integrations.endpoints.record.confirmDelete')"
          :pending="remove.isPending.value"
          @confirm="deleteEndpoint"
          @cancel="confirming = null"
        />
        <IntegrationKeyValueReveal v-if="revealed" :value="revealed.secret" :title="t('integrations.endpoints.reveal.rotatedTitle', { name: revealed.endpoint.name })" :warning="t('integrations.endpoints.reveal.rotatedWarning')" @done="revealed = null" />
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-endpoint-error" />
      </div>
    </SharedRecordSection>

    <SharedRecordSection id="settings" variant="panel" :title="t('integrations.endpoints.record.settings')" :description="canManage ? t('integrations.endpoints.record.settingsHint') : undefined">
      <div class="grid gap-4 text-start">
        <template v-if="canManage">
          <UFormField :label="t('integrations.endpoints.form.name')" name="name" :error="fieldErrors.name">
            <UInput :id="fieldId('name')" v-model="draft.name" class="w-full" :disabled="locked" data-testid="integration-endpoint-name" />
          </UFormField>
          <UFormField :label="t('integrations.endpoints.form.url')" :description="t('integrations.endpoints.form.urlHint')" name="url" :error="fieldErrors.url">
            <UInput :id="fieldId('url')" v-model="draft.url" type="url" dir="ltr" class="w-full" :disabled="locked" data-testid="integration-endpoint-url" />
          </UFormField>
          <UFormField :label="t('integrations.endpoints.form.events')" name="event_types" :error="fieldErrors.event_types">
            <IntegrationEndpointEventTypes v-model="draft.eventTypes" :items="eventTypes" :disabled="locked" />
          </UFormField>
          <div class="flex justify-end">
            <UButton color="primary" :disabled="locked || !dirty" :loading="update.isPending.value" :label="t('integrations.endpoints.record.save')" data-testid="integration-endpoint-save" @click="save" />
          </div>
        </template>
        <template v-else>
          <SharedSettingRow :label="t('integrations.endpoints.form.url')"><bdi class="break-all text-sm text-highlighted" dir="ltr">{{ endpoint.url }}</bdi></SharedSettingRow>
          <SharedSettingRow :label="t('integrations.endpoints.form.events')"><span class="text-sm text-highlighted">{{ endpoint.event_types.map(type => integrationEventTypeLabel(type, t, te)).join(t('integrations.separator')) }}</span></SharedSettingRow>
        </template>
      </div>
    </SharedRecordSection>
  </div>
</template>
