import type { StatementInvoice, StatementPayableInvoice, StatementPayment } from '@liwan/contracts'

export const statementAddress = { id: 3, token: 'tok-3' }

export const statementInvoices: StatementInvoice[] = [
  { id: 12, number: 'INV/2026/0012', date: '2026-10-01', due_date: '2026-10-31', currency: 'SAR', amount_total: 16905, credit: 1905, amount_due: 15000, status: 'payable', overdue: true },
  { id: 11, number: 'INV/2026/0011', date: '2026-09-15', due_date: '2026-10-15', currency: 'SAR', amount_total: 3000, credit: 3000, amount_due: 0, status: 'covered', overdue: false },
  { id: 13, number: 'INV/2026/0013', date: '2026-11-01', due_date: '2026-12-31', currency: 'SAR', amount_total: 8000, credit: 0, amount_due: 3000, status: 'processing', overdue: false },
  { id: 9, number: 'INV/2026/0009', date: '2026-08-01', due_date: null, currency: 'SAR', amount_total: 500, credit: 0, amount_due: 0, status: 'paid', overdue: false },
]

export const statementPayments: StatementPayment[] = [
  { reference: 'PAY/2026/0004', date: '2026-10-05', kind: 'payment', amount: 5000, currency: 'SAR', online: true, invoice_numbers: ['INV/2026/0013'] },
  { reference: 'PAY/2026/0002', date: '2026-09-12', kind: 'refund', amount: 200, currency: 'SAR', online: false, invoice_numbers: [] },
]

export const statementPayable: StatementPayableInvoice = {
  id: 12,
  merchant: 'ليوان',
  company_contact: { phone: '+966110000000', email: 'billing@liwan.example' },
  company_vat: '300000000000003',
  company_registry: '1010000001',
  number: 'INV/2026/0012',
  due_date: '2026-10-31',
  currency: 'SAR',
  amount_untaxed: 14700,
  amount_tax: 2205,
  amount_total: 16905,
  tax_applies: true,
  credit: 1905,
  settleable: false,
  amount_due: 15000,
  amount_paid: 0,
  status: 'payable',
  receipt: null,
  last_attempt_failed: false,
  options: [
    { provider_id: 7, provider: 'moyasar', method_id: 11, method: 'card', method_name: 'بطاقة بنكية' },
    { provider_id: 7, provider: 'moyasar', method_id: 12, method: 'mada', method_name: 'مدى' },
  ],
}
