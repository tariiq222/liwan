<script setup lang="ts">
import IntegrationKeyForm from '@/components/settings/IntegrationKeyForm.vue'
import { useIntegrationKeyScopes } from '@/composables/useIntegrationKeys'

// The create panel over the integrations page: make an integration key. The scopes come from the server (only the
// installed applications whose feature is on register one), so a system with none shows why instead of a form.
const BACK_TO = '/settings/integrations'
const { t } = useI18n()
const { can } = useAccess()
const forbidden = computed(() => !can('integrations.manage'))
const scopes = useIntegrationKeyScopes(() => !forbidden.value)
const options = computed(() => scopes.data.value?.items ?? [])
</script>

<template>
  <SharedCreatePanel :title="t('integrations.keys.new')" :back-to="BACK_TO">
    <SharedForbiddenState v-if="forbidden" :description="t('integrations.errors.forbidden')" />
    <SharedPageState v-else empty-icon="i-lucide-key-round" :loading="scopes.isLoading.value" :error="scopes.error.value" :empty="options.length === 0" :empty-text="t('integrations.keys.form.noScopes')" :empty-description="t('integrations.keys.form.noScopesHint')" @retry="scopes.refetch()">
      <IntegrationKeyForm :scopes="options" :back-to="BACK_TO" @done="navigateTo(BACK_TO, { replace: true })" />
    </SharedPageState>
  </SharedCreatePanel>
</template>
