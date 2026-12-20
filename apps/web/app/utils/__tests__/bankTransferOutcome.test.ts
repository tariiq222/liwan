import { describe, expect, it, vi } from 'vitest'
import { resolve } from 'node:path'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as invoiceDocument from '@liwan/commercial-ui/app/utils/invoiceDocument'
import * as subscription from '../subscription'
import * as cardPayment from '../cardPayment'
import { bankTransferOutcome, invoiceDueOn, invoiceWantsTransfer, refusalKey, transferClaimState, transferNotice } from '../subscription'

/**
 * The customer invoice page asks the control plane where to transfer while an invoice is unpaid. Three answers must
 * stay distinguishable — instructions, "the vendor has not set an account yet" (409 `bank_account_unavailable`), and a
 * real failure. The page used to swallow every error with `catch { return null }`, which showed a customer nothing at
 * all when the request was actually broken.
 */
const page = resolve(import.meta.dirname, '../../pages/subscription/invoices/[id].vue')

const instructions = {
  reference: 'INV-1001', amount_minor: 9900, currency: 'SAR', exponent: 2,
  bank: { account_name: 'Example', account_number: '123', iban: 'SA4420000001234567891234', instructions_ar: 'حوّل', instructions_en: 'Transfer' },
}
const refuse = (code: string) => ({ data: { code } })

describe('bank-transfer instructions on an invoice', () => {
  it('is asked for only by a permitted reader of an issued invoice', () => {
    expect(invoiceWantsTransfer(true, { status: 'issued' })).toBe(true)
    expect(invoiceWantsTransfer(true, { status: 'paid' })).toBe(false)
    expect(invoiceWantsTransfer(false, { status: 'issued' })).toBe(false)
    expect(invoiceWantsTransfer(true, null)).toBe(false)
  })

  it('shows the instructions when the request resolves', () => {
    const outcome = bankTransferOutcome(true, { instructions })
    expect(outcome).toEqual({ kind: 'instructions', instructions })
  })

  it('reads a 409 bank_account_unavailable as "not configured", never as a failure', () => {
    expect(bankTransferOutcome(true, { cause: refuse('bank_account_unavailable') })).toEqual({ kind: 'unavailable' })
  })

  it('reports any other refusal as a failure instead of swallowing it', () => {
    for (const cause of [refuse('forbidden'), refuse('not_found'), new Error('network'), { status: 500 }])
      expect(bankTransferOutcome(true, { cause }).kind, JSON.stringify(cause)).toBe('failed')
  })

  it('asks for nothing, and so shows neither note, when the invoice is not issued', () => {
    expect(bankTransferOutcome(false, {})).toEqual({ kind: 'not_requested' })
  })

  it('treats a resolved-but-empty answer as "not configured" rather than a crash', () => {
    expect(bankTransferOutcome(true, { instructions: null })).toEqual({ kind: 'unavailable' })
  })

  it('turns each answer into exactly one thing the page shows', () => {
    // The page renders `transferNotice(outcome)`, so this is the decision itself, not a reading of the page's source.
    expect(transferNotice(bankTransferOutcome(true, { instructions }))).toBe('none')
    expect(transferNotice(bankTransferOutcome(true, { cause: refuse('bank_account_unavailable') }))).toBe('unavailable')
    expect(transferNotice(bankTransferOutcome(true, { cause: refuse('forbidden') }))).toBe('failed')
    expect(transferNotice(bankTransferOutcome(true, { cause: new Error('network') }))).toBe('failed')
    expect(transferNotice(bankTransferOutcome(false, {}))).toBe('none')
  })
})

/**
 * Renders the real invoice page twice from one fetch, the way Nuxt does: the server runs the fetcher and stores its return
 * value; the client reuses that payload and never runs the fetcher. A notice held outside the payload would show on the
 * server and vanish on the client.
 */
const invoice = {
  number: 'INV-1001', status: 'issued', tax_label: null,
  lines: [{ key: 'plan', kind: 'plan', description: 'Plan', quantity: 1, amount: { currency: 'SAR', exponent: 2, minor: 9900 } }],
  subtotal: { currency: 'SAR', exponent: 2, minor: 9900 }, tax: { currency: 'SAR', exponent: 2, minor: 0 }, total: { currency: 'SAR', exponent: 2, minor: 9900 },
}

