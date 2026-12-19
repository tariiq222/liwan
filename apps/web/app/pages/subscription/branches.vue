<script setup lang="ts">
import { changeRequestTo } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can, canRequest, rootCompany } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
const { data, error, pending, refresh } = await useAsyncData('subscription:branches', () => api.branches(), { immediate: allowed.value })
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.branches.title')" back-to="/subscription">
      <template #actions><UButton v-if="canRequest" :to="changeRequestTo({ topic: 'branches' })" icon="i-lucide-message-square-plus" :disabled="!hydrated" data-testid="branches-request">{{ t('subscription.branches.request') }}</UButton></template>
    </SharedPageHeader>
    <SharedForbiddenState v-if="!allowed" />
    <template v-else>
      <p v-if="!canRequest" class="text-sm text-muted" data-testid="branches-ask">{{ t(rootCompany ? 'subscription.request.askManager' : 'subscription.change.rootCompanyRequired') }}</p>
      <SharedPageState :loading="pending" :error="error" @retry="refresh"><SharedRecordSection v-if="data" variant="list"><SubscriptionBranchSummary :summary="data" /></SharedRecordSection></SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
