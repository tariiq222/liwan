<script setup lang="ts">
import IntegrationConnectionsCard from '@/components/settings/IntegrationConnectionsCard.vue'
import IntegrationDeliveriesCard from '@/components/settings/IntegrationDeliveriesCard.vue'
import IntegrationEndpointsCard from '@/components/settings/IntegrationEndpointsCard.vue'
import IntegrationKeysCard from '@/components/settings/IntegrationKeysCard.vue'
import IntegrationProvidersCard from '@/components/settings/IntegrationProvidersCard.vue'
import IntegrationSitesCard from '@/components/settings/IntegrationSitesCard.vue'
import { oauthReasonKey } from '@/utils/integrationLabels'

// The integrations & payments domain (integrations routes): websites, connected accounts, API keys and providers
// sit on the developers tab; webhook endpoints and delivery logs sit on the settings tab. A connection's own page and the create
// panels remain nested children; the create panel opens over the cards below.
const DEVELOPERS_HASHES = new Set(['sites', 'connections', 'keys', 'providers'])
const SETTINGS_HASHES = new Set(['endpoints', 'deliveries'])

const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const { t } = useI18n()
const { can } = useAccess()
const { parts, shows } = useSettingsPage('integrations')
const { title, description, icon, hasPage, pageTarget, buildTabs } = useSettingsDomain('integrations')
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isRecordPage = computed(() => /^\/settings\/integrations\/(?:connections|communications)(?:\/|$)|^\/settings\/integrations\/(?:sites|keys|endpoints)\/(?!new(?:\/|$))/.test(normalizedPath.value))

const hasDevelopersTab = computed(() => shows('sites') || shows('connections') || shows('keys') || shows('providers'))
const hasSettingsTab = computed(() => shows('endpoints') || shows('deliveries'))
const hashPart = computed(() => (hydrated.value ? (route.hash ?? '').replace(/^#/, '') : ''))
const isSettingsTab = computed(() => {
  if (!hasSettingsTab.value) return false
  if (!hasDevelopersTab.value) return true
  if (SETTINGS_HASHES.has(hashPart.value)) return true
  if (DEVELOPERS_HASHES.has(hashPart.value)) return false
  return route.query?.tab === 'settings'
})
const domainTabs = computed(() => buildTabs([
  {
    id: 'payments',
    labelKey: 'settings.domains.integrations.tabs.payments',
    to: pageTarget('payments') ?? '/settings/apps/payments',
    visible: hasPage('payments'),
    active: false,
  },
  {
    id: 'developers',
    labelKey: 'settings.domains.integrations.tabs.developers',
    to: '/settings/integrations',
    visible: hasPage('integrations') && hasDevelopersTab.value,
    active: !isSettingsTab.value,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.integrations.tabs.settings',
    to: { path: '/settings/integrations', query: { tab: 'settings' } },
    visible: hasPage('integrations') && hasSettingsTab.value,
    active: isSettingsTab.value,
  },
]))

// The provider's OAuth callback returns here with `result=connected` or `error=<reason>`. The page reads it once,
// shows it, and clears it from the address so a refresh does not repeat the notice.
const notice = ref<{ kind: 'connected' } | { kind: 'error'; reason: string } | null>(readNotice())
function readNotice() {
  const { result, error } = route.query ?? {}
  if (typeof error === 'string' && error) return { kind: 'error' as const, reason: error }
  return result === 'connected' ? { kind: 'connected' as const } : null
}
onMounted(() => {
  if (!notice.value) return
  const { result: _result, error: _error, provider: _provider, ...rest } = route.query
  void router.replace({ path: route.path, query: rest, hash: route.hash })
})
</script>

<template>
  <NuxtPage v-if="isRecordPage" />
  <template v-else>
    <SharedSettingsPage>
      <SharedPageHeader :title="title" :description="description" :icon="icon" />
      <SharedForbiddenState v-if="!parts.length" :description="t('settings.forbidden')" />
      <template v-else>
        <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="t('settings.domains.integrations.title')" />
        <UAlert v-if="notice?.kind === 'connected'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('integrations.oauth.connected')" data-testid="integration-oauth-connected" />
        <UAlert v-else-if="notice?.kind === 'error'" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('integrations.oauth.failedTitle')" :description="t(oauthReasonKey(notice.reason))" data-testid="integration-oauth-failed" />
        <div v-if="hasDevelopersTab" v-show="!isSettingsTab" class="grid gap-(--liwan-gap-section)" data-testid="integrations-tab-developers">
          <IntegrationSitesCard v-if="shows('sites')" />
          <IntegrationConnectionsCard v-if="shows('connections')" />
          <IntegrationKeysCard v-if="shows('keys')" />
          <IntegrationProvidersCard v-if="shows('providers')" />
        </div>
        <div v-if="hasSettingsTab" v-show="isSettingsTab" class="grid gap-(--liwan-gap-section)" data-testid="integrations-tab-settings">
          <IntegrationEndpointsCard v-if="shows('endpoints')" />
          <IntegrationDeliveriesCard v-if="shows('deliveries')" :can-redeliver="can('integrations.manage')" />
        </div>
      </template>
    </SharedSettingsPage>
    <NuxtPage />
  </template>
</template>
