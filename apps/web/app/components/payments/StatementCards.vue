<script setup lang="ts">
import type { SavedCard } from '@liwan/contracts'
import { statementPagePath, type StatementAddress } from '@/composables/paymentPay'
import { useRemoveStatementCard } from '@/composables/useStatement'

// The cards the customer saved with this company: each may be removed (which stops automatic charges on it), and a new
// one added when the company lets its customers save cards.
const props = defineProps<{ address: StatementAddress; cards: readonly SavedCard[]; canAdd: boolean }>()
const { t } = useI18n()
const hydrated = useHydrated()
const remove = useRemoveStatementCard(() => props.address)

const confirming = ref<number | null>(null)
const failure = ref<string | null>(null)
const cardName = (card: SavedCard) => `${card.brand} •••• ${card.last_four}`

function ask(card: SavedCard) {
  failure.value = null
  confirming.value = card.id
}

async function confirmRemove(card: SavedCard) {
  if (remove.isPending.value) return
  failure.value = null
  try {
    await remove.mutateAsync(card.id)
    confirming.value = null
  } catch (cause) {
    const code = (cause as { code?: unknown }).code
    const status = (cause as { status?: unknown }).status
    failure.value = t(code === 'card_not_removed' ? 'payments.statement.cards.notRemoved' : status === 429 ? 'payments.statement.busy.body' : 'payments.statement.cards.removeFailed')
  }
}
</script>

<template>
  <SharedRecordSection :title="t('payments.statement.cards.title')" data-testid="statement-cards">
    <SharedEmptyState v-if="!cards.length" compact :title="t('payments.statement.cards.empty')" />
    <ul v-else class="grid gap-2">
      <SharedSubCard v-for="card in cards" :key="card.id" as="li" class="grid gap-2">
        <div class="flex items-center justify-between gap-3">
          <p class="text-sm font-medium text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ cardName(card) }}</bdi></p>
          <UButton type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-trash-2" :disabled="!hydrated || remove.isPending.value" :label="t('payments.statement.cards.remove')" :aria-label="t('payments.statement.cards.removeCard', { card: cardName(card) })" @click="ask(card)" />
        </div>
        <SharedInlineConfirm
          v-if="confirming === card.id"
          :title="t('payments.statement.cards.confirmTitle')"
          :description="t('payments.statement.cards.confirmBody')"
          :confirm-label="t('payments.statement.cards.remove')"
          :pending="remove.isPending.value"
          @confirm="confirmRemove(card)"
          @cancel="confirming = null"
        />
        <UAlert v-if="confirming === card.id && failure" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="failure" data-testid="statement-card-error" />
      </SharedSubCard>
    </ul>
    <!-- A full page load, not an in-app navigation: the card page's content security policy belongs to its document. -->
    <UButton v-if="canAdd" :to="statementPagePath(address, 'card')" external color="neutral" variant="outline" class="w-full justify-center" icon="i-lucide-plus" :label="t('payments.statement.cards.add')" data-testid="statement-add-card" />
  </SharedRecordSection>
</template>
