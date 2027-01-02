<script setup lang="ts">
import type { CrmIntake } from '@liwan/contracts'
import { useIntegrationSites } from '@/composables/useIntegrationSites'
import { useIntegrationSitesAccess } from '@/composables/useIntegrationSitesAccess'
import { CRM_INTAKE_LEAD_PATH, crmIntakeSiteForms, crmIntakeSnippet } from '@/utils/crmIntake'

// The copyable HTML and script of one website form that sends to this intake: a form with the Turnstile widget (the
// website's public site key) that posts JSON to this company's lead route with the website's key. The key itself is
// shown once, on the website's page. Nothing shows while no website form sends here.
const props = defineProps<{ intake: CrmIntake }>()
const { t } = useI18n()
const { canRead } = useIntegrationSitesAccess()
const hydrated = useHydrated()
const toast = useToast()
const clipboard = useClipboard({ copiedDuring: 2000 })
const sites = useIntegrationSites(canRead)
const forms = computed(() => crmIntakeSiteForms(sites.data.value?.items ?? [], props.intake.id).filter(item => item.stopped === null))
const formKey = (form: { siteId: number; formName: string }) => `${form.siteId}:${form.formName}`
const chosen = ref<string | null>(null)
const form = computed(() => forms.value.find(item => formKey(item) === chosen.value) ?? forms.value[0] ?? null)
const formItems = computed(() => forms.value.map(item => ({ value: formKey(item), label: `${item.siteName} · ${item.formName}` })))
// The company's own host is known in the browser only: the server render shows a placeholder host, which the first client render replaces.
const origin = ref('https://your-host.example')
onMounted(() => { origin.value = window.location.origin })

const snippet = computed(() => crmIntakeSnippet({
  origin: origin.value,
  siteKey: form.value?.turnstileSiteKey ?? null,
  formName: form.value?.formName ?? 'default',
  labels: {
    name: t('crm.settings.intakes.snippet.name'),
    email: t('crm.settings.intakes.snippet.email'),
    phone: t('crm.settings.intakes.snippet.phone'),
    message: t('crm.settings.intakes.snippet.message'),
    submit: t('crm.settings.intakes.snippet.submit'),
    sent: t('crm.settings.intakes.snippet.sent'),
    failed: t('crm.settings.intakes.snippet.failed'),
  },
}))

async function copy() {
  await clipboard.copy(snippet.value)
  toast.add({ title: t('crm.settings.intakes.snippet.copied'), color: 'success' })
}
</script>

<template>
  <SharedRecordSection v-if="form" id="snippet" variant="panel" :title="t('crm.settings.intakes.snippet.title')" :description="t('crm.settings.intakes.snippet.hint')" data-testid="crm-intake-snippet">
    <div class="grid gap-3 text-start">
      <UFormField v-if="forms.length > 1" :label="t('crm.settings.intakes.snippet.chooseForm')" name="site-form">
        <USelect :model-value="formKey(form)" :items="formItems" :disabled="!hydrated" class="w-full" data-testid="crm-intake-snippet-form" @update:model-value="value => { chosen = String(value) }" />
      </UFormField>
      <UAlert v-if="!form.turnstileSiteKey" role="status" color="warning" variant="subtle" icon="i-lucide-shield-alert" :title="t('crm.settings.intakes.snippet.noSiteKey')" :description="t('crm.settings.intakes.snippet.noSiteKeyHint')" data-testid="crm-intake-snippet-no-site-key">
        <template #actions>
          <UButton :to="`/settings/integrations/sites/${form.siteId}`" color="neutral" variant="outline" icon="i-lucide-plug-zap" :label="t('crm.settings.intakes.sites.open')" />
        </template>
      </UAlert>
      <p class="text-sm text-muted">{{ t('crm.settings.intakes.snippet.endpoint') }} <code dir="ltr">POST {{ origin }}{{ CRM_INTAKE_LEAD_PATH }}</code></p>
      <pre class="max-h-96 overflow-auto rounded-inner bg-elevated p-3 text-sm" dir="ltr" tabindex="0" :aria-label="t('crm.settings.intakes.snippet.title')" data-testid="crm-intake-snippet-code"><code>{{ snippet }}</code></pre>
      <div class="flex justify-end">
        <UButton color="neutral" variant="outline" icon="i-lucide-copy" :disabled="!hydrated" :label="t('crm.settings.intakes.snippet.copy')" data-testid="crm-intake-snippet-copy" @click="copy" />
      </div>
    </div>
  </SharedRecordSection>
</template>
