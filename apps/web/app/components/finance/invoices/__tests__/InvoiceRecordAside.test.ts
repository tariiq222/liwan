import type { FinanceInvoiceDetail } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import ar from '../../../../../i18n/locales/ar/finance-documents.json'
import en from '../../../../../i18n/locales/en/finance-documents.json'
import InvoiceRecordAside from '../InvoiceRecordAside.vue'
import { financeErrorKey } from '../invoiceErrors'
import type { InvoiceRecordState } from '../useInvoiceRecord'

const captured = vi.hoisted(() => ({ recordDate: null as string | null }))

vi.mock('../InvoiceZatcaPanel.vue', () => ({ default: { render: () => null } }))
vi.mock('../Money.vue', () => ({ default: { render: () => null } }))
vi.mock('../../schedule/FinanceScheduleSummary.vue', () => ({
  default: defineComponent({
    props: { recordDate: { type: String, default: null } },
    setup: (props) => {
      captured.recordDate = props.recordDate
      return () => h('div', { 'data-schedule-date': props.recordDate ?? '' })
    },
  }),
}))

afterEach(() => {
  captured.recordDate = null
  vi.unstubAllGlobals()
})

const billWithDifferentDates: FinanceInvoiceDetail = {
  id: 61,
  name: null,
  move_type: 'in_invoice',
  state: 'draft',
  payment_state: 'not_paid',
  partner: { id: 2, name: 'Vendor Co' },
  journal: { id: 3, name: 'Purchases' },
  date: '2026-10-01',
  invoice_date: '2026-09-10',
  invoice_date_due: '2026-10-10',
  payment_term: null,
  currency: 'SAR',
  amount_untaxed: 100,
  amount_tax: 0,
  amount_total: 100,
  amount_residual: 100,
  zatca_environment: null,
  ref: '',
  fiscal_position: null,
  debit_origin: null,
  credit_origin: null,
  reminder_email_missing: false,
  delivery: { status: 'not_sent', at: null, to: null, with_document: null },
  zatca: null,
  schedule: { auto_post: 'monthly', until: null, origin_id: 61, author: { id: 2, name: 'Manager' }, held: null },
  approval: {
    required: false,
    status: 'not_required',
    frozen: false,
    request_id: null,
    revision: null,
    document_revision: 1,
    allowed_actions: [],
    blocked_actions: [],
    steps: null,
    events: null,
    cycle: null,
    process_revision: null,
  },
  allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
  blocked_actions: [],
  lines: [],
}

describe('InvoiceRecordAside', () => {
  it('passes accounting date (invoice.date) rather than invoice_date to FinanceScheduleSummary', async () => {
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
    vi.stubGlobal('useAccess', () => ({ can: () => true }))

    const record = {
      invoice: billWithDifferentDates,
      actions: { can: () => true, offers: () => true, blockedReason: () => null, reasons: [] },
      scheduleTo: '/finance/purchases/bills/61/schedule',
      scheduleOriginTo: null,
      sourceOrderTo: null,
      debitOriginTo: null,
      creditOriginTo: null,
      busy: false,
    } as unknown as InvoiceRecordState

    const app = createSSRApp(InvoiceRecordAside, { record, moveType: 'in_invoice' })
    const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
    app.component('SharedPropertiesPanel', pass).component('SharedPropertyRow', pass)

    const html = await renderToString(app)
    expect(captured.recordDate).toBe('2026-10-01')
    expect(html).toContain('data-schedule-date="2026-10-01"')
  })

  it('renders a bill whose journal the caller may not read', async () => {
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
    vi.stubGlobal('useAccess', () => ({ can: () => true }))

    const record = {
      invoice: { ...billWithDifferentDates, journal: null },
      actions: { can: () => false, offers: () => false, blockedReason: () => null, reasons: [] },
      busy: false,
    } as unknown as InvoiceRecordState

    const app = createSSRApp(InvoiceRecordAside, { record, moveType: 'in_invoice' })
    const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
    app.component('SharedPropertiesPanel', pass).component('SharedPropertyRow', pass)

    await expect(renderToString(app)).resolves.toContain('data-schedule-date="2026-10-01"')
  })
})

const Panel = defineComponent({
  props: { title: { type: String, default: '' } },
  setup: (props, { slots }) => () => h('section', [props.title, slots.default?.()]),
})
const Row = defineComponent({
  props: { label: { type: String, default: '' }, value: { type: String, default: null } },
  setup: (props, { slots }) => () => h('div', [props.label, ': ', slots.default?.() ?? props.value]),
})

function renderDelivery(delivery: FinanceInvoiceDetail['delivery'], moveType: 'out_invoice' | 'in_invoice' = 'out_invoice') {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  const record = {
    invoice: { ...billWithDifferentDates, move_type: moveType, state: 'posted', delivery },
    actions: { can: () => false, offers: () => false, blockedReason: () => null, reasons: [] },
  } as unknown as InvoiceRecordState
  const app = createSSRApp(InvoiceRecordAside, { record, moveType })
  app.component('SharedPropertiesPanel', Panel).component('SharedPropertyRow', Row)
  return renderToString(app)
}

describe('InvoiceRecordAside, the mail to the customer', () => {
  it('shows the status, the address and the time after sending', async () => {
    const html = await renderDelivery({ status: 'sent', at: '2026-12-26T08:00:00Z', to: 'buyer@example.test', with_document: true })
    expect(html).toContain('financeDocuments.delivery.statuses.sent')
    // An address stays left to right inside the Arabic page.
    expect(html).toMatch(/<bdi dir="ltr"[^>]*>buyer@example\.test<\/bdi>/)
    expect(html).toContain('financeDocuments.delivery.sentAt')
    expect(html).toContain('2026')
    expect(html).not.toContain('financeDocuments.delivery.asLink')
  })

  it('names the planned time while waiting, and says when only a link went', async () => {
    const html = await renderDelivery({ status: 'waiting', at: '2026-12-27T06:00:00Z', to: 'buyer@example.test', with_document: false })
    expect(html).toContain('financeDocuments.delivery.plannedAt')
    expect(html).toContain('financeDocuments.delivery.asLink')
  })

  it('shows a document never sent without an address or a time, and nothing on a bill', async () => {
    const unsent = { status: 'not_sent', at: null, to: null, with_document: null } as const
    const html = await renderDelivery(unsent)
    expect(html).toContain('financeDocuments.delivery.statuses.not_sent')
    expect(html).not.toContain('financeDocuments.delivery.to')
    expect(html).not.toContain('financeDocuments.delivery.sentAt')
    expect(await renderDelivery(unsent, 'in_invoice')).not.toContain('financeDocuments.delivery.title')
  })

  it('has its texts in both languages', () => {
    for (const { financeDocuments: texts } of [ar, en]) {
      expect(Object.keys(texts.delivery.statuses)).toEqual(['not_sent', 'waiting', 'sent', 'failed'])
      for (const key of ['send', 'sendHint', 'resend', 'resendHint'] as const) expect(texts.confirm[key]).toBeTruthy()
      for (const code of ['not_customer_document', 'not_posted', 'zatca_test_document', 'zatca_pending', 'customer_email_missing', 'mail_waiting', 'already_sent', 'document_too_large', 'mail_unavailable', 'no_sender', 'mail_domain_unverified', 'mail_paused', 'tenant_inactive', 'pdf_unavailable']) {
        const key = financeErrorKey(code)?.split('.').at(-1) as keyof typeof texts.errors
        expect(texts.errors[key], code).toBeTruthy()
      }
    }
  })
})
