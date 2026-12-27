import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import type { PayableInvoice, PayableOrder, PayDocumentKind, StatementPayableInvoice } from '@liwan/contracts'
import * as pay from '../../../composables/paymentPay'
import { vueBindings } from '../../../../tests/vueBindings'

// One component compiled with its template for a server render. `bindings` stand in for its imports.
function compile(name: string, bindings: Record<string, unknown> = {}) {
  const filename = new URL(`../${name}.vue`, import.meta.url).pathname
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: name, inlineTemplate: true }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const base = { Vue, ...vueBindings, useHydrated: () => Vue.ref(true), useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }), ...pay, ...bindings }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  return new Function(...Object.keys(base), code)(...Object.values(base))
}

// The summary component rendered on the server, with the shared pieces stubbed to plain rows.
async function render(payable: pay.PayableDocument, kind: PayDocumentKind = 'invoice') {
  const component = compile('PayDocumentSummary', { PayCompanyContact: compile('PayCompanyContact') })
  // Mirrors PropertyRow.vue: empty fallback renders only when no default slot is provided and value is null/empty.
  const row = Vue.defineComponent({
    props: { label: { type: String, default: '' }, value: { type: [String, Number], default: null } },
    setup: (props, { slots, attrs }) => () => {
      const empty = !slots.default && (props.value === null || props.value === undefined || String(props.value).trim() === '')
      return Vue.h('div', { 'data-testid': attrs['data-testid'] }, [
        props.label,
        slots.default ? slots.default() : (empty ? 'states.noValue' : props.value),
      ])
    },
  })
  const app = Vue.createSSRApp(component, { kind, payable })
  app.component('SharedSubCard', Vue.defineComponent({ inheritAttrs: true, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) }))
    .component('SharedPropertyRow', row)
    .component('UButton', Vue.defineComponent({ props: ['label'], setup: (props, { attrs }) => () => Vue.h('button', attrs, props.label) }))
    .component('UIcon', Vue.defineComponent({ setup: () => () => Vue.h('span') }))
  return renderToString(app)
}

const invoice: PayableInvoice = {
  id: 2, merchant: 'ليوان', company_contact: { phone: '+966500000000', email: 'billing@liwan.sa' }, company_vat: '300000000000003', company_registry: '1010123456',
  number: 'INV/2026/0002', due_date: '2026-10-31', currency: 'SAR', amount_untaxed: 14700, amount_tax: 2205, amount_total: 16905, tax_applies: true, amount_due: 16905, amount_paid: 0,
  status: 'payable', options: [], receipt: null, last_attempt_failed: false,
}
// An unregistered company's document: no tax, and the server says tax does not apply.
const untaxed: PayableInvoice = { ...invoice, amount_untaxed: 16905, amount_tax: 0, tax_applies: false }

