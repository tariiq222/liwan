<script setup lang="ts">
import type { IntegrationKey } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { useIntegrationKeys } from '@/composables/useIntegrationKeys'
import { integrationKeyPrefixLabel, integrationKeyRelativeTime, integrationKeyScopeLabel } from '@/utils/integrationKeys'

// The keys card of /settings/integrations: every integration key of the company with what it may do. A key opens its
// own page (edit, switch off, rotate, delete); the create panel opens over this page. A holder of integrations.read
// only sees the list, a holder of integrations.manage also gets the button that makes a key.
const { t, te, locale } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const { data, isLoading, error, refetch } = useIntegrationKeys()
const items = computed(() => data.value?.items ?? [])
// The relative time depends on the clock, so the first (server) render shows the plain date and the client improves it.
const now = computed(() => (hydrated.value ? Date.now() : 0))

const lastUsed = (key: IntegrationKey) => {
  if (!key.last_used_at) return t('integrations.keys.neverUsed')
  const when = hydrated.value ? integrationKeyRelativeTime(key.last_used_at, now.value, locale.value) : formatDateTime(key.last_used_at)
  return t('integrations.keys.lastUsed', { when })
}
const scopes = (key: IntegrationKey) => key.scopes.map(scope => integrationKeyScopeLabel(scope, t, te)).join(t('integrations.separator'))
</script>

<template>
  <SharedRecordSection id="keys" variant="list" class="liwan-settings-anchor" :title="t('integrations.keys.title')" :description="t('integrations.keys.hint')">
    <template v-if="can('integrations.manage')" #actions>
      <UButton to="/settings/integrations/keys/new" color="primary" icon="i-lucide-plus" :label="t('integrations.keys.new')" data-testid="integration-key-new" />
    </template>
    <SharedPageState empty-icon="i-lucide-key-round" :loading="isLoading" :error="error" :empty="items.length === 0" :empty-text="t('integrations.keys.empty')" :empty-description="t('integrations.keys.emptyHint')" @retry="refetch()">
      <ul class="divide-y divide-default" data-testid="integration-keys">
        <li v-for="key in items" :key="key.id" class="flex min-w-0 flex-col gap-2 px-(--liwan-card-pad-dense) py-3 text-start" :data-testid="`integration-key-${key.id}`">
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <NuxtLink :to="`/settings/integrations/keys/${key.id}`" class="font-medium text-highlighted hover:underline" :data-testid="`integration-key-open-${key.id}`">{{ key.name }}</NuxtLink>
            <SharedStatusBadge size="sm" tone="neutral" :label="t(`integrations.keys.kind.${key.kind}`)" />
            <SharedStatusBadge size="sm" :tone="key.active ? 'success' : 'neutral'" :label="t(key.active ? 'integrations.keys.active' : 'integrations.keys.inactive')" :data-testid="`integration-key-active-${key.id}`" />
            <code class="text-sm text-muted" dir="ltr">{{ integrationKeyPrefixLabel(key) }}</code>
          </div>
          <p class="text-sm text-default">{{ scopes(key) }}</p>
          <p v-if="key.bound_record" class="text-sm text-muted">{{ t('integrations.keys.boundTo', { id: key.bound_record.id, model: key.bound_record.model }) }}</p>
          <p v-if="key.customer" class="text-sm text-muted" :data-testid="`integration-key-customer-${key.id}`">{{ t('integrations.keys.form.customer') }}: <bdi>{{ key.customer.name ?? key.customer.id }}</bdi></p>
          <p v-if="key.allowed_origins" class="break-all text-sm text-muted" dir="ltr">{{ key.allowed_origins.join(', ') }}</p>
          <p class="text-sm text-muted">
            {{ t('integrations.keys.rateLimit', { count: key.rate_limit_per_minute }) }}
            · {{ lastUsed(key) }}
            · {{ key.rotated_at ? t('integrations.keys.rotatedAt', { at: formatDateTime(key.rotated_at) }) : t('integrations.keys.createdAt', { at: formatDateTime(key.created_at) }) }}
          </p>
        </li>
      </ul>
    </SharedPageState>
  </SharedRecordSection>
</template>
