import { z } from 'zod'
import { agreementActorSchema, agreementFlowReasonSchema, agreementNextSchema, agreementStageSchema, agreementTurnSchema } from './agreement-flow.js'
import { cadenceSchema, moneySchema } from './schemas.js'

/** The vendor's tenants board: every commercial customer with its workspace, plus workspaces that have no customer yet. */
export const CLIENT_LIST_PAGE_SIZE = 25
export const clientStateFilters = ['awaiting_payment', 'activating', 'active', 'trial', 'past_due', 'failed', 'inactive', 'setup_required', 'no_workspace', 'no_commercial'] as const
export const clientStateFilterSchema = z.enum(clientStateFilters)
export const clientSubscriptionStateSchema = z.enum(['awaiting_payment', 'activating', 'active', 'trial', 'past_due', 'failed', 'inactive'])

/** Whose turn a deal is. `me` is the reader's own (the owner's for one who approves, the seller's for the seller, finance's for one who bills); `owing` is the customer's turn to pay. */
export const clientTurnFilters = ['me', 'owner', 'seller', 'finance', 'customer', 'owing', 'system'] as const
export const clientTurnFilterSchema = z.enum(clientTurnFilters)
/** The days ahead the next date (a trial's end or a renewal) may be. */
export const clientEndsFilters = [7, 14, 30, 60, 90] as const
export const clientSorts = ['next', '-next', 'amount', '-amount'] as const
export const clientSortSchema = z.enum(clientSorts)

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

/** The turn of the deal the row shows, as the agreement flow answers it, without the money of its invoice. `mine` says it is the reader's own turn. */
export const clientTurnSchema = z.strictObject({
  stage: agreementStageSchema, turn: agreementTurnSchema, next: agreementNextSchema, reason: agreementFlowReasonSchema.nullable(),
  since: z.iso.datetime(), on: day.nullable(), mine: z.boolean(),
})

/**
 * `customer_id` is null for a workspace without a commercial record; `tenant_id` is null before provisioning. `agreed`, `due` and `seller` are money and deal
 * facts: the server leaves them out for a role that does not read them. `apps`, `users` and `storage_mb` are what the deal in force agrees, or the deal being made.
 */
export const clientRowSchema = z.strictObject({
  customer_id: z.uuid().nullable(),
  tenant_id: z.uuid().nullable(),
  name: z.string().min(1),
  subscription_state: clientSubscriptionStateSchema.nullable(),
  /** A trial's end while it runs, otherwise the renewal day. Null when the subscription does not run. */
  renewal_at: day.nullable(),
  setup_required: z.boolean(),
  tenant_status: z.string().nullable(),
  apps: z.array(z.string().min(1)),
  users: z.number().int().min(0).nullable(),
  storage_mb: z.number().int().min(0).nullable(),
  turn: clientTurnSchema.nullable(),
  agreed: z.strictObject({ amount: moneySchema, cadence: cadenceSchema }).nullable().optional(),
  due: moneySchema.nullable().optional(),
  seller: agreementActorSchema.nullable().optional(),
}).refine(row => row.customer_id !== null || row.tenant_id !== null, { message: 'client_without_identity' })

/** What each figure above the board counts, over all customers. `owing.amounts` is the money, one sum per currency, and is left out for a role that does not read money. */
export const clientFiguresSchema = z.strictObject({
  /** Only for a reader who belongs to an audience that sees deals. */
  waiting_for_me: z.number().int().min(0).optional(),
  /** Only for a reader who bills; the amounts only when the role reads money too. */
  owing: z.strictObject({ count: z.number().int().min(0), amounts: z.array(moneySchema).optional() }).optional(),
  trials_ending: z.number().int().min(0),
  renewals: z.number().int().min(0),
})
/** Days that the figures of trials and renewals look ahead. */
export const CLIENT_TRIAL_DAYS = 7
export const CLIENT_RENEWAL_DAYS = 30

/** The values the filters offer: the apps of the deals and, for a role that reads sellers, the sellers. */
export const clientFacetsSchema = z.strictObject({ apps: z.array(z.string().min(1)), sellers: z.array(agreementActorSchema).optional() })

export const clientListSchema = z.strictObject({
  items: z.array(clientRowSchema), total: z.number().int().min(0),
  /** How many of the `total` customers are active. */
  active: z.number().int().min(0),
  facets: clientFacetsSchema, figures: clientFiguresSchema.optional(),
})

export type ClientStateFilter = z.infer<typeof clientStateFilterSchema>
export type ClientTurnFilter = z.infer<typeof clientTurnFilterSchema>
export type ClientSort = z.infer<typeof clientSortSchema>
export type ClientTurn = z.infer<typeof clientTurnSchema>
export type ClientRow = z.infer<typeof clientRowSchema>
export type ClientFigures = z.infer<typeof clientFiguresSchema>
export type ClientList = z.infer<typeof clientListSchema>
