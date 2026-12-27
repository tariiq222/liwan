<script setup lang="ts">
import { useAssistantSheet } from '@/composables/useAssistantSheet'
import { useHelpdeskRequest } from '@/composables/useHelpdeskRequest'

// The help page behind the sidebar footer button, the same for every tenant: the knowledge base (not available yet),
// the assistant panel for a user who may use it, and a support request to the product team while there is a desk to
// receive it.
const { t } = useI18n()
const hydrated = useHydrated()
const assistant = useAssistantSheet()
const { configured } = useHelpdeskRequest()
</script>

<template>
  <SharedPageContainer data-testid="help-page">
    <SharedPageHeader :title="t('help.title')" :description="t('help.description')" icon="i-lucide-circle-help" />
    <SharedSettingsNavList>
      <SharedSettingsNavRow
        :label="t('help.knowledgeBase.title')" :summary="t('help.knowledgeBase.summary')" icon="i-lucide-book-open"
        :badge="t('help.soon')" test-id="help-knowledge-base"
      />
      <SharedSettingsNavRow
        v-if="assistant.showButton.value" clickable :disabled="!hydrated"
        :label="t('help.assistant.title')" :summary="t('help.assistant.summary')" icon="i-lucide-sparkles"
        test-id="help-ask-assistant" @select="assistant.openWithPrompt()"
      />
      <SharedSettingsNavRow
        v-if="configured" :to="{ path: '/account/feedback', query: { returnTo: '/help' } }"
        :label="t('help.support.title')" :summary="t('help.support.summary')" icon="i-lucide-life-buoy"
        test-id="help-support-request"
      />
    </SharedSettingsNavList>
  </SharedPageContainer>
</template>
