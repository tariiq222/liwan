import { PAYMENT_ORDER_EXPIRY_MINUTES, type PaymentSettings, type PaymentSettingsUpdate } from '@liwan/contracts'
import { errorKeyFor } from './paymentErrors'

/** What the orders card edits. The expiry is null while its input is empty. */
export interface OrderSettingsDraft {
  unpaid_order_expiry_minutes: number | null
  invoice_when_paid: boolean
  system_admin_links: boolean
  statement_portal: boolean
  statement_cards: boolean
}

export function draftOfSettings(settings: PaymentSettings): OrderSettingsDraft {
  return { unpaid_order_expiry_minutes: settings.unpaid_order_expiry_minutes, invoice_when_paid: settings.invoice_when_paid, system_admin_links: settings.system_admin_links, statement_portal: settings.statement_portal, statement_cards: settings.statement_cards }
}

/** Whether an expiry is a whole number of minutes the server accepts. */
export function isValidExpiry(minutes: number | null | undefined): minutes is number {
  return typeof minutes === 'number' && Number.isInteger(minutes)
    && minutes >= PAYMENT_ORDER_EXPIRY_MINUTES.min && minutes <= PAYMENT_ORDER_EXPIRY_MINUTES.max
}

/**
 * The PATCH body of a save: the revision the draft was made from and only the settings that changed, so a save never
 * touches the tenant-wide switch unless it was flipped. The statement switches belong to the root company: a branch
 * (`rootCompany` false) never sends them. Call it for a changed draft with a valid expiry.
 */
export function settingsUpdate(saved: PaymentSettings, draft: OrderSettingsDraft, rootCompany: boolean): PaymentSettingsUpdate {
  const update: PaymentSettingsUpdate = { revision: saved.revision }
  if (draft.unpaid_order_expiry_minutes !== null && draft.unpaid_order_expiry_minutes !== saved.unpaid_order_expiry_minutes) {
    update.unpaid_order_expiry_minutes = draft.unpaid_order_expiry_minutes
  }
  if (draft.invoice_when_paid !== saved.invoice_when_paid) update.invoice_when_paid = draft.invoice_when_paid
  if (draft.system_admin_links !== saved.system_admin_links) update.system_admin_links = draft.system_admin_links
  if (rootCompany && draft.statement_portal !== saved.statement_portal) update.statement_portal = draft.statement_portal
  if (rootCompany && draft.statement_cards !== saved.statement_cards) update.statement_cards = draft.statement_cards
  return update
}

const SETTINGS_ERROR_KEYS: Readonly<Record<string, string>> = {
  invoice_when_paid_required: 'payments.orders.errors.invoiceWhenPaidRequired',
}

/** The locale key of a refused save this card words itself, or null to show the API's own text. */
export function settingsErrorKey(error: unknown): string | null {
  return errorKeyFor(error, SETTINGS_ERROR_KEYS)
}

/** Whether a refusal names the expiry as the value it refused (`field`), so the card can put it under that input. */
export function refusesExpiry(error: unknown): boolean {
  return !!error && typeof error === 'object' && 'field' in error && error.field === 'unpaid_order_expiry_minutes'
}