async function renderPage(bankTransfer: () => Promise<unknown>, payload: Record<string, unknown>, reuse: boolean) {
  const api = { invoice: vi.fn(async () => invoice), bankTransfer: vi.fn(bankTransfer) }
  const asyncData = async (key: string | (() => string), fetcher: () => Promise<unknown>) => {
    const name = typeof key === 'function' ? key() : key
    if (!reuse) payload[name] = await fetcher()
    return { data: Vue.ref(payload[name]), error: Vue.ref(undefined), pending: Vue.ref(false), refresh: () => {} }
  }
  const component = loadShared(page, {
    messages: { 'subscription.bankTransfer.error': 'transfer failed', 'subscription.bankTransfer.unavailable': 'transfer unavailable' },
    globals: { useAsyncData: asyncData, useRoute: () => ({ path: '/subscription/invoices/inv-1', params: { id: 'inv-1' } }), definePageMeta: () => {} },
    modules: {
      '@/composables/useSubscription': { useSubscriptionApi: () => api, useCustomerCapabilities: () => ({ can: () => true }) },
      '@/utils/subscription': subscription,
      '@/utils/cardPayment': cardPayment,
      '@liwan/commercial-ui/app/utils/invoiceDocument': invoiceDocument,
    },
  })
  const slotted = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
  const app = Vue.createSSRApp(component)
  app.config.warnHandler = () => {}
  for (const [tag, stub] of Object.entries({ ...DEFAULT_STUBS, SharedRecordPage: slotted, SharedRecordSection: slotted, SharedInvoiceLines: slotted, SharedForbiddenState: slotted })) app.component(tag, stub)
  return { html: await renderToString(app), api }
}

describe('the invoice page shows the transfer notice from the server payload alone', () => {
  const cases = [
    ['a 409 bank_account_unavailable', async () => { throw refuse('bank_account_unavailable') }, 'bank-transfer-unavailable', 'bank-transfer-error'],
    ['any other failure', async () => { throw new Error('network') }, 'bank-transfer-error', 'bank-transfer-unavailable'],
  ] as const

  for (const [name, bankTransfer, shown, hidden] of cases) {
    it(`keeps the notice for ${name} when the client reuses the payload and the fetcher does not run`, async () => {
      const payload: Record<string, unknown> = {}
      const server = await renderPage(bankTransfer, payload, false)
      expect(server.html).toContain(`data-testid="${shown}"`)
      expect(server.html).not.toContain(`data-testid="${hidden}"`)
      const client = await renderPage(bankTransfer, payload, true)
      expect(client.api.bankTransfer).not.toHaveBeenCalled()
      expect(client.html).toContain(`data-testid="${shown}"`)
      expect(client.html).not.toContain(`data-testid="${hidden}"`)
    })
  }

  it('shows the instructions, and no notice, when the transfer details resolve', async () => {
    const payload: Record<string, unknown> = {}
    await renderPage(async () => instructions, payload, false)
    const client = await renderPage(async () => instructions, payload, true)
    expect(client.html).toContain('data-testid="bank-transfer"')
    expect(client.html).toContain('INV-1001')
    expect(client.html).not.toContain('data-testid="bank-transfer-unavailable"')
    expect(client.html).not.toContain('data-testid="bank-transfer-error"')
  })
})

