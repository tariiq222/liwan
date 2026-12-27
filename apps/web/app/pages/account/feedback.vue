<script setup lang="ts">
import FeedbackForm from '@/components/account/FeedbackForm.vue'
import { useHelpdeskRequest } from '@/composables/useHelpdeskRequest'
import { recordListOrigin } from '@/utils/recordListOrigin'

// Feedback and problem reports to the product team. The page exists only while the product has a desk to send to;
// without one it answers like any missing page, and the user menu does not offer it. Back leads to the help page when
// the reader came from it, and to the account otherwise.
const { t } = useI18n()
const { configured, configLoading } = useHelpdeskRequest()
const route = useRoute()
const helpOrigin = computed(() => recordListOrigin(route.query.returnTo, ['/help']))
const backTo = computed(() => helpOrigin.value ?? '/account')
const backLabel = computed(() => helpOrigin.value ? t('help.title') : t('nav.account'))
</script>

<template>
  <SharedPageContainer data-testid="account-feedback">
    <SharedPageHeader :title="t('account.feedback.title')" :description="t('account.feedback.description')" icon="i-lucide-message-square-text" :back-to="backTo" :back-label="backLabel" />
    <SharedLoadingSkeleton v-if="configLoading" />
    <SharedNotFoundState v-else-if="!configured" :back-to="backTo" :back-label="backLabel" />
    <FeedbackForm v-else />
  </SharedPageContainer>
</template>
