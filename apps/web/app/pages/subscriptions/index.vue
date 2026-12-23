<script setup lang="ts">
import SubscriptionsDirectory from '@/components/subscriptions/SubscriptionsDirectory.vue'
import { SUBSCRIPTIONS_LIST_KEYS, SUBSCRIPTIONS_LIST_PATH } from '@/composables/subscriptions/subscriptionsListParams'
import { listLocation } from '@/composables/useRouteListFilters'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
// The create link carries the list's state as its returnTo, so closing the panel returns to the same list.
const createTo = computed(() => can('subscriptions.manage')
  ? { path: '/subscriptions/new', query: { returnTo: listLocation(SUBSCRIPTIONS_LIST_PATH, SUBSCRIPTIONS_LIST_KEYS, route.query, route.hash) } }
  : undefined)
</script>

<template>
  <SharedListPage :title="t('subscriptions.title')" :create-to="createTo" :create-label="t('subscriptions.new')" create-test-id="subscriptions-new">
    <SubscriptionsDirectory />
  </SharedListPage>
</template>
