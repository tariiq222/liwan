import { z } from 'zod'
import { FinanceZatcaModeSchema, FinanceZatcaReadinessSchema } from './setup'
import { day, FinanceRefSchema, list } from './shared'

/** A ZATCA validation message: the rule code when ZATCA gave one, and its text. */
export const FinanceZatcaMessageSchema = z.object({
  code: z.string().nullable(),
  message: z.string(),
}).strict()

export const FinanceZatcaSubmissionStateSchema = z.enum([
  'not_applicable', 'pending', 'retry', 'rejected', 'blocked', 'unauthorized', 'accepted',
])

/**
 * Where one document stands with ZATCA. `retry`: no verdict yet (ZATCA unreachable, a 5xx, or
 * warnings only; the errors hold ZATCA's codes when it gave any); `rejected` carries ZATCA's
 * validation errors; `blocked` is a local failure before any verdict (signing, certificate,
 * chain-head block, unexpected answer); `unauthorized`: ZATCA refused the journal certificate,
 * onboard again; `accepted` may carry warnings. `clearance` is a standard (B2B) invoice,
 * `reporting` a simplified (B2C) one.
 */
export const FinanceZatcaSubmissionSchema = z.object({
  state: FinanceZatcaSubmissionStateSchema,
  mode: z.enum(['clearance', 'reporting']).nullable(),
  errors: z.array(FinanceZatcaMessageSchema),
  warnings: z.array(FinanceZatcaMessageSchema),
  qr_present: z.boolean(),
  /** Manual retries made so far. */
  retry_count: z.number().int().nonnegative(),
  /** The last manual send; null before any. */
  last_attempt_at: z.string().datetime().nullable(),
  /** When the next retry is allowed (an escalating spacing after the last send); null before any manual send and once final. */
  next_retry_at: z.string().datetime().nullable(),
  /** The environment the document was created in (`sandbox` and `preprod` make a test document), never sent to another; null without a ZATCA document. */
  environment: FinanceZatcaModeSchema.nullable(),
}).strict()

/**
 * The documents of the current company still waiting on ZATCA: `to_send` waits for the stock cron or a
 * manual submit, `retry` got no verdict (warnings, or ZATCA unreachable) and is retried by the cron, `rejected`
 * carries ZATCA's validation errors, `blocked` failed locally before any verdict; both need a correction.
 */
export const FinanceZatcaBacklogSchema = z.object({
  to_send: z.number().int().nonnegative(),
  retry: z.number().int().nonnegative(),
  rejected: z.number().int().nonnegative(),
  blocked: z.number().int().nonnegative(),
}).strict()

/**
 * GET /finance/zatca/status: the onboarding readiness, the submission backlog, the overdue reporting count and
 * `test_documents`, the documents a test environment (sandbox or simulation) accepted in the company and its branches.
 * `environment_editable` is false on a branch: the environment is its root company's. `test_documents_allowed` is true only on
 * a test installation, where a link to a test environment counts and its documents never reach ZATCA as real ones.
 */
export const FinanceZatcaStatusSchema = FinanceZatcaReadinessSchema.extend({
  backlog: FinanceZatcaBacklogSchema,
  overdue_reporting: z.number().int().nonnegative(),
  test_documents: z.number().int().nonnegative(),
  environment_editable: z.boolean(),
  test_documents_allowed: z.boolean(),
}).strict()

/**
 * The mode request binds the exact target name and never carries a company or credential. Moving to production also
 * carries the taxpayer's acknowledgement that the portal access, OTPs, revocations and the invoices' correctness are its own.
 * When test documents exist, the request also acknowledges them and echoes the count the user saw (`test_documents`).
 */
export const FINANCE_ZATCA_ENVIRONMENT_NAMES = { sandbox: 'SANDBOX', preprod: 'SIMULATION', prod: 'PRODUCTION' } as const
export const FinanceZatcaModeInputSchema = z.object({
  mode: FinanceZatcaModeSchema,
  confirmation: z.string(),
  acknowledge_responsibility: z.boolean().optional(),
  acknowledge_test_documents: z.boolean().optional(),
  test_documents: z.number().int().nonnegative().optional(),
}).strict()
  .refine(value => value.confirmation === FINANCE_ZATCA_ENVIRONMENT_NAMES[value.mode], { path: ['confirmation'] })
  .refine(value => value.mode !== 'prod' || value.acknowledge_responsibility === true, { path: ['acknowledge_responsibility'] })

/** The answer to the mode request: the environment the company is in now, whether this call moved it and how many test documents it left behind. */
export const FinanceZatcaModeResultSchema = z.object({
  api_mode: FinanceZatcaModeSchema,
  changed: z.boolean(),
  test_documents: z.number().int().nonnegative(),
}).strict()

/** POST /finance/zatca/journals/{id}/onboard: the six-digit one-time password of the Fatoora portal. */
export const FinanceZatcaOnboardInputSchema = z.object({
  otp: z.string().regex(/^\d{6}$/),
}).strict()

/**
 * GET /finance/zatca/documents[?state=]: the work list of e-invoices ZATCA has not accepted, oldest first. `state` filters on
 * pending, retry, rejected, blocked or unauthorized (the states of a submission that are not final).
 */
export const FinanceZatcaWaitingDocumentSchema = z.object({
  invoice: FinanceRefSchema,
  partner: FinanceRefSchema.nullable(),
  date: day.nullable(),
  amount_total: z.number(),
  move_type: z.string(),
  submission: FinanceZatcaSubmissionSchema,
}).strict()
export const FinanceZatcaWaitingDocumentListSchema = list(FinanceZatcaWaitingDocumentSchema)

export const FinanceZatcaErrorCodeSchema = z.enum([
  'zatca_unavailable', 'zatca_rejected', 'zatca_local_error', 'zatca_unauthorized', 'zatca_mode_not_allowed',
  'zatca_environment_is_set_on_the_root', 'zatca_environment_busy', 'zatca_backlog_pending', 'zatca_responsibility_not_acknowledged', 'zatca_test_documents_not_acknowledged',
  'zatca_certificate_still_valid',
  'zatca_not_onboarded', 'zatca_not_applicable', 'zatca_test_document', 'company_profile_incomplete', 'retry_too_soon',
])

export type FinanceZatcaMessage = z.infer<typeof FinanceZatcaMessageSchema>
export type FinanceZatcaBacklog = z.infer<typeof FinanceZatcaBacklogSchema>
export type FinanceZatcaStatus = z.infer<typeof FinanceZatcaStatusSchema>
export type FinanceZatcaWaitingDocument = z.infer<typeof FinanceZatcaWaitingDocumentSchema>
export type FinanceZatcaSubmission = z.infer<typeof FinanceZatcaSubmissionSchema>
export type FinanceZatcaModeInput = z.infer<typeof FinanceZatcaModeInputSchema>
export type FinanceZatcaOnboardInput = z.infer<typeof FinanceZatcaOnboardInputSchema>
