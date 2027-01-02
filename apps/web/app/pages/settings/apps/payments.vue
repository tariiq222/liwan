<script setup lang="ts">
import BuyLinksCard from '@/components/payments/BuyLinksCard.vue'
import OrderSettingsCard from '@/components/payments/OrderSettingsCard.vue'
import ProviderCard from '@/components/payments/ProviderCard.vue'
import { usePaymentProviders } from '@/composables/usePaymentProviders'
import { usePaymentSettings } from '@/composables/usePaymentSettings'

// The payments of the tenant: its payment gateways (each one is its own merchant account, connected here with its own
// keys) and the settings of the online orders customers pay. Paired with Integrations under the `integrations` domain
// via shared domain metadata, with zero cross-app imports (R3). The online-order list and record render alone as sub-pages.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { parts, shows } = useSettingsPage('payments')
const { domain, title, description, icon, hasPage, buildTabs } = useSettingsDomain('integrations')

const integrationsParts = computed(() =>
  domain.value?.entries.find(entry => entry.page.id === 'integrations')?.parts.map(part => part.id) ?? [],
)
const hasDevelopersTab = computed(() =>
  ['connections', 'keys', 'providers'].some(id => integrationsParts.value.includes(id)),
)
const hasSettingsTab = computed(() =>
  ['endpoints', 'deliveries'].some(id => integrationsParts.value.includes(id)),
)
const domainTabs = computed(() => buildTabs([
  {
    id: 'payments',
    labelKey: 'settings.domains.integrations.tabs.payments',
    to: '/settings/apps/payments',
    visible: hasPage('payments'),
    active: true,
  },
  {
    id: 'developers',
    labelKey: 'settings.domains.integrations.tabs.developers',
    to: '/settings/integrations',
    visible: hasPage('integrations') && hasDevelopersTab.value,
    active: false,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.integrations.tabs.settings',
    to: { path: '/settings/integrations', query: { tab: 'settings' } },
    visible: hasPage('integrations') && hasSettingsTab.value,
    active: false,
  },
]))

const headerTitle = computed(() => (hasPage('integrations') ? title.value : t('payments.title')))
const headerDescription = computed(() => (hasPage('integrations') ? description.value : undefined))
const headerIcon = computed(() => (hasPage('integrations') ? icon.value : 'i-lucide-credit-card'))

const isSubPage = computed(() => /^\/settings\/apps\/payments\/orders(?:\/|$)/.test(route.path))

const providers = usePaymentProviders(() => !isSubPage.value && shows('providers'))
const items = computed(() => providers.data.value?.items ?? [])
const orders = usePaymentSettings(() => !isSubPage.value && shows('orders'))
async function reloadProvider(id: number) {
  const result = await providers.refetch()
  if (result.isError) throw result.error
  const provider = result.data?.items.find(item => item.id === id)
  if (!provider) throw new Error(t('errors.generic'))
  return provider
}
async function reloadOrderSettings() {
  const result = await orders.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <NuxtPage v-if="isSubPage" />
  <template v-else>
    <SharedSettingsPage>
      <SharedPageHeader :title="headerTitle" :description="headerDescription" :icon="headerIcon" />
      <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
      <template v-else>
        <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="t('settings.domains.integrations.title')" />
        <SharedSettingsNavList v-if="shows('order-list')">
          <SharedSettingsNavRow
            to="/settings/apps/payments/orders"
            icon="i-lucide-receipt-text"
            tint="amber"
            :label="t('payments.onlineOrders.title')"
            :summary="t('payments.onlineOrders.hint')"
            test-id="payments-orders-row"
          />
        </SharedSettingsNavList>
        <SharedRecordSection v-if="shows('providers')" id="providers" class="liwan-settings-anchor" :title="t('payments.providers.title')" :description="t('payments.providers.hint')">
          <SharedPageState empty-icon="i-lucide-plug-zap" :loading="providers.isLoading.value" :error="providers.error.value" :empty="items.length === 0" :empty-text="t('payments.providers.empty')" @retry="providers.refetch()">
            <div class="grid gap-(--liwan-gap-card)" data-testid="payments-providers">
              <ProviderCard v-for="provider in items" :key="provider.id" :provider="provider" :can-edit="can('payments.providers.manage')" :reload-provider="() => reloadProvider(provider.id)" />
            </div>
          </SharedPageState>
        </SharedRecordSection>
        <BuyLinksCard v-if="shows('buy-links')" />
        <template v-if="shows('orders')">
          <OrderSettingsCard v-if="orders.data.value" :settings="orders.data.value" :can-edit="can('payments.settings.manage')" :reload-settings="reloadOrderSettings" />
          <!-- While the settings load or fail, the anchor stays on this wrapper; the card carries the same id once it exists. -->
          <div v-else id="orders" class="liwan-settings-anchor">
            <SharedPageState empty-icon="i-lucide-wallet" :loading="orders.isLoading.value" :error="orders.error.value" :empty="true" @retry="orders.refetch()" />
          </div>
        </template>
      </template>
    </SharedSettingsPage>
    <NuxtPage />
  </template>
</template>
