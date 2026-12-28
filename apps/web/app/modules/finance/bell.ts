import { FinanceRecurringHeldBellRowSchema, FinanceZatcaCertificateBellRowSchema } from '@liwan/contracts'

/** The ZATCA settings tab, where the journal certificates are read and connected again. */
export const ZATCA_SETTINGS_HREF = '/settings/apps/finance?tab=compliance#zatca'

export const FINANCE_RECURRING_HELD_BELL_KIND = 'finance.recurring_held' as const

const HELD_DOCUMENT_PATHS = {
  entry: '/finance/accounting/entries',
  vendor_bill: '/finance/purchases/bills',
  customer_invoice: '/finance/sales/invoices',
} as const

export function financeBellHref(): string {
  return ZATCA_SETTINGS_HREF
}

/** The title of a finance bell row: the server's threshold sentence, or the journal name when the row does not match its contract. */
export function financeBellTitle(row: Record<string, unknown>): string {
  const parsed = FinanceZatcaCertificateBellRowSchema.safeParse(row)
  if (parsed.success) return parsed.data.body
  return typeof row.title === 'string' ? row.title : ''
}

/** Opens the held document's record page (entry, vendor bill or customer invoice). */
export function financeRecurringBellHref(row: Record<string, unknown>): string | null {
  const parsed = FinanceRecurringHeldBellRowSchema.safeParse(row)
  if (!parsed.success) return null
  return `${HELD_DOCUMENT_PATHS[parsed.data.document]}/${parsed.data.move_id}`
}

/** The title of a held recurring posting bell row: the server's localized sentence, or the document title as fallback. */
export function financeRecurringBellTitle(row: Record<string, unknown>): string {
  const parsed = FinanceRecurringHeldBellRowSchema.safeParse(row)
  if (parsed.success) return parsed.data.body
  return typeof row.title === 'string' ? row.title : ''
}
