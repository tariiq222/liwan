<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceBankProposalLine, FinanceBankRuleProposal } from '@liwan/contracts'
import Money from '../invoices/Money.vue'
import { bankErrorKey } from './bankErrors'
import type { BankReconcileState } from './useBankReconcilePage'

// The rule proposed for a line, as the server computes it from the rule as it is now: what the rule would book (account,
// taxes, cost centers, the amount in the bank transaction's currency and in the company's) and the decision. Confirming books
// it and reconciles the line; rejecting keeps the line open and the rule is not proposed on it again. Both ask first. Each booked
// line names its side: a positive amount is a debit and a negative one a credit, as in the entry itself.
const props = defineProps<{ page: BankReconcileState; proposal: FinanceBankRuleProposal }>()
const { t } = useI18n()
const dash = computed(() => t('app.notAvailable'))
const side = (line: Pick<FinanceBankProposalLine, 'amount'>) => (line.amount >= 0 ? 'debit' : 'credit')
const currency = computed(() => props.page.currency)
const foreign = computed(() => !!props.page.line?.foreign_currency)

// The booked lines have no id of their own; their position keys the rows.
type Row = FinanceBankProposalLine & { id: number }
const rows = computed<Row[]>(() => props.proposal.lines.map((line, id) => ({ ...line, id })))

const end = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<Row>[]>(() => [
  { id: 'account', header: t('financeBank.proposal.columns.account') },
  { id: 'label', header: t('financeBank.proposal.columns.label') },
  { id: 'taxes', header: t('financeBank.proposal.columns.taxes') },
  { id: 'analytic', header: t('financeBank.proposal.columns.analytic') },
  { id: 'side', header: t('financeBank.proposal.columns.side') },
  { id: 'amount', header: t('financeBank.proposal.columns.amount'), meta: end },
  ...(foreign.value ? [{ id: 'company_amount', header: t('financeBank.proposal.columns.companyAmount'), meta: end }] : []),
])
const taxNames = (line: FinanceBankProposalLine) => line.taxes.map(tax => tax.name).join(', ') || dash.value
const shares = (line: FinanceBankProposalLine) => line.analytic_distribution.map(share => `${share.account.name} ${share.percent}%`).join(', ') || dash.value
const ruleDecision = computed(() => props.page.deciding)
// A proposal kept from booking by a refusal (vendor withholding) says so; any other that books nothing names both other causes.
const notClearing = computed(() => {
  const refused = props.proposal.refusal && bankErrorKey(props.proposal.refusal)
  return t(refused || (props.proposal.lines.length ? 'financeBank.proposal.unbalanced' : 'financeBank.proposal.notComputed'))
})
</script>

<template>
  <SharedRecordSection variant="tinted" :title="t('financeBank.proposal.title')" :description="t('financeBank.proposal.hint')" data-testid="finance-bank-rule-proposal">
    <div class="grid gap-4">
      <dl class="flex items-center justify-between gap-3 text-sm">
        <dt class="text-muted">{{ t('financeBank.proposal.rule') }}</dt>
        <dd class="font-semibold text-highlighted" data-testid="finance-bank-rule-proposal-name">{{ proposal.rule.name }}</dd>
      </dl>
      <div class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,680px)]">
        <SharedDataTable bare :rows="rows" :columns="columns" row-key="id" :caption="t('financeBank.proposal.title')">
          <template #account-cell="{ row }">{{ row.original.account.name }}</template>
          <template #label-cell="{ row }">{{ row.original.label || dash }}</template>
          <template #taxes-cell="{ row }">{{ taxNames(row.original) }}</template>
          <template #analytic-cell="{ row }">{{ shares(row.original) }}</template>
          <template #side-cell="{ row }"><SharedStatusBadge size="sm" tone="neutral" :label="t(`financeBank.proposal.sides.${side(row.original)}`)" /></template>
          <template #amount-cell="{ row }"><Money :amount="row.original.amount" :currency="currency" /></template>
          <template #company_amount-cell="{ row }"><Money :amount="row.original.company_amount" /></template>
          <template #mobile-row="{ row }">
            <div class="flex min-w-0 flex-col gap-1">
              <span class="flex items-center justify-between gap-2">
                <span class="min-w-0 truncate font-semibold text-highlighted">{{ row.account.name }}</span>
                <span class="flex items-center gap-2"><SharedStatusBadge size="sm" tone="neutral" :label="t(`financeBank.proposal.sides.${side(row)}`)" /><Money :amount="row.amount" :currency="currency" /></span>
              </span>
              <span class="truncate text-sm text-muted">{{ row.label || dash }} · {{ taxNames(row) }}</span>
              <span v-if="row.analytic_distribution.length" class="truncate text-sm text-muted">{{ shares(row) }}</span>
              <span v-if="foreign" class="text-sm text-muted">{{ t('financeBank.proposal.columns.companyAmount') }}: <Money :amount="row.company_amount" /></span>
            </div>
          </template>
        </SharedDataTable>
      </div>
      <dl class="flex items-center justify-between gap-3 text-sm font-semibold text-highlighted">
        <dt>{{ t('financeBank.proposal.total') }}</dt>
        <dd data-testid="finance-bank-rule-proposal-total"><Money :amount="proposal.total" :currency="currency" /></dd>
      </dl>
      <UAlert v-if="!proposal.balanced" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="notClearing" data-testid="finance-bank-rule-proposal-unbalanced" />
      <SharedInlineConfirm
        v-if="ruleDecision"
        :title="t(ruleDecision === 'confirm' ? 'financeBank.proposal.confirm.title' : 'financeBank.proposal.reject.title')"
        :description="t(ruleDecision === 'confirm' ? 'financeBank.proposal.confirm.hint' : 'financeBank.proposal.reject.hint')"
        :confirm-label="t(ruleDecision === 'confirm' ? 'financeBank.proposal.actions.confirm' : 'financeBank.proposal.actions.reject')"
        :color="ruleDecision === 'confirm' ? 'primary' : 'warning'"
        :pending="page.pending"
        :disabled="!page.hydrated"
        @confirm="page.decide()"
        @cancel="page.deciding = null"
      >
        <UFormField v-if="ruleDecision === 'reject'" class="mt-3" :label="t('financeBank.proposal.reject.reason')" name="finance-bank-rule-proposal-reason">
          <UInput id="finance-bank-rule-proposal-reason" v-model="page.rejectReason" class="w-full" maxlength="255" :disabled="!page.hydrated || page.pending" />
        </UFormField>
      </SharedInlineConfirm>
      <div v-else class="flex flex-wrap items-center justify-end gap-2">
        <UButton color="neutral" variant="outline" class="pointer-coarse:min-h-11" icon="i-lucide-x" :disabled="!page.hydrated || page.pending" :label="t('financeBank.proposal.actions.reject')" data-testid="finance-bank-rule-proposal-reject" @click="page.deciding = 'reject'" />
        <UButton color="primary" class="pointer-coarse:min-h-11" icon="i-lucide-check" :disabled="!page.hydrated || page.pending || !proposal.balanced" :label="t('financeBank.proposal.actions.confirm')" data-testid="finance-bank-rule-proposal-confirm" @click="page.deciding = 'confirm'" />
      </div>
    </div>
  </SharedRecordSection>
</template>
