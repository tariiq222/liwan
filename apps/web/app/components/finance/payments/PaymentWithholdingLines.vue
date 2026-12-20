<script setup lang="ts">
import type { FinancePaymentWithholdingLine } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import Money from '../invoices/Money.vue'
import { withholdingCancelled } from './paymentModel'

// The withholding of one payment as the server states it: what is paid, what the vendor receives, and each withholding row
// with who bears it and whether it is estimated, realized or reversed. Nothing is calculated here.
const props = defineProps<{
  amount: number
  netAmount: number
  currency: string
  lines: readonly FinancePaymentWithholdingLine[]
}>()
const { t } = useI18n()
const STAGE_TONE: Record<FinancePaymentWithholdingLine['stage'], StatusTone> = { estimated: 'info', posted: 'success', reversed: 'neutral' }
// A cancelled payment paid nothing: its reversed rows stay as history, but no net amount is shown as received.
const cancelled = computed(() => withholdingCancelled(props.lines))
const KIND_TONE: Record<FinancePaymentWithholdingLine['kind'], StatusTone> = { D: 'warning', G: 'neutral' }
</script>

<template>
  <div class="grid gap-3" data-testid="finance-payment-withholding">
    <dl class="grid gap-2 rounded-card bg-elevated p-3 text-sm">
      <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <dt class="text-muted">{{ t('financeDocuments.payments.withholding.gross') }}</dt>
        <dd class="font-medium text-highlighted" data-testid="finance-payment-withholding-gross"><Money :amount="amount" :currency="currency" /></dd>
      </div>
      <div v-if="!cancelled" class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <dt class="text-muted">{{ t('financeDocuments.payments.withholding.net') }}</dt>
        <dd class="font-semibold text-highlighted" data-testid="finance-payment-withholding-net"><Money :amount="netAmount" :currency="currency" /></dd>
      </div>
    </dl>
    <ul v-if="lines.length" class="grid gap-2" :aria-label="t('financeDocuments.payments.withholding.rows')">
      <SharedSubCard
        v-for="(line, index) in lines"
        :key="`${line.tax.id}-${line.kind}-${line.stage}-${index}`"
        as="li"
        class="grid gap-2 text-sm"
        :data-testid="`finance-payment-withholding-row-${index}`"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span class="min-w-0 font-medium text-highlighted"><bdi>{{ line.tax.name }}</bdi></span>
          <span class="flex flex-wrap items-center gap-1.5">
            <SharedStatusBadge size="sm" :tone="KIND_TONE[line.kind]" :label="t(`financeDocuments.payments.withholding.kind.${line.kind}`)" />
            <SharedStatusBadge size="sm" :tone="STAGE_TONE[line.stage]" :label="t(`financeDocuments.payments.withholding.stage.${line.stage}`)" />
          </span>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-muted">
          <span>{{ t('financeDocuments.payments.withholding.base') }}: <Money :amount="line.base" :currency="line.currency" /></span>
          <span class="text-highlighted">{{ t('financeDocuments.payments.withholding.amount') }}: <Money :amount="line.amount" :currency="line.currency" /></span>
        </div>
      </SharedSubCard>
    </ul>
    <p v-if="lines.some(line => line.stage === 'estimated')" class="text-xs text-muted" data-testid="finance-payment-withholding-estimate-note">{{ t('financeDocuments.payments.withholding.estimateNote') }}</p>
    <p v-if="cancelled" class="text-xs text-muted" data-testid="finance-payment-withholding-reversed-note">{{ t('financeDocuments.payments.withholding.reversedNote') }}</p>
  </div>
</template>
