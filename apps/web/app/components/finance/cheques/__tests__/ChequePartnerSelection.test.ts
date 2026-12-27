import { resolve } from 'node:path'
import type { FinanceCheque } from '@liwan/contracts'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { renderToString } from '@vue/server-renderer'
import { expect, it, vi } from 'vitest'
import { createSSRApp, defineComponent, h, reactive, ref } from 'vue'
import * as chequeModel from '../chequeModel'
import * as paymentModel from '../../payments/paymentModel'
import * as invoiceKinds from '../../invoices/invoiceKinds'
import * as amount from '../../invoices/formatAmount'
import * as financeErrors from '../../financeErrors'
import * as invoiceErrors from '../../invoices/invoiceErrors'
import { ApiError } from '../../../../composables/useApi'

it('shows the saved required partner even with no available options and keeps it locked', async () => {
  const mutation = () => ({ isPending: ref(false), mutateAsync: vi.fn() })
  const empty = defineComponent({ render: () => null })
  let pickerProps: Record<string, unknown> = {}
  const picker = defineComponent({
    props: ['modelValue', 'known', 'disabled'],
    setup: props => () => { pickerProps = { ...props }; return h('span', props.known?.name) },
  })
  const ChequeForm = loadShared(resolve(import.meta.dirname, '../ChequeForm.vue'), {
    globals: { reactive, useAccess: () => ({ can: () => false }) },
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/finance/useFinanceInvoices': {
        useFinanceInvoicesByIds: () => ref({ records: [], error: null }),
        useFinanceOpenInvoices: () => ({ data: ref(null), isFetching: ref(false) }),
      },
      '@/composables/finance/useFinanceCheques': {
        useCreateFinanceCheque: mutation, usePatchFinanceCheque: mutation, useSetupChequeJournal: mutation,
        useFinanceChequeSummary: () => ({ data: ref(null) }),
      },
      '@/composables/finance/useFinancePayments': {
        useFinancePaymentJournals: () => ({ data: ref([]) }),
        useFinancePaymentWithholdingCheck: () => ref({ state: 'idle', preview: null }),
      },
      '@/composables/finance/useFinanceSettings': { useFinanceSettings: () => ({ data: ref(null) }) },
      '../financeErrors': financeErrors, '../invoices/invoiceErrors': invoiceErrors,
      '../invoices/PartnerPicker.vue': { __esModule: true, default: picker }, '../invoices/invoiceKinds': invoiceKinds,
      '../invoices/formatAmount': amount, '../payments/PaymentWithholdingPreview.vue': { __esModule: true, default: empty },
      '../payments/paymentModel': paymentModel, './chequeModel': chequeModel,
    },
  })
  const app = createSSRApp(ChequeForm, { cheque: {
    id: 44, payment_type: 'inbound', partner: { id: 20, name: 'Saved customer' },
    amount: 100, date: '2026-01-01', journal: { id: 8, name: 'Bank' },
    cheque_number: '123', cheque_bank_name: 'Bank', maturity_date: null, memo: '',
  } as unknown as FinanceCheque })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['UInput', 'UTextarea', 'USelect', 'UAlert', 'UButton', 'SharedDateField', 'SharedUnsavedChanges']) app.component(name, empty)
  const html = await renderToString(app)
  expect(html).toContain('Saved customer')
  expect(pickerProps).toMatchObject({ modelValue: 20, known: { id: 20, name: 'Saved customer' }, disabled: true })
})
