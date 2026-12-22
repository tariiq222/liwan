<script setup lang="ts">
import type { IntegrationEndpoint } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { useIntegrationEndpoints } from '@/composables/useIntegrationEndpoints'
import { ENDPOINT_STATE_TONE, integrationEventTypeLabel } from '@/utils/integrationEndpoints'

// The endpoints card of /settings/integrations: every address the company's events are sent to, with its state and how
// its last attempts went. An endpoint opens its own page (edit, switch off, rotate the secret, delete, its delivery
// log); the create panel opens over this page. A holder of integrations.read only sees the list, a holder of
// integrations.manage also gets the button that makes an endpoint.
const { t, te } = useI18n()
const { can } = useAccess()
const { data, isLoading, error, refetch } = useIntegrationEndpoints()
const items = computed(() => data.value?.items ?? [])

const events = (endpoint: IntegrationEndpoint) => endpoint.event_types.map(type => integrationEventTypeLabel(type, t, te)).join(t('integrations.separator'))
const lastSuccess = (endpoint: IntegrationEndpoint) => (endpoint.last_success_at
  ? t('integrations.endpoints.lastSuccess', { at: formatDateTime(endpoint.last_success_at) })
  : t('integrations.endpoints.neverSucceeded'))
</script>

<template>
  <SharedRecordSection id="endpoints" variant="list" class="liwan-settings-anchor" :title="t('integrations.endpoints.title')" :description="t('integrations.endpoints.hint')">
    <template v-if="can('integrations.manage')" #actions>
      <UButton to="/settings/integrations/endpoints/new" color="primary" icon="i-lucide-plus" :label="t('integrations.endpoints.new')" data-testid="integration-endpoint-new" />
    </template>
    <SharedPageState empty-icon="i-lucide-webhook" :loading="isLoading" :error="error" :empty="items.length === 0" :empty-text="t('integrations.endpoints.empty')" :empty-description="t('integrations.endpoints.emptyHint')" @retry="refetch()">
      <ul class="divide-y divide-default" data-testid="integration-endpoints">
        <li v-for="endpoint in items" :key="endpoint.id" class="flex min-w-0 flex-col gap-2 px-(--liwan-card-pad-dense) py-3 text-start" :data-testid="`integration-endpoint-${endpoint.id}`">
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <NuxtLink :to="`/settings/integrations/endpoints/${endpoint.id}`" class="font-medium text-highlighted hover:underline" :data-testid="`integration-endpoint-open-${endpoint.id}`">{{ endpoint.name }}</NuxtLink>
            <SharedStatusBadge size="sm" :tone="ENDPOINT_STATE_TONE[endpoint.state]" :label="t(`integrations.endpoints.state.${endpoint.state}`)" :data-testid="`integration-endpoint-state-${endpoint.id}`" />
          </div>
          <p class="break-all text-sm text-muted" dir="ltr">{{ endpoint.url }}</p>
          <p class="text-sm text-default">{{ events(endpoint) }}</p>
          <p v-if="endpoint.state === 'disabled_failing'" class="text-sm text-error" :data-testid="`integration-endpoint-failing-${endpoint.id}`">{{ t('integrations.endpoints.failingShort') }}</p>
          <p class="text-sm text-muted">
            {{ t('integrations.endpoints.failures', { count: endpoint.consecutive_failures }) }}
            · {{ lastSuccess(endpoint) }}
          </p>
        </li>
      </ul>
    </SharedPageState>
  </SharedRecordSection>
</template>
