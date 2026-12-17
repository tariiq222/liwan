<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceReconcileProposal } from '@liwan/contracts'
import Money from '../invoices/Money.vue'
import AccountPicker from '../AccountPicker.vue'
import BankRuleProposalCard from './BankRuleProposalCard.vue'
import { canWriteOffTo, inOtherCurrency, toggleSelected } from './reconcileModel'
import type { BankReconcileState } from './useBankReconcilePage'

// The main column of a line's reconciliation page: the line, the open items to tick (the exact-amount ones are
// marked), the server's preview of what the ticked items settle and leave, the account or rule that takes a leftover, and the
// inline confirmation. A line that is already reconciled shows a note and no action. A rule's proposal on the line comes first,
// to confirm or reject. Each amount shows its own currency: an item in another currency also shows what is left of it in its own
// currency and the exchange difference reconciling it would book. Every figure comes from the server; the browser converts and
// caps nothing. An account or rule is asked for only when the preview leaves something, in the line's currency or the company's.
const props = defineProps<{ page: BankReconcileState }>()
const { t } = useI18n()
const dash = computed(() => t('app.notAvailable'))

const end = { class: { th: 'text-end', td: 'text-end' } }
const foreignItems = computed(() => props.page.proposals.some(item => inOtherCurrency(item, props.page.currency) || item.estimated_exchange_difference !== 0))
const modeItems = computed(() => (['account', 'rule'] as const).map(value => ({ value, label: t(`financeBank.reconcile.modes.${value}`) })))
const ruleItems = computed(() => props.page.rules.map(rule => ({ value: rule.id, label: rule.name })))
const rulesHelp = computed(() => t(props.page.rulesTruncated ? 'financeBank.reconcile.rulesTruncated' : ruleItems.value.length ? 'financeBank.reconcile.ruleHint' : 'financeBank.reconcile.noRules'))
const entryOf = (id: number) => {
  const item = props.page.proposals.find(proposal => proposal.id === id)
  return item?.entry ?? item?.label ?? dash.value
}
// Why the review button waits: nothing chosen, a leftover without its account or rule, or a choice the server says does not clear.
const reviewHint = computed(() => {
  const page = props.page
  if (page.balanced || page.previewing || page.previewError) return ''
  if (!page.body) {
    if (!page.selected.length || !page.leftover) return 'financeBank.reconcile.reviewHintNoSelection'
    return page.writeOff.mode === 'rule' && !page.accountOnly ? 'financeBank.reconcile.reviewHintRule' : 'financeBank.reconcile.reviewHintWriteOff'
  }
  return 'financeBank.reconcile.notClearing'
})
const columns = computed<TableColumn<FinanceReconcileProposal>[]>(() => [
  { id: 'date', header: t('financeBank.columns.date') },
  { id: 'entry', header: t('financeBank.reconcile.entry') },
  { id: 'label', header: t('financeBank.columns.label') },
  { id: 'partner', header: t('financeBank.columns.partner') },
  { id: 'account', header: t('financeBank.reconcile.account') },
  { id: 'amount_residual', header: t('financeBank.reconcile.residualIn', { currency: props.page.currency }), meta: end },
  ...(foreignItems.value ? [{ id: 'currency_residual', header: t('financeBank.reconcile.itemCurrency'), meta: end }] : []),
])
</script>

