<script setup lang="ts">
import BuyLinkForm from '@/components/payments/BuyLinkForm.vue'
const { t } = useI18n()
const router = useRouter()
const backTo = '/settings/apps/payments#buy-links'
</script>

<template>
  <SharedActionModal :title="t('payments.buyLinks.create')" :back-to="backTo">
    <BuyLinkForm @done="router.replace(backTo)" @cancel="router.push(backTo)" />
  </SharedActionModal>
</template>
