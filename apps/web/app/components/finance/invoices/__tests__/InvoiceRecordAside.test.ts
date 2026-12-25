import type { FinanceInvoiceDetail } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import InvoiceRecordAside from '../InvoiceRecordAside.vue'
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
