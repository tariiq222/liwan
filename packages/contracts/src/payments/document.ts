import { z } from 'zod'

/** Where one payable document stands: `processing` means a payment is on its way. */
export const PayableStatusSchema = z.enum(['payable', 'processing', 'paid', 'not_payable'])

/** An online order also: `under_review` means its payment is received and the order is not confirmed yet. */
export const PayableOrderStatusSchema = z.enum([...PayableStatusSchema.options, 'under_review'])

/** The invoice of a paid order: `preparing` until it is issued. */
export const PayableOrderInvoiceSchema = z.enum(['issued', 'preparing'])

/** Public merchant contact details shown on the pay page and the statement portal. */
export const PaymentCompanyContactSchema = z.object({
  phone: z.string().nullable(),
  email: z.string().nullable(),
}).strict()

export type PayableStatus = z.infer<typeof PayableStatusSchema>
export type PayableOrderStatus = z.infer<typeof PayableOrderStatusSchema>
export type PayableOrderInvoice = z.infer<typeof PayableOrderInvoiceSchema>
export type PaymentCompanyContact = z.infer<typeof PaymentCompanyContactSchema>
