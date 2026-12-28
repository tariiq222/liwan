/** The company's day for a form that has no record yet (Riyadh unless the company says otherwise). */
export const COMPANY_TIME_ZONE = 'Asia/Riyadh'
const DAY_FORMAT = new Intl.DateTimeFormat('en-CA', { timeZone: COMPANY_TIME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit' })

/** `YYYY-MM-DD` of the company's day at `now`. */
export function companyDay(now: Date = new Date()): string {
  return DAY_FORMAT.format(now)
}
