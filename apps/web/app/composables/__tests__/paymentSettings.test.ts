import { describe, expect, it } from 'vitest'
import { PaymentSettingsUpdateSchema, type PaymentSettings } from '@liwan/contracts'
import ar from '../../../i18n/locales/ar/payments.json'
import en from '../../../i18n/locales/en/payments.json'
import { draftOfSettings, isValidExpiry, refusesExpiry, settingsErrorKey, settingsUpdate } from '../paymentSettings'

const SAVED: PaymentSettings = { unpaid_order_expiry_minutes: 60, invoice_when_paid: true, refund_policy: 'full', refund_amounts: 'due', system_admin_links: false, statement_portal: true, statement_cards: false, revision: 3 }

describe('the orders draft', () => {
  it('starts from the saved settings', () => {
    expect(draftOfSettings(SAVED)).toEqual({ unpaid_order_expiry_minutes: 60, invoice_when_paid: true, system_admin_links: false, statement_portal: true, statement_cards: false })
  })
})

describe('isValidExpiry', () => {
  it.each([5, 60, 1440])('accepts %i minutes, inside the bounds the contract states', (minutes) => {
    expect(isValidExpiry(minutes)).toBe(true)
  })

  it.each([[4], [1441], [0], [-5], [60.5], [null], [undefined], [Number.NaN]])('refuses %s', (minutes) => {
    expect(isValidExpiry(minutes)).toBe(false)
  })
})

describe('settingsUpdate', () => {
  it('carries the saved revision and only the settings that changed', () => {
    expect(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: 90, invoice_when_paid: true, system_admin_links: false, statement_portal: true, statement_cards: false }, true)).toEqual({ revision: 3, unpaid_order_expiry_minutes: 90 })
    expect(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: 60, invoice_when_paid: false, system_admin_links: false, statement_portal: true, statement_cards: false }, true)).toEqual({ revision: 3, invoice_when_paid: false })
    expect(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: 15, invoice_when_paid: false, system_admin_links: false, statement_portal: true, statement_cards: false }, true)).toEqual({ revision: 3, unpaid_order_expiry_minutes: 15, invoice_when_paid: false })
  })

  it('sends the system administrator link switch only when it changed', () => {
    expect(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: 60, invoice_when_paid: true, system_admin_links: true, statement_portal: true, statement_cards: false }, true)).toEqual({ revision: 3, system_admin_links: true })
    expect(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: 60, invoice_when_paid: true, system_admin_links: false, statement_portal: false, statement_cards: true }, true)).toEqual({ revision: 3, statement_portal: false, statement_cards: true })
  })

  it('never sends an empty expiry', () => {
    expect(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: null, invoice_when_paid: false, system_admin_links: false, statement_portal: true, statement_cards: false }, true)).toEqual({ revision: 3, invoice_when_paid: false })
  })

  it('builds a body the contract accepts', () => {
    expect(PaymentSettingsUpdateSchema.safeParse(settingsUpdate(SAVED, { unpaid_order_expiry_minutes: 90, invoice_when_paid: false, system_admin_links: true, statement_portal: true, statement_cards: false }, true)).success).toBe(true)
  })
})

describe('settingsErrorKey', () => {
  it('words the refusal to stop invoicing a VAT-registered company, in both languages', () => {
    expect(settingsErrorKey({ status: 422, code: 'invoice_when_paid_required', field: 'invoice_when_paid' })).toBe('payments.orders.errors.invoiceWhenPaidRequired')
    for (const locale of [ar, en]) expect(locale.payments.orders.errors.invoiceWhenPaidRequired).toBeTruthy()
  })

  it('leaves every other failure to the API text', () => {
    expect(settingsErrorKey({ status: 422, code: 'invalid', field: 'invoice_when_paid' })).toBeNull()
    expect(settingsErrorKey(new Error('offline'))).toBeNull()
  })
})

describe('refusesExpiry', () => {
  it('is the refusal that names the expiry as its field', () => {
    expect(refusesExpiry({ status: 422, code: 'invalid', field: 'unpaid_order_expiry_minutes' })).toBe(true)
  })

  it('is no other failure', () => {
    expect(refusesExpiry({ status: 422, code: 'invalid', field: 'invoice_when_paid' })).toBe(false)
    expect(refusesExpiry({ status: 409, code: 'conflict' })).toBe(false)
    expect(refusesExpiry(new Error('offline'))).toBe(false)
    expect(refusesExpiry(null)).toBe(false)
  })

  it('never sends the statement switches from a branch, and keeps its other changes', () => {
    const draft = { unpaid_order_expiry_minutes: 90, invoice_when_paid: true, system_admin_links: false, statement_portal: false, statement_cards: true }
    expect(settingsUpdate(SAVED, draft, false)).toEqual({ revision: 3, unpaid_order_expiry_minutes: 90 })
  })
})
