<script setup lang="ts">
import IntegrationEndpointForm from '@/components/settings/IntegrationEndpointForm.vue'
import { useIntegrationEventTypes } from '@/composables/useIntegrationEndpoints'

// The create panel over the integrations page: make an outbound endpoint. The event types come from the server (only
// the installed applications whose feature is on register one), so a system with none shows why instead of a form.
const BACK_TO = '/settings/integrations'
const { t } = useI18n()
const { can } = useAccess()
const forbidden = computed(() => !can('integrations.manage'))
const eventTypes = useIntegrationEventTypes(() => !forbidden.value)
const items = computed(() => eventTypes.data.value?.items ?? [])
</script>

<template>
  <SharedActionModal size="md" :title="t('integrations.endpoints.new')" :back-to="BACK_TO">
    <SharedForbiddenState v-if="forbidden" :description="t('integrations.errors.forbidden')" />
    <SharedPageState v-else empty-icon="i-lucide-webhook" :loading="eventTypes.isLoading.value" :error="eventTypes.error.value" :empty="items.length === 0" :empty-text="t('integrations.endpoints.form.noEventTypes')" :empty-description="t('integrations.endpoints.form.noEventTypesHint')" @retry="eventTypes.refetch()">
      <IntegrationEndpointForm :event-types="items" :back-to="BACK_TO" @done="navigateTo(BACK_TO, { replace: true })" />
    </SharedPageState>
  </SharedActionModal>
</template>
