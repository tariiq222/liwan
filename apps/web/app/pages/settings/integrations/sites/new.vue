<script setup lang="ts">
import IntegrationSiteForm from '@/components/settings/IntegrationSiteForm.vue'
import { useIntegrationSitesAccess } from '@/composables/useIntegrationSitesAccess'

// The create panel over the integrations page: connect a website. The key shows once, then its page opens to switch
// on what the website can do.
const BACK_TO = '/settings/integrations'
const { t } = useI18n()
const { canManage, closedToWrite } = useIntegrationSitesAccess()
</script>

<template>
  <SharedActionModal :title="t('integrations.sites.new')" :back-to="BACK_TO">
    <SubscriptionLockedApplication v-if="closedToWrite" v-bind="closedToWrite" />
    <SharedForbiddenState v-else-if="!canManage" :description="t('integrations.errors.forbidden')" />
    <IntegrationSiteForm v-else :back-to="BACK_TO" @done="navigateTo(`/settings/integrations/sites/${$event.id}`, { replace: true })" />
  </SharedActionModal>
</template>
