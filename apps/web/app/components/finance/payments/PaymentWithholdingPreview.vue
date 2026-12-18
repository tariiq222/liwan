<script setup lang="ts">
import type { FinancePaymentWithholdingBlocker, FinancePaymentWithholdingPreview } from '@liwan/contracts'
import type { PaymentWithholdingState } from '@/composables/finance/useFinancePayments'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import { invoiceRecordPath } from '../invoices/invoiceKinds'
import PaymentWithholdingLines from './PaymentWithholdingLines.vue'
import { blockerBills, type PayableInvoice } from './paymentModel'

// The payment form's withholding block: the server's preview of the amount paid and what the vendor receives, or, when
// the registration would be refused, the reasons with the way to fix each. It renders nothing for a payment that
// withholds nothing, so an ordinary payment form is unchanged. Figures show only for a settled answer to exactly the
// body on screen (`state` is `ready`); while the next answer loads the block stays in place without any figure, and a
// failure shows its retry.
const props = defineProps<{
  state: PaymentWithholdingState
  preview: FinancePaymentWithholdingPreview | null
  error: unknown
  invoices: readonly PayableInvoice[]
  canManageInvoices: boolean
  canReadTaxes: boolean
  canManageTaxes: boolean
}>()
const emit = defineEmits<{ keepFirst: []; payInFull: [amount: number]; retry: [] }>()
const { t } = useI18n()
const route = useRoute()

const hasContent = computed(() => props.state === 'ready' && !!props.preview && (props.preview.withholding_lines.length > 0 || props.preview.blockers.length > 0))
// A block that was showing stays while the next answer loads, so the buttons in it do not jump away.
const held = ref(false)
watch(() => [props.state, hasContent.value] as const, ([state, content]) => {
  if (state === 'ready') held.value = content
  else if (state === 'off' || state === 'idle') held.value = false
}, { immediate: true })
const checking = computed(() => props.state === 'checking' && held.value)
const failed = computed(() => props.state === 'failed')
const visible = computed(() => failed.value || checking.value || hasContent.value)
const errorMessage = computed(() => props.error ? financeErrorMessage(props.error, financeErrorKey, t) : '')

// The three refusals a registration preview can carry have their own wording here; any other code falls back to the
// message every finance refusal has.
const KNOWN_BLOCKERS = ['withholding_required', 'withholding_setup_missing', 'withholding_split_required']
const blockerTitle = (blocker: FinancePaymentWithholdingBlocker) => KNOWN_BLOCKERS.includes(blocker.code)
  ? t(`financeDocuments.payments.withholding.blockers.${blocker.code}`)
  : t(financeErrorKey(blocker.code) ?? 'errors.generic')
// An archived tax is activated by a tax manager only; the other setup gaps cannot be fixed from a tax list at all.
const setupFixKey = (problem: FinancePaymentWithholdingBlocker['details']['setup'][number]) => problem === 'tax_active' && !props.canManageTaxes
  ? 'financeDocuments.payments.withholding.setup.tax_active.fixNoRight'
  : `financeDocuments.payments.withholding.setup.${problem}.fix`
const lineText = (lines: readonly number[]) => lines.map(index => t('financeDocuments.withholding.lineMark', { number: index + 1 })).join(' · ')
</script>

