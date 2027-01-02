import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import InvoiceRecordActions from '../InvoiceRecordActions.vue'
import { useInvoiceRecord, type InvoiceRecordState } from '../useInvoiceRecord'

const server = vi.hoisted(() => ({
  invoice: null as null | Record<string, unknown>,
  send: null as unknown as (input: { id: number; resend: boolean }) => Promise<unknown>,
  refetch: null as unknown as () => Promise<unknown>,
}))

vi.mock('@/composables/usePaymentLinks', () => ({
  usePaymentLinkAction: () => ({ offered: { value: false }, pending: { value: false }, copyLink: () => {} }),
}))
vi.mock('@/composables/useApi', async () => await import('../../../../composables/useApi'))
vi.mock('@/composables/finance/useFinanceInvoices', () => {
  const idle = () => ({ mutateAsync: vi.fn(), isPending: { value: false } })
  return {
    useFinanceInvoice: () => ({ data: { get value() { return server.invoice } }, error: { value: null }, isLoading: false, refetch: () => server.refetch() }),
    useFinanceInvoiceTransition: idle,
    useDeleteFinanceInvoice: idle,
    useCreateFinanceDebitNote: idle,
    useCreateFinanceCreditNote: idle,
    useFinanceZatcaSubmit: idle,
    useSendFinanceInvoice: () => ({ mutateAsync: (input: { id: number; resend: boolean }) => server.send(input), isPending: { value: false } }),
  }
})
vi.mock('@/utils/recordListOrigin', () => ({ recordChildTo: () => '' }))

function document(status: string, allowed: string[] = ['send'], blocked: { action: string; reason: string }[] = []) {
  return {
    id: 9, name: 'INV/9', move_type: 'out_invoice', state: 'posted', payment_state: 'not_paid', partner: null,
    approval: { status: 'not_required', frozen: false }, schedule: { auto_post: 'no', held: null, origin_id: null }, zatca: null,
    delivery: { status, at: null, to: null, with_document: null }, allowed_actions: allowed, blocked_actions: blocked,
  }
}

beforeEach(() => {
  server.send = vi.fn(async () => ({}))
  server.refetch = vi.fn(async () => ({}))
  for (const [name, value] of Object.entries({ computed, reactive, ref, watch })) vi.stubGlobal(name, value)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useRoute', () => ({ params: { id: '9' }, query: {}, fullPath: '/finance/sales/invoices/9', path: '/finance/sales/invoices/9', hash: '' }))
  vi.stubGlobal('useRouter', () => ({ replace: vi.fn() }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useMe', () => ({ me: ref(null) }))
  vi.stubGlobal('useRecordListPaths', () => ref([]))
})

afterEach(() => vi.unstubAllGlobals())

const Button = defineComponent({
  props: { label: { type: String, default: '' }, disabled: { type: Boolean, default: false } },
  setup: props => () => h('button', { disabled: props.disabled }, props.label),
})

async function header(invoice: Record<string, unknown>) {
  server.invoice = invoice
  const app = createSSRApp(InvoiceRecordActions, { record: useInvoiceRecord('out_invoice') as InvoiceRecordState })
  app.component('UButton', Button).component('SharedRowActions', { render: () => null })
    .component('UFieldGroup', defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) }))
    .component('UDropdownMenu', defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) }))
  return renderToString(app)
}

const sendButton = (html: string) => html.match(/<button[^>]*data-testid="finance-invoice-send"[^>]*>/)?.[0]
const menuLabels = (invoice: Record<string, unknown>) => {
  server.invoice = invoice
  return useInvoiceRecord('out_invoice').menu.map(item => item.label)
}

describe('the send action of a document', () => {
  it('shows only when the server offers it', async () => {
    expect(sendButton(await header(document('not_sent')))).not.toContain('disabled')
    expect(sendButton(await header(document('not_sent', [])))).toBeUndefined()
  })

  it('is disabled when the server blocks it', async () => {
    const html = await header(document('waiting', [], [{ action: 'send', reason: 'mail_waiting' }]))
    expect(sendButton(html)).toContain('disabled')
  })

  it('moves to the menu as a resend once a mail was sent or failed', async () => {
    for (const status of ['sent', 'failed']) {
      expect(sendButton(await header(document(status)))).toBeUndefined()
      expect(menuLabels(document(status))).toEqual(['financeDocuments.actions.resend'])
    }
    expect(menuLabels(document('not_sent'))).toEqual([])
  })

  it('asks for a resend only for a document already mailed, and closes the confirmation', async () => {
    for (const [status, resend] of [['not_sent', false], ['sent', true]] as const) {
      server.invoice = document(status)
      const record = useInvoiceRecord('out_invoice')
      record.confirming = 'send'
      await record.send()
      expect(server.send).toHaveBeenLastCalledWith({ id: 9, resend })
      expect(record.confirming).toBeNull()
    }
    expect(server.refetch).not.toHaveBeenCalled()
  })

  it('shows a refusal and reads the document again', async () => {
    const { ApiError } = await import('@/composables/useApi')
    server.send = vi.fn(async () => { throw new ApiError(422, 'mail_unavailable', 'no mail', undefined, { reason: 'no_sender' }) })
    server.invoice = document('not_sent')
    const record = useInvoiceRecord('out_invoice')
    record.confirming = 'send'
    await record.send()
    expect(record.actionError).toBe('financeDocuments.errors.mailNoSender')
    expect(server.refetch).toHaveBeenCalled()
  })
})


describe('the paper-print action', () => {
  const saudi = () => ({ ...document('not_sent', ['pdf']), debit_origin: null, zatca: { submission: { state: 'pending', retry_count: 0 } } })

  it('offers printing only for a posted Saudi customer invoice with PDF permission', async () => {
    for (const mode of ['clearance', 'reporting']) {
      expect(await header({ ...saudi(), zatca: { ...saudi().zatca, mode } })).toContain('data-testid="finance-invoice-print"')
    }
    for (const changes of [
      { state: 'draft' }, { state: 'cancel' }, { move_type: 'out_refund' }, { move_type: 'in_invoice' },
      { zatca: null }, { debit_origin: { id: 1 } }, { allowed_actions: [] },
      { allowed_actions: [], blocked_actions: [{ action: 'pdf', reason: 'missing_capability' }] },
    ]) {
      expect(await header({ ...saudi(), ...changes })).not.toContain('data-testid="finance-invoice-print"')
    }
  })

  it('keeps the original PDF download for every document entitled to it', async () => {
    for (const changes of [{}, { state: 'draft' }, { zatca: null }, { move_type: 'in_invoice' }, { debit_origin: { id: 1 } }]) {
      const html = await header({ ...saudi(), ...changes })
      expect(html).toMatch(/href="\/api\/v1\/finance\/invoices\/9\/pdf"[^>]*data-testid="finance-invoice-pdf"/)
    }
  })
})
