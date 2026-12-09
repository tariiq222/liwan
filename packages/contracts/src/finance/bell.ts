import { z } from 'zod'

export const FinanceZatcaCertificateBellKindSchema = z.literal('finance.zatca_certificate_expiring')

/** An expiry bell row for the ZATCA managers: it points at the sales journal, `title` is its name and `body` the threshold sentence. */
export const FinanceZatcaCertificateBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: FinanceZatcaCertificateBellKindSchema,
  journal_id: z.number().int().positive(),
  title: z.string(),
  body: z.string(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export type FinanceZatcaCertificateBellRow = z.infer<typeof FinanceZatcaCertificateBellRowSchema>
