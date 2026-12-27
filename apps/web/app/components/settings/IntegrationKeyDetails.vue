<script setup lang="ts">
import type { IntegrationKey, IntegrationKeyWithValue } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { useDeleteIntegrationKey, useRotateIntegrationKey, useUpdateIntegrationKey } from '@/composables/useIntegrationKeys'
import { ApiError } from '@/composables/useApi'
import { integrationErrorText } from '@/utils/integrationLabels'
import { integrationKeyPrefixLabel, integrationKeyScopeLabel, serverFieldFor, updateBodyFor } from '@/utils/integrationKeys'
import IntegrationKeyValueReveal from './IntegrationKeyValueReveal.vue'

// The body of a key's page: its state with the actions on it (switch off or on, rotate, delete), what it may do (fixed at
// create, so read only) and the name, rate limit and origins that change in place. A rotated value shows once, from this
// component's state only. Every answer replaces the cached key, so the page always shows what the server holds.
const props = defineProps<{ keyRecord: IntegrationKey; canManage: boolean }>()
const emit = defineEmits<{ deleted: [] }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const update = useUpdateIntegrationKey()
const rotate = useRotateIntegrationKey()
const remove = useDeleteIntegrationKey()
const idBase = useId()

const working = computed(() => update.isPending.value || rotate.isPending.value || remove.isPending.value)
const locked = computed(() => !hydrated.value || !props.canManage || working.value)
const failure = ref('')
const fieldErrors = ref<Record<string, string>>({})
const confirming = ref<'rotate' | 'delete' | null>(null)
const revealed = ref<IntegrationKeyWithValue | null>(null)

const publishable = computed(() => props.keyRecord.kind === 'publishable')
const draft = reactive({ name: props.keyRecord.name, rateLimit: String(props.keyRecord.rate_limit_per_minute), originsText: (props.keyRecord.allowed_origins ?? []).join('\n') })
const checked = computed(() => updateBodyFor(props.keyRecord, draft))
// A draft with a refusable value stays savable, so the save shows what is wrong with it.
const changed = computed(() => 'errors' in checked.value || Object.keys(checked.value.body).length > 0)
const dirty = computed(() => draft.name !== props.keyRecord.name || draft.rateLimit !== String(props.keyRecord.rate_limit_per_minute) || (publishable.value && draft.originsText.trim() !== (props.keyRecord.allowed_origins ?? []).join('\n')))
onBeforeUnmount(() => { revealed.value = null })

const fieldId = (field: string) => `${idBase}-${field}`

async function run(task: () => Promise<void>) {
  if (locked.value) return
  failure.value = ''
  fieldErrors.value = {}
  try { await task() } catch (error) {
    const field = error instanceof ApiError ? serverFieldFor(error.field) : null
    const text = integrationErrorText(error, t)
    if (field && ['name', 'rate_limit_per_minute', 'allowed_origins'].includes(field)) fieldErrors.value = { [field]: text }
    else failure.value = text
  }
}

