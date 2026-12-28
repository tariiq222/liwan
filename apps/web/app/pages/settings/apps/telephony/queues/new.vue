<script setup lang="ts">
import { hasFeature } from '@/modules/registry'
import TelephonyQueueForm from '@/components/telephony/TelephonyQueueForm.vue'

// Add a call queue: the route-backed create panel over the telephony settings page.
const BACK_TO = '/settings/apps/telephony#queues'
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const callbackAvailable = computed(() => hasFeature(me.value, 'telephony.ivr', true))
const canManage = computed(() => can('telephony.manage'))

function onSaved() {
  void navigateTo(BACK_TO, { replace: true })
}
</script>

<template>
  <SharedActionModal
    size="xl"
    :title="t('telephony.queue.addTitle')"
    :description="t('telephony.queue.addHint')"
    :back-to="BACK_TO"
  >
    <TelephonyQueueForm :callback-available="callbackAvailable" v-if="canManage" :back-to="BACK_TO" @saved="onSaved" />
    <SharedForbiddenState v-else :description="t('errors.forbidden')" />
  </SharedActionModal>
</template>
