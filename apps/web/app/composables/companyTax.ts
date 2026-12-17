import type { CompanyTax, CompanyTaxPatch } from '@liwan/contracts'

/** Whether the establishment is registered for VAT (the first two-way choice on the tax card). */
export type CompanyTaxRegistration = 'unregistered' | 'registered'
/** The two price modes the stock setting stores; kept even while unregistered for a later registration. */
export type CompanyTaxPriceMode = CompanyTax['price_mode']

/** What the tax card edits: whether the establishment is registered, and what a price typed on a product means. */
export interface CompanyTaxDraft {
  registered: boolean
  priceMode: CompanyTaxPriceMode
}

export function taxDraft(tax: CompanyTax): CompanyTaxDraft {
  return { registered: tax.registered, priceMode: tax.price_mode }
}

/** The registration option value shown as selected in the first radio group. */
export function registrationChoice(draft: CompanyTaxDraft): CompanyTaxRegistration {
  return draft.registered ? 'registered' : 'unregistered'
}

/**
 * Whether picking `mode` would change the price mode the establishment is locked to. Before the first accounting
 * entry nothing is locked; after it only the stored price mode stays open, while registration can always change.
 */
export function optionLocked(tax: CompanyTax, mode: CompanyTaxPriceMode): boolean {
  return tax.locked && mode !== tax.price_mode
}

/** The PATCH body: only the fields that changed, null when the draft holds the saved answer. */
export function taxUpdate(saved: CompanyTax, draft: CompanyTaxDraft): CompanyTaxPatch | null {
  const patch: CompanyTaxPatch = {}
  if (draft.registered !== saved.registered) patch.registered = draft.registered
  if (draft.priceMode !== saved.price_mode) patch.price_mode = draft.priceMode
  return Object.keys(patch).length ? patch : null
}

/**
 * The owning locale message of a refusal the tax route can answer; null for anything else, so the shared `useApi`
 * message (the plan limit, a read-only seat, a read-only branch) reaches the reader unchanged. A missing VAT number is
 * the card's own client guard; the server's `invalid_vat` is a number the country's check refused.
 */
export function taxErrorKey(error: unknown): string | null {
  const status = (error as { status?: unknown } | null)?.status
  const code = (error as { code?: unknown } | null)?.code
  if (code === 'tax_mode_locked') return 'settings.company.tax.errors.locked'
  if (code === 'forbidden') return 'settings.company.tax.errors.forbidden'
  if (code === 'invalid_vat') return 'settings.company.tax.errors.invalidVat'
  if (code === 'vat_check_unavailable') return 'settings.company.tax.errors.vatUnchecked'
  if (status === 422) return 'settings.company.tax.errors.invalid'
  return null
}
