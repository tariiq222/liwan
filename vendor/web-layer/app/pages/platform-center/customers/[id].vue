<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import CustomerProfile from '../../../components/platform-center/customers/CustomerProfile.vue'
import { CUSTOMERS_PATH, profileId } from '../../../components/platform-center/customers/profile'
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => profileId(route.params.id))
const allowed = computed(() => can('platform_center.workspaces.read') && can('customers.read'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, CUSTOMERS_PATH, [CUSTOMERS_PATH]))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" />
  <CustomerProfile v-else-if="id" :key="id" :customer-id="id" :back-to="backTo" />
  <SharedRecordPage v-else :title="t('platformCenterCustomers.record')" :back-to="backTo" :back-label="t('platformCenterCustomers.title')"><SharedNotFoundState /></SharedRecordPage>
</template>
