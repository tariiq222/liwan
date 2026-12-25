import { z } from 'zod'

/** Where one payable document stands: `processing` means a payment is on its way. */
export const PayableStatusSchema = z.enum(['payable', 'processing', 'paid', 'not_payable'])

/** Public merchant contact details shown on the pay page and the statement portal. */
export const PaymentCompanyContactSchema = z.object({
  phone: z.string().nullable(),
  email: z.string().nullable(),
}).strict()

export type PayableStatus = z.infer<typeof PayableStatusSchema>
export type PaymentCompanyContact = z.infer<typeof PaymentCompanyContactSchema>