const save = () => run(async () => {
  const result = checked.value
  if ('errors' in result) {
    fieldErrors.value = Object.fromEntries(Object.entries(result.errors).map(([field, key]) => [field, t(`integrations.keys.errors.${key}`)]))
    return
  }
  const saved = await update.mutateAsync({ id: props.keyRecord.id, body: result.body })
  draft.name = saved.name
  draft.rateLimit = String(saved.rate_limit_per_minute)
  draft.originsText = (saved.allowed_origins ?? []).join('\n')
  toast.add({ title: t('integrations.keys.record.saved'), color: 'success' })
})
const setActive = (active: boolean) => run(async () => {
  await update.mutateAsync({ id: props.keyRecord.id, body: { active } })
  toast.add({ title: t(active ? 'integrations.keys.record.enabled' : 'integrations.keys.record.disabled'), color: 'success' })
})
const rotateKey = () => run(async () => {
  try {
    revealed.value = await rotate.mutateAsync(props.keyRecord.id)
    rotate.reset()
  } finally {
    confirming.value = null
  }
})
const deleteKey = () => run(async () => {
  try {
    await remove.mutateAsync(props.keyRecord.id)
  } finally {
    confirming.value = null
  }
  // The record is gone: a draft of its name or limit is nothing to ask about on the way out.
  draft.name = props.keyRecord.name
  draft.rateLimit = String(props.keyRecord.rate_limit_per_minute)
  draft.originsText = (props.keyRecord.allowed_origins ?? []).join('\n')
  await nextTick()
  emit('deleted')
})
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="integration-key-record">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedRecordSection id="status" variant="panel" :title="t('integrations.keys.record.status')">
      <div class="grid gap-3 text-start">
        <div class="flex flex-wrap items-center gap-3">
          <SharedStatusBadge :tone="keyRecord.active ? 'success' : 'neutral'" :label="t(keyRecord.active ? 'integrations.keys.active' : 'integrations.keys.inactive')" data-testid="integration-key-state" />
          <code class="text-sm text-muted" dir="ltr">{{ integrationKeyPrefixLabel(keyRecord) }}</code>
        </div>
        <div v-if="canManage" class="flex flex-wrap gap-2">
          <UButton v-if="keyRecord.active" color="neutral" variant="outline" icon="i-lucide-circle-pause" :disabled="locked" :label="t('integrations.keys.record.disable')" data-testid="integration-key-disable" @click="setActive(false)" />
          <UButton v-else color="neutral" variant="outline" icon="i-lucide-circle-play" :disabled="locked" :label="t('integrations.keys.record.enable')" data-testid="integration-key-enable" @click="setActive(true)" />
          <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :disabled="locked || confirming !== null" :label="t('integrations.keys.record.rotate')" data-testid="integration-key-rotate" @click="confirming = 'rotate'" />
          <UButton color="error" variant="outline" icon="i-lucide-trash-2" :disabled="locked || confirming !== null" :label="t('integrations.keys.record.delete')" data-testid="integration-key-delete" @click="confirming = 'delete'" />
        </div>
        <SharedInlineConfirm
          v-if="confirming === 'rotate'"
          color="warning"
          :title="t('integrations.keys.record.confirmRotateTitle')"
          :description="t('integrations.keys.record.confirmRotateDescription')"
          :confirm-label="t('integrations.keys.record.confirmRotate')"
          :pending="rotate.isPending.value"
          @confirm="rotateKey"
          @cancel="confirming = null"
        />
        <SharedInlineConfirm
          v-if="confirming === 'delete'"
          :title="t('integrations.keys.record.confirmDeleteTitle')"
          :description="t('integrations.keys.record.confirmDeleteDescription')"
          :confirm-label="t('integrations.keys.record.confirmDelete')"
          :pending="remove.isPending.value"
          @confirm="deleteKey"
          @cancel="confirming = null"
        />
        <IntegrationKeyValueReveal v-if="revealed" :value="revealed.value" :title="t('integrations.keys.reveal.rotatedTitle', { name: revealed.key.name })" @done="revealed = null" />
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-key-error" />
      </div>
    </SharedRecordSection>

    <SharedRecordSection id="access" variant="panel" :title="t('integrations.keys.record.access')" :description="t('integrations.keys.record.accessHint')">
      <div class="grid gap-4 text-start">
        <SharedSettingRow :label="t('integrations.keys.form.kind')"><span class="text-sm text-highlighted">{{ t(`integrations.keys.kind.${keyRecord.kind}`) }}</span></SharedSettingRow>
        <SharedSettingRow :label="t('integrations.keys.form.scopes')"><span class="text-sm text-highlighted">{{ keyRecord.scopes.map(scope => integrationKeyScopeLabel(scope, t, te)).join(t('integrations.separator')) }}</span></SharedSettingRow>
        <SharedSettingRow v-if="keyRecord.bound_record" :label="t('integrations.keys.form.bound')"><span class="text-sm text-highlighted">{{ t('integrations.keys.boundTo', { id: keyRecord.bound_record.id, model: keyRecord.bound_record.model }) }}</span></SharedSettingRow>
        <SharedSettingRow v-if="keyRecord.customer" :label="t('integrations.keys.form.customer')"><bdi class="text-sm text-highlighted" data-testid="integration-key-customer">{{ keyRecord.customer.name ?? keyRecord.customer.id }}</bdi></SharedSettingRow>
        <SharedSettingRow :label="t('integrations.keys.record.created')"><span class="text-sm text-highlighted">{{ formatDateTime(keyRecord.created_at) }}</span></SharedSettingRow>
        <SharedSettingRow :label="t('integrations.keys.record.lastUsed')"><span class="text-sm text-highlighted">{{ keyRecord.last_used_at ? formatDateTime(keyRecord.last_used_at) : t('integrations.keys.neverUsed') }}</span></SharedSettingRow>
        <SharedSettingRow v-if="keyRecord.rotated_at" :label="t('integrations.keys.record.rotated')"><span class="text-sm text-highlighted">{{ formatDateTime(keyRecord.rotated_at) }}</span></SharedSettingRow>
      </div>
    </SharedRecordSection>

    <SharedRecordSection id="settings" variant="panel" :title="t('integrations.keys.record.settings')" :description="canManage ? t('integrations.keys.record.settingsHint') : undefined">
      <div class="grid gap-4 text-start">
        <UFormField :label="t('integrations.keys.form.name')" name="name" :error="fieldErrors.name">
          <UInput :id="fieldId('name')" v-model="draft.name" class="w-full" :disabled="locked" data-testid="integration-key-name" />
        </UFormField>
        <UFormField :label="t('integrations.keys.form.rateLimit')" :description="t('integrations.keys.form.rateLimitHint')" name="rate_limit_per_minute" :error="fieldErrors.rate_limit_per_minute">
          <UInput :id="fieldId('rate')" v-model="draft.rateLimit" type="number" inputmode="numeric" min="1" max="600" dir="ltr" class="w-full" :disabled="locked" data-testid="integration-key-rate" />
        </UFormField>
        <UFormField v-if="publishable" :label="t('integrations.keys.form.origins')" :description="t('integrations.keys.form.originsHint')" name="allowed_origins" :error="fieldErrors.allowed_origins">
          <UTextarea :id="fieldId('origins')" v-model="draft.originsText" dir="ltr" :rows="3" class="w-full" :disabled="locked" data-testid="integration-key-origins" />
        </UFormField>
        <div v-if="canManage" class="flex justify-end">
          <UButton color="primary" :disabled="locked || !changed" :loading="update.isPending.value" :label="t('integrations.keys.record.save')" data-testid="integration-key-save" @click="save" />
        </div>
      </div>
    </SharedRecordSection>
  </div>
</template>
