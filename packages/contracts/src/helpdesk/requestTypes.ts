import { z } from 'zod'

// The product intake of the Support Desk (odoo-addons/liwan_helpdesk): the five kinds of request a product sends with an
// integration key, the body of `POST /api/v1/integration/helpdesk/tickets`, its answer, and what a tenant decides about
// each kind (`GET /api/v1/helpdesk/request-types`, `PATCH /api/v1/helpdesk/request-types/<code>`).

export const REQUEST_TYPE_CODES = ['feedback', 'issue', 'app_trial', 'subscription_change', 'subscription_cancel'] as const
export const RequestTypeCodeSchema = z.enum(REQUEST_TYPE_CODES)

const NEXT_STEP_MAX = 500
// Text is data: a control character is refused everywhere, except that the body keeps its line breaks and tabs.
const CONTROL = /\p{Cc}/u
const BODY_CONTROL = /(?![\n\r\t])\p{Cc}/u
const oneLine = (max: number) => z.string().trim().min(1).max(max).refine(value => !CONTROL.test(value), 'control characters')
const multiLine = (max: number) => z.string().trim().min(1).max(max).refine(value => !BODY_CONTROL.test(value), 'control characters')

/** The body a product sends; it names no customer, the ticket belongs to the key's own. */
export const HelpdeskRequestSchema = z.strictObject({
  type: RequestTypeCodeSchema,
  subject: oneLine(200),
  body: multiLine(5000),
  application: oneLine(64).optional(),
  page: oneLine(2048).refine(value => value.startsWith('/'), 'must start with /').optional(),
  user: z.strictObject({
    name: oneLine(200),
    email: oneLine(254).refine(value => value.split('@').length === 2 && !/\s/.test(value) && !value.startsWith('@') && !value.endsWith('@'), 'email'),
    login: oneLine(200),
  }),
})

/** What the product shows its user: the ticket number, the customer page of the ticket and the tenant's next step text. */
export const HelpdeskRequestAnswerSchema = z.strictObject({
  ticket_number: z.string().min(1),
  follow_up_url: z.url({ protocol: /^https$/ }),
  next_step: z.string().min(1),
})

export const RequestTypeSchema = z.strictObject({
  code: RequestTypeCodeSchema,
  team: z.strictObject({ id: z.number().int().positive(), name: z.string() }).nullable(),
  next_step_ar: z.string().min(1).max(NEXT_STEP_MAX),
  next_step_en: z.string().min(1).max(NEXT_STEP_MAX),
})

/** Always the five kinds, in the fixed order, with the declared defaults filled in. */
export const RequestTypeListSchema = z.strictObject({
  items: z.array(RequestTypeSchema),
  total: z.number().int().nonnegative(),
})

/** `PATCH`: any subset; a `null` team clears it. */
export const RequestTypeUpdateSchema = z.strictObject({
  team_id: z.number().int().positive().nullable().optional(),
  next_step_ar: z.string().trim().min(1).max(NEXT_STEP_MAX).optional(),
  next_step_en: z.string().trim().min(1).max(NEXT_STEP_MAX).optional(),
})

export type RequestTypeCode = z.infer<typeof RequestTypeCodeSchema>
export type HelpdeskRequest = z.infer<typeof HelpdeskRequestSchema>
export type HelpdeskRequestAnswer = z.infer<typeof HelpdeskRequestAnswerSchema>
export type RequestType = z.infer<typeof RequestTypeSchema>
export type RequestTypeList = z.infer<typeof RequestTypeListSchema>
export type RequestTypeUpdate = z.infer<typeof RequestTypeUpdateSchema>