describe('the customer claim on the invoice page', () => {
  const claim = { value_date: '2026-11-10', sender_reference: 'Ahmed', claimed_at: '2026-11-11T09:00:00.000Z' }

  it('shows the instructions alone until a claim exists, then "awaiting confirmation since" the first claim', () => {
    expect(transferClaimState(null, 'en')).toEqual({ stage: 'instructions' })
    expect(transferClaimState(claim, 'en')).toEqual({ stage: 'awaiting', since: 'Nov 11, 2026', valueDate: 'Nov 10, 2026', reference: 'Ahmed' })
    expect(transferClaimState({ ...claim, sender_reference: null }, 'en')).toMatchObject({ reference: null })
  })

  it('explains the refusals of a claim with its own messages', () => {
    expect(refusalKey('transfer_review_pending')).toBe('subscription.bankTransfer.review.pending')
    for (const code of ['value_date_in_future', 'value_date_before_invoice', 'invalid_value_date', 'invoice_not_payable'])
      expect(refusalKey(code)).toBe(`subscription.bankTransfer.claim.${code}`)
  })

  it('renders the awaiting section, and the claim form only for a manager', async () => {
    const messages = { 'subscription.bankTransfer.claim.awaiting': 'awaiting {date}' }
    const render = async (can: boolean) => {
      const api = { invoice: vi.fn(async () => invoice), bankTransfer: vi.fn(async () => ({ ...instructions, claim })), claimBankTransfer: vi.fn() }
      const asyncData = async (key: string | (() => string), fetcher: () => Promise<unknown>) => ({ data: Vue.ref(await fetcher()), error: Vue.ref(undefined), pending: Vue.ref(false), refresh: () => {} })
      const component = loadShared(page, { messages, globals: { useAsyncData: asyncData, useRoute: () => ({ path: '/subscription/invoices/inv-1', params: { id: 'inv-1' } }), definePageMeta: () => {} },
        modules: { '@/composables/useSubscription': { useSubscriptionApi: () => api, useCustomerCapabilities: () => ({ can: (capability: string) => capability === 'billing.read' || can }) }, '@/utils/subscription': subscription, '@/utils/cardPayment': cardPayment, '@liwan/commercial-ui/app/utils/invoiceDocument': invoiceDocument } })
      const slotted = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
      const app = Vue.createSSRApp(component)
      app.config.warnHandler = () => {}
      for (const [tag, stub] of Object.entries({ ...DEFAULT_STUBS, SharedRecordPage: slotted, SharedRecordSection: slotted, SharedInvoiceLines: slotted, SharedForbiddenState: slotted })) app.component(tag, stub)
      return renderToString(app)
    }
    const manager = await render(true)
    expect(manager).toContain('data-testid="bank-transfer-awaiting"')
    expect(manager).toContain('data-testid="bank-transfer-claim"')
    const reader = await render(false)
    expect(reader).toContain('data-testid="bank-transfer-awaiting"')
    expect(reader).not.toContain('data-testid="bank-transfer-claim"')
  })
})

