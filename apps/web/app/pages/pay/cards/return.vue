<script setup lang="ts">
import PayHeader from '@/components/payments/PayHeader.vue'
import { statementPagePath } from '@/composables/paymentPay'
import { CARD_SETUP_STORAGE_KEY, readPendingCardSetup, type PendingCardSetup } from '@/composables/statementCard'
import { useStatementCardSetup } from '@/composables/useStatement'

// Where the bank's card check returns. The address's query is ignored: what finishes the setup is what this browser kept
// before leaving, and the server asks the gateway itself whether the card is good.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const hydrated = useHydrated()
const cards = useStatementCardSetup()

// `lost`: nothing was kept (another browser, or the tab was closed). `pending`: worth asking again. `refused`: final.
const state = ref<'saving' | 'lost' | 'pending' | 'refused'>('saving')
const setup = ref<PendingCardSetup | null>(null)
const portalPath = computed(() => (setup.value ? statementPagePath({ id: setup.value.statementId, token: setup.value.token }) : null))

async function finish() {
  const pending = setup.value
  if (!pending) return
  state.value = 'saving'
  try {
    await cards.finish({ id: pending.statementId, token: pending.token }, { provider_id: pending.providerId, state: pending.state, token_id: pending.tokenId })
    sessionStorage.removeItem(CARD_SETUP_STORAGE_KEY)
    await navigateTo(portalPath.value!, { replace: true })
  } catch (cause) {
    const { status, code } = cause as { status?: number; code?: string }
    const retryable = !status || status === 429 || status >= 500 || code === 'card_not_active'
    if (!retryable) sessionStorage.removeItem(CARD_SETUP_STORAGE_KEY)
    state.value = retryable ? 'pending' : 'refused'
  }
}

onMounted(() => {
  setup.value = readPendingCardSetup(sessionStorage.getItem(CARD_SETUP_STORAGE_KEY))
  if (!setup.value) state.value = 'lost'
  else void finish()
})
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t('payments.statement.card.title')" /></template>
    <div class="grid gap-(--liwan-gap-card)">
      <SharedSubCard v-if="state === 'saving'" tone="tinted" role="status" class="flex flex-col items-center gap-3 py-6 text-center" data-testid="card-return-saving">
        <SharedSaduLoader variant="mark" :label="t('payments.statement.card.return.saving')" />
        <p class="text-sm font-semibold text-highlighted">{{ t('payments.statement.card.return.saving') }}</p>
      </SharedSubCard>
      <UAlert v-else-if="state === 'lost'" role="status" color="info" variant="subtle" icon="i-lucide-info" :title="t('payments.statement.card.return.lostTitle')" :description="t('payments.statement.card.return.lostBody')" data-testid="card-return-lost" />
      <template v-else-if="state === 'pending'">
        <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-clock" :title="t('payments.statement.card.return.pendingTitle')" :description="t('payments.statement.card.return.pendingBody')" data-testid="card-return-pending" />
        <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :disabled="!hydrated" :label="t('payments.pay.retry')" data-testid="card-return-retry" @click="finish" />
      </template>
      <UAlert v-else role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('payments.statement.card.return.refusedTitle')" :description="t('payments.statement.card.return.refusedBody')" data-testid="card-return-refused" />
      <UButton v-if="portalPath && state !== 'saving'" :to="portalPath" color="neutral" variant="ghost" class="w-full justify-center" :label="t('payments.statement.back')" data-testid="statement-back" />
    </div>
  </SharedStandalonePage>
</template>
