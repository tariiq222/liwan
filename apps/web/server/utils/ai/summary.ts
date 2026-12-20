import type { H3Event } from 'h3'
import { AiToolPreviewResponseSchema } from '@liwan/contracts'
import { restoreValue } from './outbound'
import type { RunSession } from './session'
import { logFailure, odooJson, type SignalOption } from './upstream'

export type ToolSummary = { ar: string; en: string }

/**
 * The two sentences an approval card shows for one call, or null when Odoo could not build them. A read has no preview call:
 * its sentence is the tool's catalog description. A write or draft is described by Odoo from the caller's own records
 * (`POST /api/v1/ai/tools/preview`), with the real input the tool would get, in the run's mode: the user's consent never rests
 * on the model's words, and the sentence is never sent to the AI service. Never throws: a refusal, a timeout, a browser that
 * left and a company switched mid-request all give null, as the neighbouring Odoo calls of a run do.
 */
export async function toolSummary(event: H3Event, session: RunSession, call: { tool: string; input: Record<string, unknown> }, signal?: SignalOption): Promise<ToolSummary | null> {
  const tool = session.byName.get(call.tool)
  if (!tool) return null
  if (tool.kind === 'read') return tool.description
  try {
    const body = { tool: tool.name, input: restoreValue(call.input, session.tokenKey), ...(session.mode === 'assistant' ? {} : { mode: session.mode }) }
    const answer = await odooJson(event, 'POST', '/api/v1/ai/tools/preview', { body, signal })
    const parsed = AiToolPreviewResponseSchema.safeParse(answer.body)
    return answer.status === 200 && parsed.success ? parsed.data.summary : null
  } catch (error) {
    logFailure('preview failed', error)
    return null
  }
}
