import { FinanceZatcaCertificateBellRowSchema } from '@liwan/contracts'

/** The ZATCA settings tab, where the journal certificates are read and connected again. */
export const ZATCA_SETTINGS_HREF = '/settings/apps/finance?tab=zatca#zatca'

export function financeBellHref(): string {
  return ZATCA_SETTINGS_HREF
}

/** The title of a finance bell row: the server's threshold sentence, or the journal name when the row does not match its contract. */
export function financeBellTitle(row: Record<string, unknown>): string {
  const parsed = FinanceZatcaCertificateBellRowSchema.safeParse(row)
  if (parsed.success) return parsed.data.body
  return typeof row.title === 'string' ? row.title : ''
}