<template>
  <template v-if="page.line && page.statement">
    <SharedRecordSection variant="action" :title="t('financeBank.reconcile.lineTitle')" :description="page.open ? t('financeBank.reconcile.lineHint') : undefined" data-testid="finance-bank-reconcile-line">
      <dl class="liwan-auto-grid gap-2 text-sm">
        <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.columns.date') }}</dt><dd><bdi class="tabular-nums">{{ page.line.date }}</bdi></dd></div>
        <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.columns.label') }}</dt><dd class="font-semibold text-highlighted">{{ page.line.payment_ref }}</dd></div>
        <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.columns.partner') }}</dt><dd>{{ page.line.partner?.name ?? dash }}</dd></div>
        <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.columns.amount') }}</dt><dd><Money :amount="page.line.amount" :currency="page.statement.currency" /></dd></div>
        <div v-if="page.line.foreign_currency && page.line.amount_currency !== null" class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.foreign.line') }}</dt><dd data-testid="finance-bank-foreign-amount"><Money :amount="page.line.amount_currency" :currency="page.line.foreign_currency" /></dd></div>
        <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.columns.residual') }}</dt><dd class="font-semibold text-highlighted"><Money :amount="page.line.amount_residual" :currency="page.currency" /></dd></div>
      </dl>
    </SharedRecordSection>

    <SharedRecordSection v-if="!page.open" variant="tinted" :title="t('financeBank.reconcile.doneTitle')" :description="t('financeBank.reconcile.doneHint')" data-testid="finance-bank-reconcile-done" />

    <template v-else>
      <UAlert v-if="page.actionError" role="alert" color="error" variant="subtle" :title="page.actionError" data-testid="finance-bank-reconcile-error" />
      <BankRuleProposalCard v-if="page.proposal" :page="page" :proposal="page.proposal" />

      <SharedRecordSection variant="list" :title="t('financeBank.reconcile.proposals')" :description="t('financeBank.reconcile.proposalsHint')" data-testid="finance-bank-proposals">
        <SharedPageState empty-icon="i-lucide-landmark" :loading="page.proposalsQuery.isLoading" :error="page.proposalsQuery.error" :empty="!page.proposalsQuery.isLoading && !page.proposals.length" :empty-text="t('financeBank.reconcile.noProposals')" @retry="page.proposalsQuery.refetch">
          <div class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,820px)]">
            <SharedDataTable v-model:selected="page.selected" bare selectable :rows="page.proposals" :columns="columns" row-key="id" :caption="t('financeBank.reconcile.proposals')">
              <template #date-cell="{ row }"><bdi class="tabular-nums">{{ row.original.date }}</bdi></template>
              <template #entry-cell="{ row }">
                <span class="flex flex-wrap items-center gap-2">
                  <bdi :data-testid="`finance-bank-proposal-${row.original.id}`">{{ row.original.entry ?? dash }}</bdi>
                  <SharedStatusBadge v-if="row.original.exact" size="sm" tone="success" :label="t('financeBank.reconcile.exact')" />
                  <SharedStatusBadge v-if="page.refusedItem === row.original.id" size="sm" tone="destructive" :label="t('financeBank.reconcile.itemRefused')" :data-testid="`finance-bank-item-refused-${row.original.id}`" />
                </span>
              </template>
              <template #label-cell="{ row }">{{ row.original.label }}</template>
              <template #partner-cell="{ row }">{{ row.original.partner?.name ?? dash }}</template>
              <template #account-cell="{ row }">{{ row.original.account.name }}</template>
              <template #amount_residual-cell="{ row }"><Money :amount="row.original.amount_residual_line_currency" :currency="page.currency" /></template>
              <template #currency_residual-cell="{ row }">
                <span class="flex flex-col items-end">
                  <Money v-if="inOtherCurrency(row.original, page.currency)" :amount="row.original.amount_residual_currency" :currency="row.original.currency" :data-testid="`finance-bank-item-currency-${row.original.id}`" />
                  <span v-else class="text-muted">{{ dash }}</span>
                  <span v-if="row.original.estimated_exchange_difference !== 0" class="text-xs text-muted" :data-testid="`finance-bank-exchange-${row.original.id}`">{{ t('financeBank.reconcile.exchangeDifference') }}: <Money :amount="row.original.estimated_exchange_difference" /></span>
                </span>
              </template>
              <template #mobile-row="{ row }">
                <div class="flex min-w-0 items-start gap-3">
                <UCheckbox
                  class="pt-0.5"
                  :model-value="page.selected.includes(row.id)"
                  :aria-label="t('financeBank.reconcile.selectProposal', { entry: row.entry ?? row.label })"
                  :disabled="!page.hydrated || page.pending"
                  :data-testid="`finance-bank-proposal-select-${row.id}`"
                  @update:model-value="(value: boolean | 'indeterminate') => page.selected = toggleSelected(page.selected, row.id, value === true)"
                />
                <div class="flex min-w-0 flex-1 flex-col gap-1">
                  <span class="flex items-center justify-between gap-2">
                    <span class="min-w-0 truncate font-semibold text-highlighted"><bdi>{{ row.entry ?? row.label }}</bdi></span>
                    <SharedStatusBadge v-if="row.exact" size="sm" tone="success" :label="t('financeBank.reconcile.exact')" />
                  </span>
                  <SharedStatusBadge v-if="page.refusedItem === row.id" size="sm" tone="destructive" :label="t('financeBank.reconcile.itemRefused')" />
                  <span class="truncate text-sm text-muted">{{ row.partner?.name ?? dash }} · {{ row.account.name }}</span>
                  <Money :amount="row.amount_residual_line_currency" :currency="page.currency" />
                  <span v-if="inOtherCurrency(row, page.currency) || row.estimated_exchange_difference !== 0" class="grid gap-0.5 text-sm text-muted">
                    <span v-if="inOtherCurrency(row, page.currency)">{{ t('financeBank.reconcile.itemCurrency') }}: <Money :amount="row.amount_residual_currency" :currency="row.currency" /></span>
                    <span v-if="row.estimated_exchange_difference !== 0">{{ t('financeBank.reconcile.exchangeDifference') }}: <Money :amount="row.estimated_exchange_difference" /></span>
                  </span>
                </div>
                </div>
              </template>
            </SharedDataTable>
          </div>
          <p v-if="page.proposals.some(item => item.estimated_exchange_difference !== 0)" class="px-(--liwan-card-pad-dense) pb-(--liwan-card-pad-dense) text-xs text-muted" data-testid="finance-bank-exchange-hint">{{ t('financeBank.reconcile.exchangeHint') }}</p>
        </SharedPageState>
      </SharedRecordSection>

      <SharedRecordSection variant="panel" :title="t('financeBank.reconcile.summary')" data-testid="finance-bank-reconcile-summary">
        <div class="grid gap-4">
          <dl class="grid gap-2 text-sm">
            <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.columns.residual') }}</dt><dd><Money :amount="page.line.amount_residual" :currency="page.currency" /></dd></div>
            <div class="flex items-center justify-between gap-3"><dt class="text-muted">{{ t('financeBank.reconcile.selected', { count: page.selected.length }, page.selected.length) }}</dt><dd data-testid="finance-bank-selected-total"><Money :amount="page.selectedSum" :currency="page.currency" /></dd></div>
            <div class="flex items-center justify-between gap-3 font-semibold text-highlighted"><dt>{{ t('financeBank.reconcile.difference') }}</dt><dd data-testid="finance-bank-difference-total"><Money :amount="page.difference" :currency="page.currency" /></dd></div>
            <div v-if="page.companyDifference !== null && page.companyCurrency !== page.currency" class="flex items-center justify-between gap-3 text-highlighted"><dt>{{ t('financeBank.reconcile.differenceCompany', { currency: page.companyCurrency }) }}</dt><dd data-testid="finance-bank-difference-company"><Money :amount="page.companyDifference" :currency="page.companyCurrency" /></dd></div>
          </dl>
          <ul v-if="page.openItems.length" class="grid gap-1 text-xs text-muted" data-testid="finance-bank-items-open">
            <li v-for="item in page.openItems" :key="item.id" :data-testid="`finance-bank-item-open-${item.id}`">
              <i18n-t keypath="financeBank.reconcile.itemStaysOpen" tag="span">
                <template #entry><bdi>{{ entryOf(item.id) }}</bdi></template>
                <template #amount><Money :amount="item.open_residual" :currency="item.currency" /></template>
              </i18n-t>
            </li>
          </ul>
          <p v-if="page.previewing" class="text-xs text-muted" role="status" data-testid="finance-bank-reconcile-previewing">{{ t('financeBank.reconcile.previewing') }}</p>
          <UAlert v-if="page.previewError" role="alert" color="error" variant="subtle" :title="page.previewError" data-testid="finance-bank-reconcile-preview-error" />
          <div v-if="page.leftover" class="grid gap-4" data-testid="finance-bank-writeoff">
            <UAlert color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t(page.accountOnly ? 'financeBank.reconcile.accountOnlyHint' : 'financeBank.reconcile.writeOffHint')" data-testid="finance-bank-writeoff-hint" />
            <UFormField v-if="!page.accountOnly" :label="t('financeBank.reconcile.writeOffMode')" name="finance-bank-writeoff-mode">
              <USelect id="finance-bank-writeoff-mode" v-model="page.writeOff.mode" class="w-full" :items="modeItems" :disabled="!page.hydrated || page.pending" data-testid="finance-bank-writeoff-mode" />
            </UFormField>
            <template v-if="page.writeOff.mode === 'rule' && !page.accountOnly">
              <UFormField :label="t('financeBank.reconcile.rule')" name="finance-bank-writeoff-rule" :help="page.rulesQuery.error ? undefined : rulesHelp" required>
                <UAlert v-if="page.rulesQuery.error" role="alert" color="error" variant="subtle" :title="t('financeBank.reconcile.rulesError')" data-testid="finance-bank-writeoff-rules-error">
                  <template #actions><UButton color="neutral" variant="outline" size="sm" :label="t('financeBank.reconcile.rulesRetry')" @click="page.rulesQuery.refetch()" /></template>
                </UAlert>
                <USelectMenu
                  v-else
                  id="finance-bank-writeoff-rule"
                  v-model:search-term="page.ruleSearch"
                  :model-value="page.writeOff.ruleId ?? undefined"
                  class="w-full"
                  :items="ruleItems"
                  value-key="value"
                  :ignore-filter="true"
                  :loading="page.rulesQuery.isFetching"
                  :placeholder="t(page.rulesQuery.isLoading ? 'financeBank.reconcile.rulesLoading' : 'financeBank.reconcile.rulePlaceholder')"
                  :search-input="{ placeholder: t('app.search') }"
                  :disabled="!page.hydrated || page.pending"
                  data-testid="finance-bank-writeoff-rule"
                  @update:model-value="value => page.chooseRule((value as number | undefined) ?? null)"
                />
              </UFormField>
            </template>
            <template v-else>
              <UFormField :label="t('financeBank.reconcile.writeOffAccount')" name="finance-bank-writeoff-account" required>
                <AccountPicker id="finance-bank-writeoff-account" v-model="page.writeOff.accountId" :allow="canWriteOffTo" :placeholder="t('financeBank.reconcile.accountPlaceholder')" :disabled="!page.hydrated || page.pending" />
              </UFormField>
              <UFormField :label="t('financeBank.reconcile.writeOffLabel')" name="finance-bank-writeoff-label">
                <UInput id="finance-bank-writeoff-label" v-model="page.writeOff.label" class="w-full" maxlength="255" :disabled="!page.hydrated || page.pending" />
              </UFormField>
            </template>
          </div>
          <SharedInlineConfirm v-if="page.confirming" :title="t('financeBank.reconcile.confirm')" :description="t('financeBank.reconcile.confirmHint')" :confirm-label="t('financeBank.reconcile.action')" color="primary" :pending="page.pending" :disabled="!page.hydrated || !page.balanced" @confirm="page.submit()" @cancel="page.confirming = false" />
          <div v-else class="flex flex-wrap items-center justify-between gap-3">
            <p v-if="reviewHint" class="text-xs text-muted" data-testid="finance-bank-reconcile-hint">{{ t(reviewHint) }}</p>
            <UButton class="ms-auto" color="primary" icon="i-lucide-link" :disabled="!page.hydrated || !page.balanced" :label="t('financeBank.reconcile.review')" data-testid="finance-bank-reconcile-review" @click="page.confirming = true" />
          </div>
        </div>
      </SharedRecordSection>
    </template>
  </template>
</template>
