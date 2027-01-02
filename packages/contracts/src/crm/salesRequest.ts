import { z } from 'zod'

/** Original registration identity stays separate from the expressly submitted quote contact. */
export const CrmSalesRequestSchema = z.strictObject({
  id: z.number().int().positive(),
  request_id: z.string(),
  kind: z.enum(['registration', 'quote']),
  state: z.enum(['linked', 'review', 'reviewed']),
  registration_name: z.string(),
  registration_email: z.string(),
  registration_phone: z.string(),
  registration_company: z.string(),
  company: z.string().nullable(),
  activity: z.string().nullable(),
  contact: z.enum(['registered', 'alternate']).nullable(),
  contact_name: z.string().nullable(),
  contact_mobile: z.string().nullable(),
  created_at: z.string(),
})
export const CrmSalesRequestListSchema = z.strictObject({
  items: z.array(CrmSalesRequestSchema),
  total: z.number().int().nonnegative(),
})
export type CrmSalesRequest = z.infer<typeof CrmSalesRequestSchema>
