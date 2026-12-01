/** An amount in a currency code (`SAR`) in the given locale with Western 0-9 digits; an unknown code falls back to "amount code". */
export function formatCurrency(amount: number, currency: string, locale: string): string {
  try {
    const tag = locale === 'ar' ? 'ar-SA-u-nu-latn' : locale
    return new Intl.NumberFormat(tag, { style: 'currency', currency, numberingSystem: 'latn' }).format(amount)
  } catch {
    return `${amount} ${currency}`
  }
}
