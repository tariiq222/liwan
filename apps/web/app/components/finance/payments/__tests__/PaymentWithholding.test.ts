import type { FinancePaymentWithholdingBlocker, FinancePaymentWithholdingLine, FinancePaymentWithholdingPreview } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { formatAmount } from '../../invoices/formatAmount'
import PaymentWithholdingLines from '../PaymentWithholdingLines.vue'
import PaymentWithholdingPreview from '../PaymentWithholdingPreview.vue'

const row = (kind: 'D' | 'G', stage: FinancePaymentWithholdingLine['stage'], amount = 50): FinancePaymentWithholdingLine =>
  ({ tax: { id: kind === 'D' ? 31 : 32, name: `WHT ${kind}` }, kind, base: 1000, amount, currency: 'SAR', stage })
const details = { invoice_ids: [], lines: {}, setup: [], full_amount: null, partner_ids: [] }
const blocker = (code: FinancePaymentWithholdingBlocker['code'], over: Partial<FinancePaymentWithholdingBlocker['details']> = {}): FinancePaymentWithholdingBlocker => ({ code, details: { ...details, ...over } })
const BILLS = [{ id: 10, name: 'BILL/1', move_type: 'in_invoice', state: 'posted', partner: { id: 1, name: 'Vendor' }, currency: 'SAR', amount_residual: 1000 }, { id: 11, name: 'BILL/2', move_type: 'in_invoice', state: 'posted', partner: { id: 1, name: 'Vendor' }, currency: 'SAR', amount_residual: 500 }] as const

afterEach(() => vi.unstubAllGlobals())

function withStubs(app: ReturnType<typeof createSSRApp>) {
  return app
    .component('SharedSubCard', defineComponent({ setup: (_p, { slots }) => () => h('li', slots.default?.()) }))
    .component('SharedStatusBadge', defineComponent({ props: ['label', 'tone'], setup: p => () => h('b', { 'data-badge': p.label, 'data-tone': p.tone }) }))
    .component('SharedFormSection', defineComponent({ props: ['title'], setup: (p, { slots }) => () => h('section', { 'data-section': p.title }, slots.default?.()) }))
    .component('UAlert', defineComponent({ props: ['title'], setup: (p, { slots }) => () => h('div', { 'data-alert': p.title }, [slots.description?.(), slots.actions?.()]) }))
    .component('UButton', defineComponent({ props: ['label', 'to'], setup: p => () => h('a', { 'data-button': p.label, 'data-to': JSON.stringify(p.to) }) }))
}

async function renderLines(props: Record<string, unknown>) {
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: ref('en') }))
  vi.stubGlobal('computed', computed)
  return await renderToString(withStubs(createSSRApp(PaymentWithholdingLines, props as never)))
}

async function renderPreview(props: Record<string, unknown>) {
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: ref('en') }))
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useRoute', () => ({ fullPath: '/finance/payments/new?invoice_ids=10' }))
  return await renderToString(withStubs(createSSRApp(PaymentWithholdingPreview, { state: 'ready', error: null, invoices: BILLS, canManageInvoices: true, canReadTaxes: true, canManageTaxes: true, ...props } as never)))
}

const PREVIEW = (over: Partial<FinancePaymentWithholdingPreview> = {}): FinancePaymentWithholdingPreview => ({ amount: 1000, net_amount: 950, currency: 'SAR', withholding_lines: [row('D', 'estimated')], blockers: [], ...over })

describe('PaymentWithholdingLines', () => {
  it('shows the server amounts and each row with who bears it and its stage, never a computed total', async () => {
    const html = await renderLines({ amount: 1000, netAmount: 950, currency: 'SAR', lines: [row('D', 'posted'), row('G', 'estimated', 52.63)] })
    expect(html).toContain('data-testid="finance-payment-withholding-gross"')
    for (const amount of [1000, 950, 52.63]) expect(html).toContain(formatAmount(amount))
    expect(html).toContain('data-badge="financeDocuments.payments.withholding.kind.D"')
    expect(html).toContain('data-badge="financeDocuments.payments.withholding.kind.G"')
    expect(html).toContain('data-badge="financeDocuments.payments.withholding.stage.posted"')
    expect(html).toContain('data-badge="financeDocuments.payments.withholding.stage.estimated"')
    expect(html).toContain('finance-payment-withholding-estimate-note')
    expect(html).not.toContain('finance-payment-withholding-reversed-note')
  })

  it('says a payment whose rows are all reversed was cancelled and shows no net amount as received', async () => {
    const html = await renderLines({ amount: 1000, netAmount: 1000, currency: 'SAR', lines: [row('D', 'reversed')] })
    expect(html).toContain('finance-payment-withholding-reversed-note')
    expect(html).toContain('finance-payment-withholding-gross')
    expect(html).not.toContain('finance-payment-withholding-net')
    expect(html).not.toContain('finance-payment-withholding-estimate-note')
  })

  it('keeps the net amount when only some rows were reversed', async () => {
    const html = await renderLines({ amount: 1000, netAmount: 950, currency: 'SAR', lines: [row('D', 'posted'), row('G', 'reversed')] })
    expect(html).toContain('finance-payment-withholding-net')
    expect(html).not.toContain('finance-payment-withholding-reversed-note')
  })
})

