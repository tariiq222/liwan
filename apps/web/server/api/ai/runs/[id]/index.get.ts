import { getRouterParam } from 'h3'
import { AiRunStatusSchema } from '@liwan/contracts'
import { serviceFetch } from '../../../../utils/ai/upstream'
import { conversationMode, runSession } from '../../../../utils/ai/session'
import { needsApproval } from '../../../../utils/ai/pump'
import { restoreValue } from '../../../../utils/ai/outbound'
import { toolSummary } from '../../../../utils/ai/summary'
import { runIdParam } from '../../../../utils/ai/runId'

export default defineEventHandler(async (event) => {
  const id = runIdParam(getRouterParam(event, 'id') ?? event.context.params?.id)
  // The mode is the conversation's own (its first message's audit row), never the browser's.
  const mode = (await conversationMode(event, id)) ?? 'assistant'
  const session = await runSession(event, mode)
  const response = await serviceFetch(event, 'GET', `/v1/runs/${encodeURIComponent(id)}`, session.owner)
  if (response.status === 404) throw createError({ statusCode: 404, data: { code: 'not_found', message: 'run not found' } })
  if (!response.ok) throw createError({ statusCode: 502, data: { code: 'ai_upstream', message: `AI service status ${response.status}` } })
  const { company: _company, billing: _billing, pending: serviceCall, ...rest } = AiRunStatusSchema.parse(await response.json())
  // The card's two sentences are read again from Odoo for the call as the service holds it; null when Odoo cannot describe it.
  const summary = serviceCall ? await toolSummary(event, session, serviceCall) : null
  // The history carries the tokens the service was given; the user reads the real values.
  const run = restoreValue({ ...rest, pending: serviceCall && { ...serviceCall, summary_ar: summary?.ar ?? null, summary_en: summary?.en ?? null } }, session.tokenKey)
  // A read the administrator set to approval after the run began is shown as a card to approve, never as a retry.
  if (run.pending?.kind === 'read' && needsApproval(session, run.pending)) run.pending = { ...run.pending, requires_approval: true }
  return { ...run, mode }
})
