<script setup lang="ts">
import type { CrmIntake, IntegrationKey, IntegrationKeyScopeOption, IntegrationKeyWithValue } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import IntegrationKeyValueReveal from '@/components/settings/IntegrationKeyValueReveal.vue'
import { useCreateIntegrationKey, useIntegrationKeys, useIntegrationKeyScopes, useRotateIntegrationKey, useUpdateIntegrationKey } from '@/composables/useIntegrationKeys'
import { CRM_INTAKE_MODEL, CRM_INTAKE_SCOPE } from '@/utils/crmIntake'
import { integrationErrorText } from '@/utils/integrationLabels'
import { createBodyFor, integrationKeyPrefixLabel } from '@/utils/integrationKeys'

// The keys of one intake: the integration keys bound to it, a form that makes one (secret for a server intake,
// publishable with its origins for a web form), and switch off or on and rotate on each. A new value shows once, from
// this component's state only. The keys routes belong to the integrations settings: reading needs integrations.read,
// changing needs integrations.manage. Everything else about a key (its limit, delete) is on the key's own page.
const props = defineProps<{ intake: CrmIntake }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const toast = useToast()
const canRead = computed(() => can('integrations.read'))
const canManage = computed(() => can('integrations.manage'))
const keys = useIntegrationKeys(canRead)
const scopes = useIntegrationKeyScopes(canManage)
const create = useCreateIntegrationKey()
const update = useUpdateIntegrationKey()
const rotate = useRotateIntegrationKey()
const idBase = useId()

const publishable = computed(() => props.intake.mode === 'web_form')
const mine = computed(() => (keys.data.value?.items ?? []).filter(key => key.bound_record?.model === CRM_INTAKE_MODEL && key.bound_record.id === props.intake.id))
const scope = computed<IntegrationKeyScopeOption | null>(() => scopes.data.value?.items.find(option => option.key === CRM_INTAKE_SCOPE) ?? null)
const working = computed(() => !hydrated.value || create.isPending.value || update.isPending.value || rotate.isPending.value)

const name = ref(props.intake.name)
const originsText = ref('')
const fieldErrors = ref<Record<string, string>>({})
const failure = ref('')
const revealed = ref<IntegrationKeyWithValue | null>(null)
const confirmingRotate = ref<number | null>(null)
onBeforeUnmount(() => { revealed.value = null })

const fieldId = (field: string) => `${idBase}-${field}`

async function run(task: () => Promise<void>) {
  if (working.value) return
  failure.value = ''
  fieldErrors.value = {}
  try { await task() } catch (error) { failure.value = integrationErrorText(error, t) }
}

const makeKey = () => run(async () => {
  const option = scope.value
  if (!option) return
  const checked = createBodyFor(
    { name: name.value, kind: publishable.value ? 'publishable' : 'secret', scopes: [CRM_INTAKE_SCOPE], boundRecordId: props.intake.id, customerId: null, rateLimit: '60', originsText: originsText.value },
    [option],
  )
  if ('errors' in checked) {
    fieldErrors.value = Object.fromEntries(Object.entries(checked.errors).map(([field, key]) => [field, t(`integrations.keys.errors.${key}`)]))
    return
  }
  revealed.value = await create.mutateAsync(checked.body)
  create.reset()
  originsText.value = ''
})
const setActive = (key: IntegrationKey, active: boolean) => run(async () => {
  await update.mutateAsync({ id: key.id, body: { active } })
  toast.add({ title: t(active ? 'integrations.keys.record.enabled' : 'integrations.keys.record.disabled'), color: 'success' })
})
const rotateKey = (key: IntegrationKey) => run(async () => {
  try {
    revealed.value = await rotate.mutateAsync(key.id)
    rotate.reset()
  } finally {
    confirmingRotate.value = null
  }
})
</script>

