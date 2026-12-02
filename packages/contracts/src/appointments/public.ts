import { z } from 'zod'

const utcTimestamp = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/)
const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const accessToken = z.string().min(1).max(128)

/** POST /appointments/bookings/{id}/invitation: the page path of the requester, with the booking's access token. */
export const AppointmentInvitationSchema = z.object({
  path: z.string().regex(/^\/book\/\d+\?access_token=[^&#\s]+$/),
}).strict()

/** One cancel reason the requester may name when the company requires one. */
export const AppointmentPublicCancelReasonSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
}).strict()

/** Public company contact shown on the requester booking page. */
export const AppointmentPublicCompanyContactSchema = z.object({
  phone: z.string().nullable(),
  email: z.string().nullable(),
}).strict()

/**
 * A booking as the invited requester sees it (GET /public/appointments/bookings/{id}): the requester's own name,
 * phone and email only, each null while the company hides that field. Never a partner id, the national id, notes
 * or any resource user. `first_bookable_date` and `last_bookable_date` are the days a slots request may name, in the
 * type's calendar: its today and that day plus the booking horizon. `awaits_confirmation` says the requester is asked to
 * confirm the scheduled time. `cancel_reason_required` says a cancel must name one of `cancel_reasons` (empty when the
 * company does not require one).
 */
export const AppointmentPublicBookingSchema = z.object({
  id: z.number().int().positive(),
  reference: z.string().nullable(),
  state: z.enum(['pending', 'scheduled', 'confirmed', 'canceled']),
  type_name: z.string(),
  duration_minutes: z.number().int().nonnegative(),
  location: z.string().nullable(),
  videocall_location: z.string().nullable(),
  timezone: z.string().min(1),
  start: utcTimestamp.nullable(),
  stop: utcTimestamp.nullable(),
  is_modifiable: z.boolean(),
  first_bookable_date: isoDate,
  last_bookable_date: isoDate,
  awaits_confirmation: z.boolean(),
  company_name: z.string(),
  company_contact: AppointmentPublicCompanyContactSchema,
  cancel_reason_required: z.boolean(),
  cancel_reasons: z.array(AppointmentPublicCancelReasonSchema),
  requester: z.object({
    name: z.string(),
    phone: z.string().nullable(),
    email: z.string().nullable(),
  }).strict(),
}).strict()

/** Query of GET /public/appointments/bookings/{id}: the access token only. */
export const AppointmentPublicBookingQuerySchema = z.object({
  access_token: accessToken,
}).strict()

/** Query of GET /public/appointments/bookings/{id}/slots: inclusive dates; `to` may not pass the company's booking horizon. */
export const AppointmentPublicSlotQuerySchema = z.object({
  access_token: accessToken,
  from: isoDate,
  to: isoDate,
}).strict()

/** Body of POST /public/appointments/bookings/{id}/schedule: schedules or reschedules on one of the listed slots. */
export const AppointmentPublicScheduleSchema = z.object({
  access_token: accessToken,
  start: utcTimestamp,
}).strict()

/** Body of POST /public/appointments/bookings/{id}/confirm. */
export const AppointmentPublicTokenSchema = z.object({
  access_token: accessToken,
}).strict()

/** Body of POST /public/appointments/bookings/{id}/cancel: the reason is required while the company asks for one. */
export const AppointmentPublicCancelSchema = z.object({
  access_token: accessToken,
  reason_id: z.number().int().positive(),
}).partial().required({ access_token: true }).strict()

export type AppointmentInvitation = z.infer<typeof AppointmentInvitationSchema>
export type AppointmentPublicCompanyContact = z.infer<typeof AppointmentPublicCompanyContactSchema>
export type AppointmentPublicBooking = z.infer<typeof AppointmentPublicBookingSchema>
export type AppointmentPublicBookingQuery = z.infer<typeof AppointmentPublicBookingQuerySchema>
export type AppointmentPublicSlotQuery = z.infer<typeof AppointmentPublicSlotQuerySchema>
export type AppointmentPublicSchedule = z.infer<typeof AppointmentPublicScheduleSchema>
export type AppointmentPublicToken = z.infer<typeof AppointmentPublicTokenSchema>
export type AppointmentPublicCancel = z.infer<typeof AppointmentPublicCancelSchema>
export type AppointmentPublicCancelReason = z.infer<typeof AppointmentPublicCancelReasonSchema>
