import { z } from 'zod'

import { RefundRulesSchema, RefundTiersSchema } from '../payments'

/**
 * How a booking type is paid online (the payments part of `liwan_appointments`, behind
 * `payments.enabled`): not at all, in full, or a deposit of `deposit_percent` of the price. `price` is
 * the list price of the type's own product, before taxes, in `currency`; null until it is first set.
 * The refund rules are its product's (`RefundRulesSchema`): the defaults until it has a price.
 */
export const AppointmentOnlinePaymentSchema = z.enum(['none', 'full', 'deposit'])

export const APPOINTMENT_DEPOSIT_PERCENT = { min: 1, max: 99 } as const

const DepositPercentSchema = z.number().int().min(APPOINTMENT_DEPOSIT_PERCENT.min).max(APPOINTMENT_DEPOSIT_PERCENT.max)

export const AppointmentTypePaymentSchema = z.object({
  online_payment: AppointmentOnlinePaymentSchema,
  deposit_percent: DepositPercentSchema,
  product_id: z.number().int().positive().nullable(),
  // The unit price of the type's product: 0 for a linked product that was created without a price.
  price: z.number().nonnegative().nullable(),
  currency: z.string().length(3),
  ...RefundRulesSchema.shape,
}).strict()

/**
 * PATCH body: `product_id` picks the product that sells the type, `price` is its unit price as typed; a type takes
 * online payment or refund rules only once it has a price (422 on `price` otherwise); `refund_tiers` replaces every tier, and a `notice` policy needs one (422 on `refund_tiers`).
 */
export const AppointmentTypePaymentUpdateSchema = z.object({
  online_payment: AppointmentOnlinePaymentSchema.optional(),
  deposit_percent: DepositPercentSchema.optional(),
  product_id: z.number().int().positive().optional(),
  price: z.number().positive().optional(),
  refund_policy: RefundRulesSchema.shape.refund_policy.optional(),
  refund_amounts: RefundRulesSchema.shape.refund_amounts.optional(),
  refund_tiers: RefundTiersSchema.optional(),
}).strict().refine(body => Object.keys(body).length > 0, { message: 'send at least one field' })

/**
 * The payment of one booking's online order: the pay-page statuses (`payable`, `processing`, `under_review`,
 * `paid`, `not_payable`) plus `none` (no order: a free type, or a tenant without online payments) and
 * `cancelled` (the order expired or the booking was cancelled). `amount_received` is what the order
 * received less its refunds, `amount_to_refund` what it must give back (staff refund it). `needs_attention`:
 * money received an hour ago is not recorded on the order, or its confirmation or invoice still waits.
 */
export const AppointmentBookingPaymentStatusSchema = z.enum(['none', 'payable', 'processing', 'under_review', 'paid', 'not_payable', 'cancelled'])

export const AppointmentBookingPaymentSchema = z.object({
  status: AppointmentBookingPaymentStatusSchema,
  needs_attention: z.boolean(),
  currency: z.string().length(3).nullable(),
  amount_total: z.number().nullable(),
  amount_due: z.number().nullable(),
  amount_received: z.number().nullable(),
  amount_to_refund: z.number().nonnegative().nullable(),
  expires_at: z.string().datetime().nullable(),
}).strict()

export type AppointmentOnlinePayment = z.infer<typeof AppointmentOnlinePaymentSchema>
export type AppointmentTypePayment = z.infer<typeof AppointmentTypePaymentSchema>
export type AppointmentTypePaymentUpdate = z.infer<typeof AppointmentTypePaymentUpdateSchema>
export type AppointmentBookingPaymentStatus = z.infer<typeof AppointmentBookingPaymentStatusSchema>
export type AppointmentBookingPayment = z.infer<typeof AppointmentBookingPaymentSchema>
