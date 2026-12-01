<script setup lang="ts">
// The landing after a prospect pays its first order on the LiwanOS domain: there is no workspace and no session yet,
// so nothing here reads an account. The result is only what the payment return relay verified with the provider.
definePageMeta({ layout: false, access: 'public', middleware: 'customer-commercial' })

const { t } = useI18n()
const route = useRoute()
const hydrated = useHydrated()
const result = computed(() => (route.query.result === 'paid' || route.query.result === 'failed' ? route.query.result : 'pending'))
const color = { paid: 'success', failed: 'error', pending: 'info' } as const
const icon = { paid: 'i-lucide-circle-check', failed: 'i-lucide-circle-x', pending: 'i-lucide-clock' } as const

useHead(() => ({ title: `${t('subscription.paymentDone.title')} — ${t('app.productName')}` }))

function refreshPage() {
  if (typeof window !== 'undefined') window.location.reload()
}
</script>

<template>
  <SharedStandalonePage>
    <template #header>
      <div class="flex flex-col items-center gap-2 text-center">
        <div class="flex w-full items-center justify-between gap-2">
          <SharedBrandWordmark size="md" />
          <AuthLocaleToggle />
        </div>
        <h1 class="font-display text-2xl font-bold text-highlighted">{{ t('subscription.paymentDone.title') }}</h1>
      </div>
    </template>
    <div class="grid gap-4">
      <UAlert
        :role="result === 'failed' ? 'alert' : 'status'"
        :color="color[result]"
        variant="subtle"
        :icon="icon[result]"
        :title="t(`subscription.paymentDone.${result}.title`)"
        :description="t(`subscription.paymentDone.${result}.body`)"
        data-testid="payment-done"
      />
      <template v-if="result === 'paid'">
        <UButton to="/find-workspace" size="lg" class="w-full justify-center" :label="t('subscription.paymentDone.paid.action')" data-testid="payment-done-find-workspace" />
      </template>
      <template v-else-if="result === 'failed'">
        <div class="grid gap-2">
          <UButton to="/find-workspace" size="lg" class="w-full justify-center" :label="t('subscription.paymentDone.failed.findWorkspace')" data-testid="payment-done-find-workspace" />
          <UButton to="/register" color="neutral" variant="outline" size="lg" class="w-full justify-center" :label="t('subscription.paymentDone.failed.newSignup')" data-testid="payment-done-register" />
        </div>
      </template>
      <template v-else>
        <div class="grid gap-2">
          <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" :disabled="!hydrated" :label="t('subscription.paymentDone.pending.refresh')" data-testid="payment-done-refresh" @click="refreshPage" />
          <UButton to="/find-workspace" color="neutral" variant="link" class="w-full justify-center" :label="t('subscription.paymentDone.pending.findWorkspace')" data-testid="payment-done-find-workspace" />
        </div>
      </template>
    </div>
  </SharedStandalonePage>
</template>
