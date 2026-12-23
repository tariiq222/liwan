<script setup lang="ts">
import FeedbackForm from '@/components/account/FeedbackForm.vue'
import { useHelpdeskRequest } from '@/composables/useHelpdeskRequest'

// Feedback and problem reports to the product team. The page exists only while the product has a desk to send to;
// without one it answers like any missing page, and the user menu does not offer it.
const { t } = useI18n()
const { configured, configLoading } = useHelpdeskRequest()
</script>

<template>
  <SharedPageContainer data-testid="account-feedback">
    <SharedPageHeader :title="t('account.feedback.title')" :description="t('account.feedback.description')" icon="i-lucide-message-square-text" back-to="/account" :back-label="t('nav.account')" />
    <SharedLoadingSkeleton v-if="configLoading" />
    <SharedNotFoundState v-else-if="!configured" back-to="/account" :back-label="t('nav.account')" />
    <FeedbackForm v-else />
  </SharedPageContainer>
</template>
