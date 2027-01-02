<script setup lang="ts">
import type { IntegrationSite } from '@liwan/contracts'
import { useIntegrationSiteComponents, useIntegrationSites } from '@/composables/useIntegrationSites'
import { useIntegrationSitesAccess } from '@/composables/useIntegrationSitesAccess'
import { integrationSiteKeyPrefixLabel, siteLabel } from '@/utils/integrationSites'

// The websites card of /settings/integrations: every connected website of the company, its addresses and what it can
// do. A website opens its own page; the create panel opens over this page.
const { t, te } = useI18n()
const { canManage } = useIntegrationSitesAccess()
const { data, isLoading, error, refetch } = useIntegrationSites()
const definitions = useIntegrationSiteComponents()
const items = computed(() => data.value?.items ?? [])

function abilities(site: IntegrationSite) {
  const labels = site.components.filter(component => component.enabled).map((component) => {
    const definition = definitions.data.value?.items.find(item => item.key === component.key)
    return definition ? siteLabel(definition.label, t, te) : component.key
  })
  return labels.length ? labels.join(t('integrations.separator')) : t('integrations.sites.noComponents')
}
</script>

<template>
  <SharedRecordSection id="sites" variant="list" class="liwan-settings-anchor" :title="t('integrations.sites.title')" :description="t('integrations.sites.hint')">
    <template v-if="canManage" #actions>
      <UButton to="/settings/integrations/sites/new" color="primary" icon="i-lucide-plus" :label="t('integrations.sites.new')" data-testid="integration-site-new" />
    </template>
    <SharedPageState empty-icon="i-lucide-globe" :loading="isLoading" :error="error" :empty="items.length === 0" :empty-text="t('integrations.sites.empty')" :empty-description="t('integrations.sites.emptyHint')" @retry="refetch()">
      <ul class="divide-y divide-default" data-testid="integration-sites">
        <li v-for="site in items" :key="site.id" class="flex min-w-0 flex-col gap-2 px-(--liwan-card-pad-dense) py-3 text-start" :data-testid="`integration-site-${site.id}`">
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <NuxtLink :to="`/settings/integrations/sites/${site.id}`" class="font-medium text-highlighted hover:underline" :data-testid="`integration-site-open-${site.id}`">{{ site.name }}</NuxtLink>
            <SharedStatusBadge size="sm" :tone="site.active ? 'success' : 'neutral'" :label="t(site.active ? 'integrations.sites.active' : 'integrations.sites.inactive')" />
            <code class="text-sm text-muted" dir="ltr">{{ integrationSiteKeyPrefixLabel(site.key.prefix) }}</code>
          </div>
          <p class="text-sm text-default">{{ abilities(site) }}</p>
          <p class="break-all text-sm text-muted" dir="ltr">{{ site.key.allowed_origins.join(', ') }}</p>
        </li>
      </ul>
    </SharedPageState>
  </SharedRecordSection>
</template>