describe('PaymentWithholdingPreview', () => {
  it('renders nothing for a payment that withholds nothing', async () => {
    expect(await renderPreview({ preview: PREVIEW({ withholding_lines: [] }) })).not.toContain('data-section')
    expect(await renderPreview({ preview: null })).not.toContain('data-section')
  })

  it('shows the previewed gross, net and rows', async () => {
    const html = await renderPreview({ preview: PREVIEW() })
    expect(html).toContain('data-section="financeDocuments.payments.withholding.title"')
    expect(html).toContain('finance-payment-withholding-net')
    expect(html).not.toContain('finance-payment-withholding-blockers')
  })

  it('links only the bills the refusal names, with their uncovered lines, when the caller can edit bills', async () => {
    const html = await renderPreview({ preview: PREVIEW({ withholding_lines: [], blockers: [blocker('withholding_required', { invoice_ids: [11], lines: { 11: [0, 2] } })] }) })
    expect(html).toContain('finance-payment-withholding-blocker-withholding_required')
    expect(html).toContain('financeDocuments.payments.withholding.fix.withholding_required')
    expect(html).toContain('finance-payment-withholding-open-bill-11')
    expect(html).not.toContain('finance-payment-withholding-open-bill-10')
    expect(html).toContain('BILL/2')
    expect(html).toContain('returnTo')
  })

  it('tells a caller without the right to ask an authorized user and offers no link', async () => {
    const html = await renderPreview({
      preview: PREVIEW({ withholding_lines: [], blockers: [blocker('withholding_required', { invoice_ids: [10] }), blocker('withholding_setup_missing', { setup: ['tax_active'] })] }),
      canManageInvoices: false, canReadTaxes: false, canManageTaxes: false,
    })
    expect(html).toContain('financeDocuments.payments.withholding.fixNoRight')
    expect(html).toContain('financeDocuments.payments.withholding.setup.tax_active.fixNoRight')
    expect(html).not.toContain('data-button=')
  })

  it('maps each setup problem to its own remedy and links the archived taxes only to a tax manager', async () => {
    const setup = blocker('withholding_setup_missing', { invoice_ids: [10], setup: ['tax_active', 'withholding_sequence_id', 'tax_cash_basis_journal_id'] })
    const manager = await renderPreview({ preview: PREVIEW({ withholding_lines: [], blockers: [setup] }) })
    for (const problem of ['tax_active', 'withholding_sequence_id', 'tax_cash_basis_journal_id']) {
      expect(manager).toContain(`finance-payment-withholding-setup-${problem}`)
      expect(manager).toContain(`financeDocuments.payments.withholding.setup.${problem}.title`)
    }
    expect(manager).toContain('financeDocuments.payments.withholding.setup.tax_active.fix')
    expect(manager).toContain('finance-payment-withholding-open-taxes')
    expect(manager).toContain('&quot;archived&quot;:&quot;true&quot;')

    // A tax reader who cannot manage taxes is not told to activate anything, and the other two have no link at all.
    const reader = await renderPreview({ preview: PREVIEW({ withholding_lines: [], blockers: [setup] }), canManageTaxes: false })
    expect(reader).toContain('setup.tax_active.fixNoRight')
    expect(reader).not.toContain('finance-payment-withholding-open-taxes')
    const noTaxProblem = await renderPreview({ preview: PREVIEW({ withholding_lines: [], blockers: [blocker('withholding_setup_missing', { setup: ['withholding_sequence_id'] })] }) })
    expect(noTaxProblem).not.toContain('finance-payment-withholding-open-taxes')
    expect(noTaxProblem).toContain('setup.withholding_sequence_id.fix')
  })

  it('offers paying in full and keeping the first bill for a partial amount over several bills', async () => {
    const preview = PREVIEW({ withholding_lines: [], blockers: [blocker('withholding_split_required', { invoice_ids: [10, 11], full_amount: 1500 })] })
    const html = await renderPreview({ preview })
    expect(html).toContain('finance-payment-withholding-pay-in-full')
    expect(html).toContain('finance-payment-withholding-keep-first')
    const single = await renderPreview({ preview, invoices: [BILLS[0]] })
    expect(single).toContain('finance-payment-withholding-pay-in-full')
    expect(single).not.toContain('finance-payment-withholding-keep-first')
  })

  it('shows a failed preview with its retry and no figure', async () => {
    const html = await renderPreview({ state: 'failed', preview: null, error: new Error('x') })
    expect(html).toContain('finance-payment-withholding-error')
    expect(html).not.toContain('finance-payment-withholding-net')
  })

  it('shows no figure and no blocker while the answer for the body on screen has not arrived', async () => {
    // A preview handed in with a non-ready state is an old answer: it never reaches the screen.
    const html = await renderPreview({ state: 'checking', preview: PREVIEW({ blockers: [blocker('withholding_required')] }) })
    expect(html).not.toContain('finance-payment-withholding-net')
    expect(html).not.toContain('finance-payment-withholding-blockers')
    expect(html).not.toContain('data-section')
  })
})
