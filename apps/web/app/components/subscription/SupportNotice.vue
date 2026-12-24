<script setup lang="ts">
// Shown to the vendor support account where the subscription's actions would be: it reads the customer's subscription and
// decides nothing about it. The caller holds the flag (`vendorSupport` of `useCustomerCapabilities()`, `useSetupCatalog()` in
// the capacity step, or a prop); this block only states the reason.
const { t } = useI18n()
</script>

<template>
  <UAlert color="info" variant="subtle" icon="i-lucide-eye" role="status" data-testid="subscription-support-notice" :title="t('subscription.support.title')" :description="t('subscription.support.description')" />
</template>
