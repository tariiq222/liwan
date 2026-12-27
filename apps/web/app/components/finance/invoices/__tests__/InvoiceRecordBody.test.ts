import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import ar from '../../../../../i18n/locales/ar/finance-documents.json'
import en from '../../../../../i18n/locales/en/finance-documents.json'
import InvoiceRecordBody from '../InvoiceRecordBody.vue'
import type { InvoiceRecordState } from '../useInvoiceRecord'

vi.mock('../InvoiceForm.vue', () => ({ default: { render: () => null } }))
vi.mock('../InvoiceLinesPanel.vue', () => ({ default: { render: () => null } }))
vi.mock('../../FinanceApprovalPanel.vue', () => ({ default: { render: () => null } }))
vi.mock('../../FinanceBlockedNotice.vue', () => ({ default: { render: () => null } }))

let granted: string[] = []

beforeEach(() => {
  granted = ['customers.read']
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string, values?: Record<string, unknown>) => values ? `${key} ${JSON.stringify(values)}` : key }))
  vi.stubGlobal('useAccess', () => ({ can: (capability: string) => granted.includes(capability) }))
  vi.stubGlobal('useRoute', () => ({ path: '/finance/sales/invoices/9', fullPath: '/finance/sales/invoices/9' }))
})

afterEach(() => vi.unstubAllGlobals())

const Alert = defineComponent({
  props: { title: { type: String, default: '' }, description: { type: String, default: '' }, color: { type: String, default: '' } },
  setup: (props, { slots }) => () => h('div', { 'data-color': props.color }, [props.title, props.description, slots.actions?.()]),
})
const Button = defineComponent({
  props: { to: { type: [String, Object], default: '' }, label: { type: String, default: '' } },
  setup: props => () => h('a', { href: props.to }, props.label),
})

const Confirm = defineComponent({
  props: { title: { type: String, default: '' }, confirmLabel: { type: String, default: '' } },
  setup: props => () => h('div', { 'data-testid': 'inline-confirm' }, [props.title, props.confirmLabel]),
})

function render(reminderEmailMissing: boolean, { reasons = [] as string[], confirming = null as string | null, mailed = false } = {}) {
  const record = {
    invoice: {
      id: 9, move_type: 'out_invoice', state: 'posted', partner: { id: 42, name: 'AlphaCo' }, lines: [], approval: {},
      reminder_email_missing: reminderEmailMissing,
    },
    actions: { reasons, can: () => false, offers: () => false, blockedReason: () => null },
    editing: false,
    confirming,
    mailed,
    title: 'INV/9',
  } as unknown as InvoiceRecordState
  const app = createSSRApp(InvoiceRecordBody, { record, moveType: 'out_invoice' })
  app.component('UAlert', Alert).component('UButton', Button).component('SharedInlineConfirm', Confirm)
  return renderToString(app)
}

describe('InvoiceRecordBody', () => {
  it('names the customer without an email and links to its page', async () => {
    const html = await render(true)
    expect(html).toContain('data-testid="finance-invoice-reminder-email-missing"')
    expect(html).toContain('data-color="warning"')
    expect(html).toContain('AlphaCo')
    expect(html).toContain('href="/customers/42"')
  })

  it('keeps the warning without the link for a person who cannot open customers', async () => {
    granted = []
    const html = await render(true)
    expect(html).toContain('data-testid="finance-invoice-reminder-email-missing"')
    expect(html).not.toContain('/customers/')
  })

  it('says nothing when the reminder has an address or none is due', async () => {
    expect(await render(false)).not.toContain('finance-invoice-reminder-email-missing')
  })

  it('has its texts in both languages', () => {
    for (const { financeDocuments: { record } } of [ar, en]) {
      expect(record.reminderEmailMissingTitle).toContain('{name}')
      expect(record.reminderEmailMissingBody).toBeTruthy()
      expect(record.openCustomer).toBeTruthy()
    }
  })
})

describe('InvoiceRecordBody, the mail to the customer', () => {
  it('confirms a send inline, with no overlay', async () => {
    const html = await render(false, { confirming: 'send' })
    expect(html).toContain('data-testid="inline-confirm"')
    expect(html).toContain('financeDocuments.confirm.send {&quot;name&quot;:&quot;INV/9&quot;}')
    expect(html).toContain('financeDocuments.actions.send')
    expect(html).not.toContain('role="dialog"')
  })

  it('names a second send a resend', async () => {
    const html = await render(false, { confirming: 'send', mailed: true })
    expect(html).toContain('financeDocuments.confirm.resend {&quot;name&quot;:&quot;INV/9&quot;}')
    expect(html).toContain('financeDocuments.actions.resend')
  })

  it('explains a missing address with the way to the customer', async () => {
    const html = await render(false, { reasons: ['customer_email_missing'] })
    expect(html).toContain('data-testid="finance-invoice-send-email-missing"')
    expect(html).toContain('finance.actionBlocked.customer_email_missing')
    expect(html).toContain('href="/customers/42"')
  })
})