<template>
  <SharedFormSection v-if="visible" panel :title="t('financeDocuments.payments.withholding.title')" :description="t('financeDocuments.payments.withholding.hint')">
    <div class="grid gap-3" :aria-busy="checking" data-testid="finance-payment-withholding-preview">
      <p v-if="checking" class="text-sm text-muted" role="status" data-testid="finance-payment-withholding-updating">{{ t('financeDocuments.payments.withholding.checking') }}</p>
      <UAlert
        v-if="failed"
        role="alert"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="t('financeDocuments.payments.withholding.error')"
        :description="errorMessage"
        data-testid="finance-payment-withholding-error"
      >
        <template #actions>
          <UButton type="button" color="neutral" variant="outline" size="lg" :label="t('financeDocuments.payments.withholding.retry')" @click="emit('retry')" />
        </template>
      </UAlert>
      <template v-if="state === 'ready' && preview">
        <UAlert
          v-if="preview.blockers.length"
          role="alert"
          color="error"
          variant="subtle"
          icon="i-lucide-octagon-alert"
          :title="t('financeDocuments.payments.withholding.blockersTitle')"
          data-testid="finance-payment-withholding-blockers"
        >
          <template #description>
            <ul class="grid gap-3">
              <li v-for="blocker in preview.blockers" :key="blocker.code" class="grid gap-2" :data-testid="`finance-payment-withholding-blocker-${blocker.code}`">
                <p class="font-medium">{{ blockerTitle(blocker) }}</p>

                <template v-if="blocker.code === 'withholding_required'">
                  <p>{{ t(canManageInvoices ? 'financeDocuments.payments.withholding.fix.withholding_required' : 'financeDocuments.payments.withholding.fixNoRight') }}</p>
                  <div v-if="canManageInvoices" class="flex flex-wrap items-center gap-2">
                    <UButton
                      v-for="bill in blockerBills(blocker, invoices)"
                      :key="bill.id"
                      type="button"
                      color="neutral"
                      variant="outline"
                      size="lg"
                      icon="i-lucide-file-pen-line"
                      :to="{ path: invoiceRecordPath(bill.moveType, bill.id), query: { returnTo: route.fullPath } }"
                      :label="`${t('financeDocuments.payments.withholding.openBill')}: ${bill.name}${bill.lines.length ? ` (${lineText(bill.lines)})` : ''}`"
                      :data-testid="`finance-payment-withholding-open-bill-${bill.id}`"
                    />
                  </div>
                </template>

                <template v-else-if="blocker.code === 'withholding_setup_missing'">
                  <ul class="grid gap-2">
                    <li v-for="problem in blocker.details.setup" :key="problem" class="grid gap-1" :data-testid="`finance-payment-withholding-setup-${problem}`">
                      <p class="font-medium">{{ t(`financeDocuments.payments.withholding.setup.${problem}.title`) }}</p>
                      <p>{{ t(setupFixKey(problem)) }}</p>
                    </li>
                  </ul>
                  <div v-if="blocker.details.setup.includes('tax_active') && canManageTaxes && canReadTaxes" class="flex flex-wrap items-center gap-2">
                    <UButton
                      color="neutral"
                      variant="outline"
                      size="lg"
                      icon="i-lucide-archive-restore"
                      :to="{ path: '/settings/apps/finance/taxes', query: { kind: 'purchase', archived: 'true' } }"
                      :label="t('financeDocuments.payments.withholding.openTaxes')"
                      data-testid="finance-payment-withholding-open-taxes"
                    />
                  </div>
                </template>

                <template v-else-if="blocker.code === 'withholding_split_required'">
                  <p>{{ t('financeDocuments.payments.withholding.fix.withholding_split_required') }}</p>
                  <div class="flex flex-wrap items-center gap-2">
                    <UButton
                      v-if="blocker.details.full_amount !== null"
                      type="button"
                      color="neutral"
                      variant="outline"
                      size="lg"
                      icon="i-lucide-banknote"
                      :label="t('financeDocuments.payments.withholding.payInFull')"
                      data-testid="finance-payment-withholding-pay-in-full"
                      @click="emit('payInFull', blocker.details.full_amount)"
                    />
                    <UButton
                      v-if="invoices.length > 1"
                      type="button"
                      color="neutral"
                      variant="outline"
                      size="lg"
                      icon="i-lucide-split"
                      :label="t('financeDocuments.payments.withholding.keepFirst')"
                      data-testid="finance-payment-withholding-keep-first"
                      @click="emit('keepFirst')"
                    />
                  </div>
                </template>
              </li>
            </ul>
          </template>
        </UAlert>
        <PaymentWithholdingLines
          v-if="preview.withholding_lines.length"
          :amount="preview.amount"
          :net-amount="preview.net_amount"
          :currency="preview.currency"
          :lines="preview.withholding_lines"
        />
      </template>
    </div>
  </SharedFormSection>
</template>