<template>
  <SharedRecordSection id="keys" variant="panel" :title="t('crm.settings.intakes.keys.title')" :description="t(publishable ? 'crm.settings.intakes.keys.hintPublishable' : 'crm.settings.intakes.keys.hintSecret')" data-testid="crm-intake-keys">
    <SharedForbiddenState v-if="!canRead" :description="t('crm.settings.intakes.keys.forbidden')" />
    <div v-else class="grid gap-4 text-start">
      <IntegrationKeyValueReveal v-if="revealed" :value="revealed.value" :title="t('integrations.keys.reveal.createdTitle', { name: revealed.key.name })" @done="revealed = null" />
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="crm-intake-key-error" />
      <SharedPageState empty-icon="i-lucide-key-round" :loading="keys.isLoading.value" :error="keys.data.value ? null : keys.error.value" :empty="mine.length === 0" :empty-text="t('crm.settings.intakes.keys.empty')" :empty-description="t('crm.settings.intakes.keys.emptyHint')" @retry="keys.refetch()">
        <ul class="divide-y divide-default" data-testid="crm-intake-key-list">
          <li v-for="key in mine" :key="key.id" class="grid gap-2 py-3" :data-testid="`crm-intake-key-${key.id}`">
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <NuxtLink :to="`/settings/integrations/keys/${key.id}`" class="font-medium text-highlighted hover:underline">{{ key.name }}</NuxtLink>
              <SharedStatusBadge size="sm" :tone="key.active ? 'success' : 'neutral'" :label="t(key.active ? 'integrations.keys.active' : 'integrations.keys.inactive')" />
              <code class="text-sm text-muted" dir="ltr">{{ integrationKeyPrefixLabel(key) }}</code>
            </div>
            <p v-if="key.allowed_origins" class="break-all text-sm text-muted" dir="ltr">{{ key.allowed_origins.join(', ') }}</p>
            <p class="text-sm text-muted">{{ key.last_used_at ? t('integrations.keys.lastUsed', { when: formatDateTime(key.last_used_at) }) : t('integrations.keys.neverUsed') }}</p>
            <div v-if="canManage" class="flex flex-wrap gap-2">
              <UButton v-if="key.active" color="neutral" variant="outline" size="sm" icon="i-lucide-circle-pause" :disabled="working" :label="t('integrations.keys.record.disable')" :data-testid="`crm-intake-key-disable-${key.id}`" @click="setActive(key, false)" />
              <UButton v-else color="neutral" variant="outline" size="sm" icon="i-lucide-circle-play" :disabled="working" :label="t('integrations.keys.record.enable')" :data-testid="`crm-intake-key-enable-${key.id}`" @click="setActive(key, true)" />
              <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-refresh-cw" :disabled="working || confirmingRotate !== null" :label="t('integrations.keys.record.rotate')" :data-testid="`crm-intake-key-rotate-${key.id}`" @click="confirmingRotate = key.id" />
            </div>
            <SharedInlineConfirm
              v-if="confirmingRotate === key.id"
              color="warning"
              :title="t('integrations.keys.record.confirmRotateTitle')"
              :description="t('integrations.keys.record.confirmRotateDescription')"
              :confirm-label="t('integrations.keys.record.confirmRotate')"
              :pending="rotate.isPending.value"
              @confirm="rotateKey(key)"
              @cancel="confirmingRotate = null"
            />
          </li>
        </ul>
      </SharedPageState>
      <form v-if="canManage" class="grid gap-3 border-t border-default pt-4" novalidate data-testid="crm-intake-key-form" @submit.prevent="makeKey">
        <p class="text-sm font-medium text-highlighted">{{ t('crm.settings.intakes.keys.new') }}</p>
        <p v-if="scopes.data.value && !scope" class="text-sm text-muted" data-testid="crm-intake-key-no-scope">{{ t('crm.settings.intakes.keys.noScope') }}</p>
        <template v-else>
          <UFormField :label="t('integrations.keys.form.name')" :description="t('integrations.keys.form.nameHint')" name="name" required :error="fieldErrors.name">
            <UInput :id="fieldId('name')" v-model="name" class="w-full" :disabled="working" data-testid="crm-intake-key-name" />
          </UFormField>
          <UFormField v-if="publishable" :label="t('integrations.keys.form.origins')" :description="t('integrations.keys.form.originsHint')" name="allowed_origins" required :error="fieldErrors.allowed_origins">
            <UTextarea :id="fieldId('origins')" v-model="originsText" dir="ltr" :rows="3" placeholder="https://www.example.com" class="w-full" :disabled="working" data-testid="crm-intake-key-origins" />
          </UFormField>
          <div class="flex justify-end">
            <UButton type="submit" color="primary" :disabled="working || !scope || !intake.active" :loading="create.isPending.value" :label="t('crm.settings.intakes.keys.create')" data-testid="crm-intake-key-submit" />
          </div>
        </template>
      </form>
    </div>
  </SharedRecordSection>
</template>
