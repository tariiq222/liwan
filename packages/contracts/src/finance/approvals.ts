import { z } from 'zod'
import { PersonRefSchema } from '../common/person'
import { OperationProcessSchema, OperationRequestSchema, OperationReviewerResolversSchema, OperationStageApprovalModeSchema } from '../operations'
import { FinancePostingKindSchema } from './settings'
import { financeActions, financeApprovalBlockReasons, id, revision } from './shared'

export const FinanceApprovalStatusSchema = z.enum([
  'not_required', 'not_submitted', 'pending', 'approved', 'rejected', 'withdrawn',
])

/** On a still-draft approved document, `withdraw` releases the approval without changing its audit history. */
export const FinanceApprovalActionSchema = z.enum(['submit', 'approve', 'reject', 'withdraw'])

export const FinanceApprovalSummarySchema = z.object({
  required: z.boolean(),
  status: FinanceApprovalStatusSchema,
  frozen: z.boolean(),
  request_id: id.nullable(),
  revision: revision.nullable(),
  document_revision: revision,
  ...financeActions(FinanceApprovalActionSchema),
}).strict()

const reviewer = PersonRefSchema.extend({ id, user_id: id }).strict()
const resolverKey = z.literal('finance_reviewers')
const requestStep = OperationRequestSchema.shape.steps.element.extend({
  resolver: resolverKey.nullable(),
  reviewers: z.array(reviewer),
}).strict()
const requestEvent = OperationRequestSchema.shape.events.element.extend({ actor: reviewer }).strict()

/** GET /finance/{invoices,entries,payments}/{id}/approval, also embedded on the corresponding record detail. */
export const FinanceApprovalDetailSchema = FinanceApprovalSummarySchema.extend({
  steps: z.array(requestStep).nullable(),
  events: z.array(requestEvent).nullable(),
  cycle: revision.nullable(),
  process_revision: revision.nullable(),
}).strict()

// Every approval action returns the updated invoice, journal entry, or payment detail, not just the approval block.
export const FinanceApprovalSubmitSchema = z.object({ document_revision: revision }).strict()

const decision = z.object({ request_id: id, revision }).strict()
const requiredNote = z.string().max(4000).refine(value => value.trim().length > 0, 'A nonblank reason is required')

export const FinanceApprovalApproveSchema = decision.extend({ comment: z.string().max(4000).optional() }).strict()
export const FinanceApprovalRejectSchema = decision.extend({ comment: requiredNote }).strict()
export const FinanceApprovalWithdrawSchema = decision.extend({ reason: requiredNote }).strict()

const processStep = OperationProcessSchema.shape.steps.element.extend({
  resolver: resolverKey.nullable(),
  reviewers: z.array(reviewer),
}).strict()

const processSummary = OperationProcessSchema.pick({ id: true, name: true, revision: true }).extend({
  steps: z.array(processStep.pick({ name: true, resolver: true, resolver_label: true, reviewers: true }).strict()),
}).strict()

/** GET /finance/approval-processes/{kind}, also returned after creating a default or archiving a process. */
export const FinanceApprovalProcessBindingSchema = z.object({
  process: processSummary.nullable(),
  processes: z.array(processSummary),
  href: z.string().nullable(),
  can_manage: z.boolean(),
}).strict()

/** Uses the settings revision; archiving a particular process instead uses its process revision. */
export const FinanceApprovalDefaultProcessSchema = z.object({ revision }).strict()
export const FinanceApprovalProcessArchiveSchema = FinanceApprovalDefaultProcessSchema

/** GET or PATCH /finance/approval-processes/{kind}/editor returns the published work-process definition. */
export const FinanceApprovalProcessEditorSchema = OperationProcessSchema.extend({
  purpose: z.literal('work'),
  state: z.literal('published'),
  execution_kind: z.templateLiteral(['finance_', FinancePostingKindSchema]),
  steps: z.array(processStep),
}).strict()

export const FinanceApprovalProcessEditorQuerySchema = z.object({ process_id: id }).strict()

const name = z.string().max(200).refine(value => value.trim().length > 0, 'A nonblank name is required')
const editorStep = z.object({
  name,
  resolver: resolverKey.nullable().optional(),
  reviewer_ids: z.array(id).max(20),
}).strict().refine(step => (step.resolver != null) !== (step.reviewer_ids.length > 0), {
  path: ['reviewer_ids'],
  message: 'Choose named reviewers or a resolver, not both',
})

export const FinanceApprovalProcessEditorPatchSchema = FinanceApprovalProcessEditorQuerySchema.extend({
  revision,
  name,
  description: z.string().max(20000).optional(),
  stage_approval_mode: OperationStageApprovalModeSchema.optional(),
  steps: z.array(editorStep).min(1).max(20),
}).strict()

export const FinanceApprovalResolverListSchema = OperationReviewerResolversSchema.extend({
  items: z.array(OperationReviewerResolversSchema.shape.items.element.extend({ key: resolverKey }).strict()),
}).strict()

export const FinanceApprovalErrorCodeSchema = z.enum([
  ...financeApprovalBlockReasons,
  'conflict', 'invalid', 'not_found', 'not_draft', 'forbidden', 'module_disabled', 'feature_not_included', 'execution_failed',
])

export type FinanceApprovalStatus = z.infer<typeof FinanceApprovalStatusSchema>
export type FinanceApprovalAction = z.infer<typeof FinanceApprovalActionSchema>
export type FinanceApprovalSummary = z.infer<typeof FinanceApprovalSummarySchema>
export type FinanceApprovalDetail = z.infer<typeof FinanceApprovalDetailSchema>
export type FinanceApprovalSubmit = z.infer<typeof FinanceApprovalSubmitSchema>
export type FinanceApprovalApprove = z.infer<typeof FinanceApprovalApproveSchema>
export type FinanceApprovalReject = z.infer<typeof FinanceApprovalRejectSchema>
export type FinanceApprovalWithdraw = z.infer<typeof FinanceApprovalWithdrawSchema>
export type FinanceApprovalProcessBinding = z.infer<typeof FinanceApprovalProcessBindingSchema>
export type FinanceApprovalDefaultProcess = z.infer<typeof FinanceApprovalDefaultProcessSchema>
export type FinanceApprovalProcessArchive = z.infer<typeof FinanceApprovalProcessArchiveSchema>
export type FinanceApprovalProcessEditor = z.infer<typeof FinanceApprovalProcessEditorSchema>
export type FinanceApprovalProcessEditorQuery = z.infer<typeof FinanceApprovalProcessEditorQuerySchema>
export type FinanceApprovalProcessEditorPatch = z.infer<typeof FinanceApprovalProcessEditorPatchSchema>
export type FinanceApprovalResolverList = z.infer<typeof FinanceApprovalResolverListSchema>
export type FinanceApprovalErrorCode = z.infer<typeof FinanceApprovalErrorCodeSchema>
