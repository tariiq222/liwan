<script setup lang="ts">
import TelephonyLineForm from '@/components/telephony/TelephonyLineForm.vue'

// Add a telephony line: the route-backed create panel over the telephony settings page.
const BACK_TO = '/settings/apps/telephony#lines'
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('telephony.manage'))

function onSaved() {
  void navigateTo(BACK_TO, { replace: true })
}
</script>

<template>
  <SharedActionModal
    size="xl"
    :title="t('telephony.settings.lineAddTitle')"
    :description="t('telephony.settings.lineAddHint')"
    :back-to="BACK_TO"
  >
    <TelephonyLineForm v-if="canManage" :back-to="BACK_TO" @saved="onSaved" />
    <SharedForbiddenState v-else :description="t('errors.forbidden')" />
  </SharedActionModal>
</template>
