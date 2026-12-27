import { randomBytes } from 'node:crypto'
import { createEventStream, getCookie } from 'h3'
import { AI_MESSAGE_MAX, AiStartRequestSchema } from '@liwan/contracts'
import { audit, relay, withheldEvents } from '../../../utils/ai/pump'
import { serviceFetch } from '../../../utils/ai/upstream'
import { runLocale } from '../../../utils/ai/runLocale'
import { assertRunnable, runPolicy } from '../../../utils/ai/policy'
import { protectText } from '../../../utils/ai/outbound'
import { isRunId } from '../../../utils/ai/runId'
import { conversationMode, runSession } from '../../../utils/ai/session'
import { boundedTenantJson } from '../../../utils/tenantTransport'

// One message (the contract allows 8000 characters) plus the run id and the page context around it: 64 KiB is generous,
// and the body is refused with a 413 before it is parsed (issue #479).
const MAX_BODY = 64 * 1024

export default defineEventHandler(async (event) => {
  assertSameSiteJson(event)
  const parsed = AiStartRequestSchema.safeParse(await boundedTenantJson<Record<string, unknown>>(event, MAX_BODY))
  if (!parsed.success) throw createError({ statusCode: 422, data: { code: 'invalid', message: 'invalid request', field: String(parsed.error.issues[0]?.path[0] ?? 'body') } })
  const { message, run_id: continued, context, mode } = parsed.data
  if (continued && !isRunId(continued)) throw createError({ statusCode: 422, data: { code: 'invalid', message: 'invalid request', field: 'run_id' } })
  // A continued conversation keeps the mode it started in, whatever the browser sends (Odoo refuses a mismatch anyway).
  const started = continued ? await conversationMode(event, continued) : null
  const session = await runSession(event, started ?? mode ?? 'assistant')
  await assertRunnable(event, session)
  // The outbound data policy (spec 2026-11-04 §6.12): sentences with a sensitive term, identity numbers, IBANs and card numbers
  // leave withheld, phone numbers and emails as tokens. Any of them can be longer than what it replaces, so the message is
  // measured again before anything is counted.
  const outbound = protectText(message, session.tokenKey)
  if (outbound.length > AI_MESSAGE_MAX) throw createError({ statusCode: 422, data: { code: 'invalid', message: 'the message is too long once sensitive values are protected', field: 'message' } })
  // This server names a new run, so its first `message` audit already carries the run id and the message is still counted before the service is reached.
  const runId = continued ?? `r_${randomBytes(12).toString('hex')}`
  // A setup or help message spends the vendor's assistance budget, never the package's messages; its audit kind is its mode.
  // Odoo admits the run under the billing it stamps on that row, from the tenant's settings at that moment; the policy read
  // above may be older. The row names the provider mode this request sends the service, and Odoo writes nothing and answers
  // 409 `run_billing_changed` when the provider was switched in between: no run starts whose start Odoo never checked (the
  // balance, for the platform provider) and whose receipts it would refuse. The user sends the message again.
  // The row Odoo writes is the turn: the service keeps its id for the run (a resume continues it) and names it on every
  // call it reports, so each usage receipt is billed against its own turn, never a later start in the conversation.
  const policy = runPolicy(session)
  const turn = await audit(event, { conversation_id: runId, kind: session.mode === 'assistant' ? 'message' : session.mode, tool_name: null, input: null, result: 'ok', http_status: null, draft: null, approved: null, expected_billing: policy.provider_mode })
  const locale = runLocale(getCookie(event, 'liwan-locale'))
  const response = await serviceFetch(event, 'POST', '/v1/runs', session.owner, {
    tenant: session.owner.tenant, user_ref: session.owner.user, locale, message: outbound,
    context: context ?? null, tools: session.tools, agents: session.agents, company: session.company, limits: session.limits, policy, turn_id: turn.id, ...(continued ? { run_id: continued } : { new_run_id: runId }),
  })
  return relay(event, session, createEventStream(event), response, { runId, preface: withheldEvents('message', outbound) })
})
