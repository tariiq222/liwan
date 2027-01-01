<script setup lang="ts">
import IntegrationSiteForm from '@/components/settings/IntegrationSiteForm.vue'

// The create panel over the integrations page: connect a website. The key shows once, then its page opens to switch
// on what the website can do.
const BACK_TO = '/settings/integrations'
const { t } = useI18n()
const { can } = useAccess()
const forbidden = computed(() => !can('integrations.manage'))
</script>

<template>
  <SharedActionModal :title="t('integrations.sites.new')" :back-to="BACK_TO">
    <SharedForbiddenState v-if="forbidden" :description="t('integrations.errors.forbidden')" />
    <IntegrationSiteForm v-else :back-to="BACK_TO" @done="navigateTo(`/settings/integrations/sites/${$event.id}`, { replace: true })" />
  </SharedActionModal>
</template>
