<script setup lang="ts">
import BuyPanel from '@/components/payments/BuyPanel.vue'
import PayHeader from '@/components/payments/PayHeader.vue'

definePageMeta({ layout: false, access: 'public' })
const route = useRoute()
const { t } = useI18n()
// Remounting for a different landing address discards every buyer proof and unconfirmed quote.
const token = computed(() => route.params.token)
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t('payments.buy.title')" /></template>
    <BuyPanel :key="String(token)" :token="token" />
  </SharedStandalonePage>
</template>
