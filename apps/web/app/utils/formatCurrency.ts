const MONEY_AMOUNT = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** True when the code refers to Saudi Riyal (`SAR`), ignoring case and surrounding whitespace. */
export function isSarCurrency(currency: string | null | undefined): boolean {
  return (currency?.trim().toUpperCase() ?? '') === 'SAR'
}

/** Standardized currency label: `ر.س` for SAR in Arabic, `SAR` in English; other codes pass through unchanged. */
export function currencyLabel(currency: string, locale?: string): string {
  const code = currency.trim()
  if (isSarCurrency(code)) return locale?.startsWith('ar') ? 'ر.س' : 'SAR'
  return code
}

/** An amount in a currency code (`SAR`) in the given locale with Western 0-9 digits; an unknown code falls back to "amount code". */
export function formatCurrency(amount: number, currency: string, locale: string): string {
  if (isSarCurrency(currency)) {
    const value = Number.isFinite(amount) ? amount : 0
    const formatted = MONEY_AMOUNT.format(Math.abs(value))
    const signed = value < 0 ? `${locale.startsWith('ar') ? '\u200e' : ''}-${formatted}` : formatted
    return `${signed} ${currencyLabel(currency, locale)}`
  }
  try {
    const tag = locale === 'ar' ? 'ar-SA-u-nu-latn' : locale
    return new Intl.NumberFormat(tag, { style: 'currency', currency, numberingSystem: 'latn' }).format(amount)
  } catch {
    return `${amount} ${currency}`
  }
}
