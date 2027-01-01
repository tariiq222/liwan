<script setup lang="ts">
import type { IntegrationSite } from '@liwan/contracts'
import { useIntegrationConnections } from '@/composables/useIntegrationConnections'
import { useIntegrationProviders } from '@/composables/useIntegrationProviders'
import { integrationProviderLabel } from '@/utils/integrationLabels'
import { humanCheckConnections, type IntegrationSiteDraft } from '@/utils/integrationSites'

// The settings of a website, shared by its create panel and its page: name, addresses, the account that checks its
// visitors and the two limits. The draft belongs to the caller; `errors` holds ready messages by contract field name.
// `current` is the account the site already names, listed even when it is no longer connected; one without a name of its
// own shows its public key.
const props = defineProps<{ errors: Record<string, string>; idPrefix: string; current?: IntegrationSite['human_check_connection']; disabled?: boolean }>()
const draft = defineModel<IntegrationSiteDraft>({ required: true })
const { t, te } = useI18n()
const NONE = 0

const connections = useIntegrationConnections(() => !props.disabled)
const providers = useIntegrationProviders(() => !props.disabled)
const usable = computed(() => humanCheckConnections(connections.data.value?.items ?? [], providers.data.value?.items ?? []))
const options = computed(() => {
  const items = usable.value.map(item => ({ value: item.id, label: item.label || integrationProviderLabel(item.provider, t, te) }))
  if (props.current && !items.some(item => item.value === props.current!.id)) items.push({ value: props.current.id, label: props.current.label || props.current.site_key })
  return [{ value: NONE, label: t('integrations.sites.form.noConnection') }, ...items]
})
const noAccount = computed(() => !props.disabled && !!connections.data.value && !!providers.data.value && !usable.value.length)
const connection = computed({
  get: () => draft.value.connectionId ?? NONE,
  set: (value: number) => { draft.value = { ...draft.value, connectionId: value === NONE ? null : value } },
})
const field = (name: 'name' | 'originsText' | 'visitorLimit' | 'rateLimit') => computed({
  get: () => draft.value[name],
  set: (value: string | number) => { draft.value = { ...draft.value, [name]: String(value) } },
})
const name = field('name')
const origins = field('originsText')
const visitorLimit = field('visitorLimit')
const rateLimit = field('rateLimit')
</script>

<template>
  <div class="grid gap-4">
    <UFormField :label="t('integrations.sites.form.name')" :description="t('integrations.sites.form.nameHint')" name="name" required :error="errors.name">
      <UInput :id="`${idPrefix}-name`" v-model="name" class="w-full" :disabled="disabled" data-testid="integration-site-name" />
    </UFormField>
    <UFormField :label="t('integrations.sites.form.origins')" :description="t('integrations.sites.form.originsHint')" name="allowed_origins" required :error="errors.allowed_origins">
      <UTextarea :id="`${idPrefix}-allowed_origins`" v-model="origins" dir="ltr" :rows="3" placeholder="https://www.example.com" class="w-full" :disabled="disabled" data-testid="integration-site-origins" />
    </UFormField>
    <UFormField :label="t('integrations.sites.form.connection')" :description="t('integrations.sites.form.connectionHint')" name="human_check_connection_id" :error="errors.human_check_connection_id">
      <USelect :id="`${idPrefix}-human_check_connection_id`" v-model="connection" :items="options" class="w-full" :disabled="disabled" data-testid="integration-site-connection" />
    </UFormField>
    <UButton v-if="noAccount" to="/settings/integrations#providers" color="neutral" variant="link" icon="i-lucide-plug-zap" class="justify-self-start px-0" :label="t('integrations.sites.form.connect')" />
    <UFormField :label="t('integrations.sites.form.visitorLimit')" :description="t('integrations.sites.form.visitorLimitHint')" name="visitor_limit_per_minute" required :error="errors.visitor_limit_per_minute">
      <UInput :id="`${idPrefix}-visitor_limit_per_minute`" v-model="visitorLimit" type="number" inputmode="numeric" min="1" max="60" dir="ltr" class="w-full" :disabled="disabled" data-testid="integration-site-visitor-limit" />
    </UFormField>
    <UFormField :label="t('integrations.sites.form.rateLimit')" :description="t('integrations.sites.form.rateLimitHint')" name="rate_limit_per_minute" required :error="errors.rate_limit_per_minute">
      <UInput :id="`${idPrefix}-rate_limit_per_minute`" v-model="rateLimit" type="number" inputmode="numeric" min="1" max="600" dir="ltr" class="w-full" :disabled="disabled" data-testid="integration-site-rate" />
    </UFormField>
  </div>
</template>
