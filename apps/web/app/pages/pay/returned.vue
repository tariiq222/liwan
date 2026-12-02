<script setup lang="ts">
import PayHeader from '@/components/payments/PayHeader.vue'

// The gateway sent the payer back but their link was not remembered (another browser, or the hour passed), so there is
// no document to show and no payment outcome can be claimed here. Direct the payer to reopen their original payment link.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t('payments.returned.title')" /></template>
    <UAlert role="status" color="info" variant="subtle" icon="i-lucide-info" :title="t('payments.returned.alertTitle')" :description="t('payments.returned.body')" data-testid="pay-returned" />
  </SharedStandalonePage>
</template>
