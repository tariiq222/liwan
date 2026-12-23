<script setup lang="ts">
import SubscriptionsDirectory from '@/components/subscriptions/SubscriptionsDirectory.vue'
import SubscriptionsForm from '@/components/subscriptions/SubscriptionsForm.vue'
import { SUBSCRIPTIONS_LIST_PATH } from '@/composables/subscriptions/subscriptionsListParams'
import { safeListReturnTo } from '@/composables/useRouteListFilters'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const backTo = computed(() => safeListReturnTo(SUBSCRIPTIONS_LIST_PATH, route.query.returnTo))
function opened(id: number) { void navigateTo({ path: `${SUBSCRIPTIONS_LIST_PATH}/${id}`, query: { returnTo: backTo.value } }, { replace: true }) }
</script>

<template>
  <SharedListPage :title="t('subscriptions.title')" hide-header>
    <SubscriptionsDirectory background />
  </SharedListPage>
  <SharedCreatePanel size="wide" :title="t('subscriptions.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!can('subscriptions.manage')" />
    <SubscriptionsForm v-else :back-to="backTo" @saved="subscription => opened(subscription.id)" />
  </SharedCreatePanel>
</template>
