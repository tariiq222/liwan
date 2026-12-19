import { describe, expect, it } from 'vitest'
import { changeRows, processReasonShown, replacementInvoiceOf } from '../vendorProcessLog'

const messages: Record<string, string> = {
  'vendor.processLog.change': '{from} to {to}',
  'vendor.processLog.values.review_state.pending': 'Waiting for finance',
  'vendor.processLog.values.review_state.rejected': 'Rejected',
}
const t = (key: string, named: Record<string, unknown> = {}) => (messages[key] ?? key).replace(/\{(\w+)\}/g, (_, name) => String(named[name]))
const exists = (key: string) => key in messages
// The date formatter wraps a day in invisible direction marks; the text a person reads is what is compared.
const plain = (text: string) => text.replace(/[\u2066-\u2069]/g, '')
const rows = (changes: Parameters<typeof changeRows>[0]) => changeRows(changes, 'en', t, exists).map(row => ({ ...row, text: plain(row.text) }))

describe('process log change rows', () => {
  it('formats money in riyals, the value date as dd/MM/yyyy, and sizes in KB', () => {
    expect(rows({ amount_minor: { from: null, to: 30000 }, value_date: { from: null, to: '2026-12-18' }, size_bytes: { from: null, to: 183_500 } }))
      .toEqual([
        { field: 'amount_minor', labelKey: 'vendor.processLog.fields.amount_minor', text: expect.stringMatching(/300\.00/) },
        { field: 'value_date', labelKey: 'vendor.processLog.fields.value_date', text: '18/12/2026' },
        { field: 'size_bytes', labelKey: 'vendor.processLog.fields.size_bytes', text: '179 KB' },
      ])
  })
  it('shows an instant on the Riyadh clock, not UTC', () => {
    // 22:30 UTC on the 18th is 01:30 on the 19th in Riyadh (UTC+3).
    expect(rows({ due_at: { from: null, to: '2026-12-18T22:30:00.000Z' } })[0]!.text).toBe('19/12/2026 01:30')
  })
  it('shows "from to" for a state that changed and a known state as words, an unknown one as it is', () => {
    expect(rows({ review_state: { from: 'pending', to: 'rejected' } })[0]!.text).toBe('Waiting for finance to Rejected')
    expect(rows({ review_state: { from: null, to: 'surprise' } })[0]!.text).toBe('surprise')
  })
  it('lists facts in reading order and leaves out record ids and empty values', () => {
    const list = rows({ replacement_invoice_id: { from: null, to: 'x' }, attempt_id: { from: null, to: 'y' }, order_id: { from: null, to: 'z' }, due_at: { from: 'a', to: null }, value_date: { from: null, to: '2026-12-01' }, amount_minor: { from: null, to: 5 } })
    expect(list.map(row => row.field)).toEqual(['amount_minor', 'value_date'])
  })
  it('hands out the replacement invoice as the one linked record', () => {
    expect(replacementInvoiceOf({ changes: { replacement_invoice_id: { from: null, to: 'inv-2' } } })).toBe('inv-2')
    expect(replacementInvoiceOf({ changes: {} })).toBeNull()
  })
  it('shows a reason only when it says more than the step does', () => {
    for (const reason_code of ['recorded', 'confirmed'] as const) expect(processReasonShown({ reason_code }), reason_code).toBe(false)
    for (const reason_code of ['payment_overdue', 'payment_received', 'not_received', 'amount_mismatch', 'receipt_invalid', 'wrong_account', 'duplicate'] as const) expect(processReasonShown({ reason_code }), reason_code).toBe(true)
  })
})