describe('PayDocumentSummary', () => {
  it('shows no total, untaxed or tax row for an untaxed document that is fully due', async () => {
    const html = await render(untaxed)
    expect(html).not.toContain('pay-total')
    expect(html).not.toContain('pay-untaxed')
    expect(html).not.toContain('pay-tax')
  })

  it('still shows the document total of an untaxed document paid in part', async () => {
    const html = await render({ ...untaxed, amount_due: 3000, amount_total: 8000 })
    expect(html).toContain('pay-total')
    expect(html).toContain('8,000.00')
    expect(html).not.toContain('pay-untaxed')
    expect(html).not.toContain('pay-tax')
  })

  it('shows the untaxed amount, the tax and the total of a taxed document paid in part', async () => {
    const html = await render({ ...invoice, amount_due: 3000 })
    expect(html).toContain('pay-untaxed')
    expect(html).toContain('pay-tax')
    expect(html).toContain('pay-total')
  })

  it('shows the untaxed amount and the tax but no total when a taxed document is fully due', async () => {
    const html = await render(invoice)
    expect(html).toContain('pay-untaxed')
    expect(html).toContain('pay-tax')
    expect(html).not.toContain('pay-total')
  })

  it('shows the tax rows at zero for a registered company whose document is zero-rated', async () => {
    const html = await render({ ...invoice, amount_untaxed: 16905, amount_tax: 0 })
    expect(html).toContain('pay-untaxed')
    expect(html).toContain('pay-tax')
  })

  it('keeps the tax rows of an older taxed document after the company stopped being registered', async () => {
    // The server answers tax_applies true because the document itself carries tax.
    const html = await render({ ...invoice, tax_applies: true })
    expect(html).toContain('pay-untaxed')
    expect(html).toContain('pay-tax')
  })

  it('follows tax_applies, not the tax amount, so a false flag hides the rows', async () => {
    const html = await render({ ...invoice, tax_applies: false })
    expect(html).not.toContain('pay-untaxed')
    expect(html).not.toContain('pay-tax')
  })

  it('shows the amount paid, receipt details and print action when paid, instead of 0.00 due', async () => {
    const html = await render({
      ...invoice,
      status: 'paid',
      amount_due: 0,
      amount_paid: 16905,
      receipt: { reference: 'TX-4001', paid_at: '2026-10-31T12:30:00Z', method: 'mada', method_name: 'مدى', amount: 16905 },
    })
    expect(html).toContain('payments.pay.amountPaid')
    expect(html).toContain('16,905.00')
    expect(html).toContain('pay-receipt')
    expect(html).toContain('TX-4001')
    expect(html).toContain('payments.pay.methodNames.mada')
    expect(html).toContain('payments.receipt.amount')
    expect(html).toContain('pay-print-receipt')
  })

  it('shows total amount_paid in the hero for multi-installment paid documents and resolves receipt.method over localized method_name', async () => {
    const html = await render({
      ...invoice,
      amount_total: 1000,
      amount_untaxed: 869.57,
      amount_tax: 130.43,
      amount_due: 0,
      amount_paid: 1000,
      status: 'paid',
      receipt: { reference: 'TX-4002', paid_at: '2026-10-31T12:30:00Z', method: 'card', method_name: 'بطاقة', amount: 600 },
    })
    expect(html).toMatch(/data-testid="pay-amount-due"[^>]*>1,000\.00/)
    expect(html).toContain('payments.pay.methodNames.card')
    expect(html).toContain('payments.receipt.lastAmount')
    expect(html).toContain('600.00')

    const unknownMethodHtml = await render({
      ...invoice,
      amount_due: 0,
      amount_paid: 16905,
      status: 'paid',
      receipt: { reference: 'TX-4003', paid_at: null, method: 'custom_pos', method_name: 'نقطة بيع', amount: 16905 },
    })
    expect(unknownMethodHtml).toContain('نقطة بيع')
  })

  it('shows the credit taken off an invoice opened from a statement beside its total, and no row without one', async () => {
    const lessCredit: StatementPayableInvoice = { ...invoice, credit: 1905, settleable: false, amount_due: 15000 }
    const html = await render(lessCredit)
    expect(html).toMatch(/data-testid="pay-amount-due"[^>]*>15,000\.00/)
    expect(html).toMatch(/data-testid="pay-credit".*1,905\.00/)
    expect(html).toContain('pay-total')
    expect(await render({ ...lessCredit, credit: 0, settleable: false, amount_due: 16905 })).not.toContain('pay-credit')
    expect(await render(invoice)).not.toContain('pay-credit')
  })

  it('confirms a net payment: what was paid, its receipt and the credit that covers the rest', async () => {
    const covered: StatementPayableInvoice = { ...invoice, credit: 1905, settleable: false, amount_due: 0, amount_paid: 15000, status: 'covered' }
    const html = await render({
      ...covered,
      receipt: { reference: 'TX-4004', paid_at: '2026-10-31T12:30:00Z', method: 'mada', method_name: 'مدى', amount: 15000 },
    })
    expect(html).toContain('payments.pay.amountPaid')
    expect(html).toMatch(/data-testid="pay-amount-due"[^>]*>15,000\.00/)
    expect(html).toMatch(/data-testid="pay-credit".*1,905\.00/)
    expect(html).toContain('TX-4004')
    expect(html).toContain('pay-print-receipt')
    const withoutPayment = await render({ ...covered, credit: 16905, settleable: false, amount_paid: 0 })
    expect(withoutPayment).toContain('payments.pay.amountDue')
    expect(withoutPayment).not.toContain('pay-receipt')
    expect(withoutPayment).not.toContain('pay-print-receipt')
  })

  it('shows VAT, commercial registry and merchant contact details when present', async () => {
    const html = await render(invoice)
    expect(html).toContain('pay-company-vat')
    expect(html).toContain('300000000000003')
    expect(html).toContain('pay-company-registry')
    expect(html).toContain('1010123456')
    expect(html).toContain('tel:+966500000000')
    expect(html).toContain('mailto:billing@liwan.sa')
  })

  it('leaves SharedPropertyRow slot-free when due_date or expires_at is null so the empty-value fallback renders', async () => {
    const invoiceHtml = await render({ ...invoice, due_date: null })
    expect(invoiceHtml).toMatch(/data-testid="pay-due-date"[^>]*>payments\.pay\.invoice\.deadlinestates\.noValue</)

    const { due_date: _dueDate, ...base } = invoice
    const orderHtml = await render({ ...base, number: 'S00021', expires_at: null, invoice: null }, 'order')
    expect(orderHtml).toMatch(/data-testid="pay-expires-at"[^>]*>payments\.pay\.order\.deadlinestates\.noValue</)
  })
})
