<script setup lang="ts">
import type { CrmIntake } from '@liwan/contracts'
import { CRM_INTAKE_LEAD_PATH, CRM_INTAKE_TURNSTILE_CONNECT, crmIntakeSnippet } from '@/utils/crmIntake'

// The copyable HTML and script of a web-form intake: a form with the Turnstile widget (the intake's public site key)
// that posts JSON to this company's lead route with the publishable key. The key itself is shown once, when it is made.
const props = defineProps<{ intake: CrmIntake }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const clipboard = useClipboard({ copiedDuring: 2000 })
// The company's own host is known in the browser only: the server render shows a placeholder host, which the first client render replaces.
const origin = ref('https://your-host.example')
onMounted(() => { origin.value = window.location.origin })

const snippet = computed(() => crmIntakeSnippet({
  origin: origin.value,
  siteKey: props.intake.turnstile_site_key,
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
  <SharedRecordSection id="snippet" variant="panel" :title="t('crm.settings.intakes.snippet.title')" :description="t('crm.settings.intakes.snippet.hint')" data-testid="crm-intake-snippet">
    <div class="grid gap-3 text-start">
      <UAlert v-if="!intake.turnstile_site_key" role="status" color="warning" variant="subtle" icon="i-lucide-shield-alert" :title="t('crm.settings.intakes.snippet.noSiteKey')" :description="t('crm.settings.intakes.snippet.noSiteKeyHint')" data-testid="crm-intake-snippet-no-site-key">
        <template #actions>
          <UButton :to="CRM_INTAKE_TURNSTILE_CONNECT" color="neutral" variant="outline" icon="i-lucide-plug-zap" :label="t('crm.settings.intakes.form.connectTurnstile')" />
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
