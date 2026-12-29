<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import TelephonyMyRoutingCard from '@/components/telephony/TelephonyMyRoutingCard.vue'

const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const route = useRoute()
// A call-log link carries its current filters and page through this personal settings page.
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/calls', ['/calls']))
const canEdit = computed(() => !me.value?.platform?.is_demo && can('telephony.use'))
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('telephony.routing.title')" :description="t('telephony.routing.description')" :back-to="backTo" :back-label="t('telephony.nav.calls')" />
    <TelephonyMyRoutingCard :can-edit="canEdit" />
  </SharedSettingsPage>
</template>