describe('a transfer recorded with a receipt, and the due date a rejection moves', () => {
  const claim = { value_date: '2026-11-10', sender_reference: 'Ahmed', claimed_at: '2026-11-11T09:00:00.000Z' }
  async function render(answer: Record<string, unknown>, invoiceOverride: Record<string, unknown> = {}, orderAnswer: Record<string, unknown> = { customer_cancellable: true }) {
    const api = { invoice: vi.fn(async () => ({ ...invoice, ...invoiceOverride })), bankTransfer: vi.fn(async () => ({ ...instructions, claim: null, transfer_under_review: false, ...answer })), claimBankTransfer: vi.fn(), cancelOrder: vi.fn(), order: vi.fn(async () => orderAnswer) }
    const asyncData = async (_key: string | (() => string), fetcher: () => Promise<unknown>) => ({ data: Vue.ref(await fetcher()), error: Vue.ref(undefined), pending: Vue.ref(false), refresh: () => {} })
    const component = loadShared(page, { messages: { 'subscription.bankTransfer.review.title': 'review title', 'subscription.invoices.dueBy': 'pay by {date}' }, globals: { useAsyncData: asyncData, useRoute: () => ({ path: '/subscription/invoices/inv-1', params: { id: 'inv-1' } }), definePageMeta: () => {} },
      modules: { '@/composables/useSubscription': { useSubscriptionApi: () => api, useCustomerCapabilities: () => ({ can: () => true }) }, '@/utils/subscription': subscription, '@/utils/cardPayment': cardPayment, '@liwan/commercial-ui/app/utils/invoiceDocument': invoiceDocument } })
    const slotted = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
    const app = Vue.createSSRApp(component)
    app.config.warnHandler = () => {}
    for (const [tag, stub] of Object.entries({ ...DEFAULT_STUBS, SharedRecordPage: slotted, SharedRecordSection: slotted, SharedInvoiceLines: slotted, SharedForbiddenState: slotted })) app.component(tag, stub)
    return renderToString(app)
  }

  it('says the receipt is under review and offers no claim form, with nothing the sales team typed', async () => {
    const html = await render({ transfer_under_review: true })
    expect(html).toContain('data-testid="bank-transfer-review"')
    expect(html).toContain('review title')
    expect(html).not.toContain('data-testid="bank-transfer-claim"')
    expect(html).not.toContain('data-testid="bank-transfer-awaiting"')
    // The money has been handed over: the account details are no longer offered.
    expect(html).not.toContain('data-testid="bank-transfer"')
    expect(html).not.toContain('BANK-REF')
  })

  it('says the receipt is under review even when the vendor has no bank account configured (the details come back with a null bank)', async () => {
    const html = await render({ bank: null, transfer_under_review: true })
    expect(html).toContain('data-testid="bank-transfer-review"'); expect(html).not.toContain('data-testid="bank-transfer"'); expect(html).not.toContain('data-testid="bank-transfer-claim"')
  })

  it('keeps the claim form and says nothing of a review when no receipt is waiting', async () => {
    const html = await render({})
    expect(html).not.toContain('data-testid="bank-transfer-review"')
    expect(html).toContain('data-testid="bank-transfer-claim"')
  })

  it('shows the customer\'s own claim as before while no receipt is under review', async () => {
    expect(await render({ claim })).toContain('data-testid="bank-transfer-awaiting"')
  })

  it('says an unpaid AI top-up stops nothing and voids itself, and offers its cancellation; an ordinary invoice says none of it', async () => {
    const line = (kind: string) => ({ key: kind, kind, description: kind, quantity: 1, amount: { currency: 'SAR', exponent: 2, minor: 100 } })
    const topup = await render({}, { order_id: 'order-t', lines: [line('ai_topup'), line('tax')] })
    expect(topup).toContain('data-testid="topup-unpaid"'); expect(topup).toContain('subscription.invoices.topup.title'); expect(topup).toContain('data-testid="topup-cancel"'); expect(topup).toContain('data-testid="topup-pay"')
    const ordinary = await render({}, { lines: [line('base'), line('tax')] })
    expect(ordinary).not.toContain('topup-unpaid'); expect(ordinary).not.toContain('topup-cancel'); expect(ordinary).not.toContain('topup-pay')
    // The control plane decides who may cancel: no cancel button when it says no.
    const refused = await render({}, { order_id: 'order-t', lines: [line('ai_topup')] }, { customer_cancellable: false })
    expect(refused).toContain('topup-unpaid'); expect(refused).not.toContain('topup-cancel')
    // Paid, it is just an invoice.
    expect(await render({}, { status: 'paid', lines: [line('ai_topup')] })).not.toContain('topup-unpaid')
  })

  it('shows only the review notice when the customer\'s own claim and a recorded receipt both exist', async () => {
    const html = await render({ claim, transfer_under_review: true })
    expect(html).toContain('data-testid="bank-transfer-review"')
    expect(html).not.toContain('data-testid="bank-transfer-awaiting"'); expect(html).not.toContain('data-testid="bank-transfer-claim"'); expect(html).not.toContain('data-testid="bank-transfer"')
  })

  it('shows the due date the control plane states, on the Riyadh calendar, only for an issued invoice', async () => {
    // 22:30 UTC on the 21st is already the 22nd in Riyadh.
    expect(invoiceDueOn({ status: 'issued', due_at: '2026-12-21T22:30:00.000Z' }, 'en')).toBe('Dec 22, 2026')
    expect(invoiceDueOn({ status: 'paid', due_at: '2026-12-21T22:30:00.000Z' }, 'en')).toBe('')
    expect(invoiceDueOn({ status: 'issued', due_at: null }, 'en')).toBe('')
    expect(invoiceDueOn(null, 'en')).toBe('')
    expect(await render({}, { due_at: '2026-12-21T22:30:00.000Z' })).toContain('data-testid="invoice-due"')
    // While a recorded transfer waits for finance there is nothing to pay by a date.
    expect(await render({ transfer_under_review: true }, { due_at: '2026-12-21T22:30:00.000Z' })).not.toContain('data-testid="invoice-due"')
    expect(await render({}, { due_at: null })).not.toContain('data-testid="invoice-due"')
  })
})
