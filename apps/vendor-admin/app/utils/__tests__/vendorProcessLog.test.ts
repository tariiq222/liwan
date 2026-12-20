import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { PROCESS_STEPS, processReasonSchema } from '@liwan/commercial-contracts'
import { changeRows, processReasonKey, processReasonShown, processStepKey, replacementInvoiceOf } from '../vendorProcessLog'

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
  it('shows the old and the new trial end of an extension as days', () => {
    expect(rows({ trial_ends_at: { from: '2027-01-14T21:00:00.000Z', to: '2027-01-21T21:00:00.000Z' } })).toEqual([{ field: 'trial_ends_at', labelKey: 'vendor.processLog.fields.trial_ends_at', text: '15/01/2027 to 22/01/2027' }])
  })
  it('reads a voided invoice as the amount written off, and an ordinary amount change as before', () => {
    const voided = changeRows({ amount_minor: { from: 34500, to: 0 } }, 'en', t, exists, 'invoice.voided').map(row => ({ ...row, text: plain(row.text) }))
    expect(voided).toEqual([{ field: 'amount_minor', labelKey: 'vendor.processLog.fields.amount_written_off', text: expect.stringMatching(/345\.00/) }])
    expect(voided[0]!.text).not.toContain(' to ')
    expect(rows({ amount_minor: { from: 34500, to: 0 } })[0]!.labelKey).toBe('vendor.processLog.fields.amount_minor')
  })
  it('says which trial of the customer an agreement gave, from the second one on', () => {
    expect(rows({ trial_days: { from: null, to: 14 }, trial_number: { from: null, to: 2 } })).toEqual([
      { field: 'trial_days', labelKey: 'vendor.processLog.fields.trial_days', text: '14' }, { field: 'trial_number', labelKey: 'vendor.processLog.fields.trial_number', text: '2' },
    ])
  })
  it('says in words why a subscription ended', () => {
    const t2 = (key: string) => (key.startsWith('vendor.processLog.values.end_cause.') ? `cause:${key.split('.').pop()}` : (messages[key] ?? key))
    const ended = changeRows({ subscription_state: { from: 'active', to: 'cancelled' }, end_cause: { from: null, to: 'first_invoice_unpaid' } }, 'en', t2, key => key.startsWith('vendor.processLog.values.end_cause.') || key in messages)
    expect(ended.find(row => row.field === 'end_cause')).toEqual({ field: 'end_cause', labelKey: 'vendor.processLog.fields.end_cause', text: 'cause:first_invoice_unpaid' })
  })
  it('shows "from to" for a state that changed and a known state as words, an unknown one as it is', () => {
    expect(rows({ review_state: { from: 'pending', to: 'rejected' } })[0]!.text).toBe('Waiting for finance to Rejected')
    expect(rows({ review_state: { from: null, to: 'surprise' } })[0]!.text).toBe('surprise')
  })
  it('lists facts in reading order and leaves out record ids and empty values', () => {
    const list = rows({ replacement_invoice_id: { from: null, to: 'x' }, attempt_id: { from: null, to: 'y' }, order_id: { from: null, to: 'z' }, due_at: { from: 'a', to: null }, value_date: { from: null, to: '2026-12-01' }, amount_minor: { from: null, to: 5 } })
    expect(list.map(row => row.field)).toEqual(['amount_minor', 'value_date'])
  })
  it('names the limit a deferred agreement no longer fits, with storage in its unit', () => {
    const texts = (key: string, used: number, agreed: number) => rows({ limit_key: { from: null, to: key }, limit_used: { from: null, to: used }, limit_agreed: { from: null, to: agreed } }).map(row => row.text)
    expect(texts('users.limit', 12, 5)).toEqual(['vendor.processLog.fields.users', '12', '5'])
    expect(texts('storage.limit_mb', 1500, 1024)).toEqual(['vendor.processLog.fields.storage_mb', '1500 MB', '1 GB'])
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

describe.each(['ar', 'en'] as const)('process log texts (%s)', (lang) => {
  const messages = JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../i18n/locales/${lang}/vendor.json`), 'utf8')) as Record<string, unknown>
  const text = (key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)
  it('has a text for every step the log can show, including a voided invoice', () => {
    expect(PROCESS_STEPS).toContain('invoice.voided')
    expect(PROCESS_STEPS.filter(step => typeof text(processStepKey(step)) !== 'string')).toEqual([])
    expect(typeof text('vendor.processLog.steps.subscription.ended')).toBe('string')
    expect(typeof text('vendor.processLog.fields.trial_ends_at')).toBe('string')
    expect(typeof text('vendor.processLog.fields.amount_written_off')).toBe('string')
    expect(typeof text('vendor.processLog.fields.end_cause')).toBe('string')
    for (const field of ['ai_allowance_units', 'limit_key', 'limit_used', 'limit_agreed']) expect(typeof text(`vendor.processLog.fields.${field}`), field).toBe('string')
    for (const cause of ['cancelled_now', 'period_end', 'renewal_voided', 'refund', 'first_invoice_unpaid']) expect(typeof text(`vendor.processLog.values.end_cause.${cause}`), cause).toBe('string')
  })
  it('has a text for every reason that is shown, including the customer\'s own decision', () => {
    expect(processReasonSchema.options).toContain('customer_decision')
    const shown = processReasonSchema.options.filter(reason => processReasonShown({ reason_code: reason }))
    expect(shown.filter(reason => typeof text(processReasonKey(reason)) !== 'string')).toEqual([])
    expect(processReasonShown({ reason_code: 'customer_decision' })).toBe(true)
  })
})
