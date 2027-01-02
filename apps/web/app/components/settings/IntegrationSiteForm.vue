<script setup lang="ts">
import type { IntegrationSite, IntegrationSiteWithValue } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useCreateIntegrationSite } from '@/composables/useIntegrationSites'
import { integrationErrorText } from '@/utils/integrationLabels'
import { serverFieldFor } from '@/utils/integrationKeys'
import { siteCreateBodyFor, siteDraftOf } from '@/utils/integrationSites'
import IntegrationKeyValueReveal from './IntegrationKeyValueReveal.vue'
import IntegrationSiteSettingsFields from './IntegrationSiteSettingsFields.vue'

// The form of the create panel of a website. The same rules as the server run first (the contract's own schema); a
// server 422 names its field and shows beside it. After the create the key value shows once, from this component's
// state only, and is gone when the panel closes.
const FORM_FIELDS: ReadonlySet<string> = new Set(['name', 'allowed_origins', 'human_check_connection_id', 'visitor_limit_per_minute', 'rate_limit_per_minute'])
defineProps<{ backTo: string }>()
const emit = defineEmits<{ done: [site: IntegrationSite] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const create = useCreateIntegrationSite()
const idBase = useId()

const draft = ref(siteDraftOf())
const fieldErrors = ref<Record<string, string>>({})
const failure = ref('')
const created = ref<IntegrationSiteWithValue | null>(null)
const busy = computed(() => !hydrated.value || create.isPending.value)
const dirty = computed(() => created.value === null && Boolean(draft.value.name.trim() || draft.value.originsText.trim()))
onBeforeUnmount(() => { created.value = null })

async function focusField(field: string) {
  await nextTick()
  document.getElementById(`${idBase}-${field}`)?.focus()
}

async function submit() {
  if (busy.value) return
  failure.value = ''
  fieldErrors.value = {}
  const checked = siteCreateBodyFor(draft.value)
  if ('errors' in checked) {
    fieldErrors.value = Object.fromEntries(Object.entries(checked.errors).map(([field, key]) => [field, t(`integrations.sites.errors.${key}`)]))
    await focusField(Object.keys(checked.errors)[0] ?? 'name')
    return
  }
  try {
    created.value = await create.mutateAsync(checked.body)
    create.reset()
  } catch (error) {
    const field = error instanceof ApiError ? serverFieldFor(error.field) : null
    const text = integrationErrorText(error, t)
    if (field && FORM_FIELDS.has(field)) {
      fieldErrors.value = { [field]: text }
      await focusField(field)
    } else failure.value = text
  }
}
</script>

<template>
  <div v-if="created" class="grid gap-4" data-testid="integration-site-created">
    <IntegrationKeyValueReveal :value="created.value" :title="t('integrations.sites.reveal.createdTitle', { name: created.site.name })" :warning="t('integrations.sites.reveal.warning')" @done="emit('done', created.site)" />
  </div>
  <UForm v-else :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="integration-site-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedFormSection panel :title="t('integrations.sites.form.details')">
      <IntegrationSiteSettingsFields v-model="draft" :errors="fieldErrors" :id-prefix="idBase" :disabled="busy" />
    </SharedFormSection>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-site-form-error" />
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton :to="backTo" color="neutral" variant="outline" :disabled="create.isPending.value" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="busy" :loading="create.isPending.value" :label="t('integrations.sites.form.submit')" data-testid="integration-site-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
