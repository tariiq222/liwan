import { isError, type createEventStream, type H3Event } from 'h3'
import { AiAuditReceiptSchema, type AiAuditReceipt, type AiAuditRequest, type AiTool } from '@liwan/contracts'
import { buildToolRequest, toolError, toolResultFromUpstream, type ToolResult } from './executor'
import { clientSignal, forwardUpstream, logFailure, odooJson, readSse, serviceFetch, type SignalOption } from './upstream'
import { createUsageLedger, type UsageLedger } from './usage'
import type { RunSession } from './session'
import { runPolicy } from './policy'
import { restoreValue, streamRestorer } from './outbound'
import { toolSummary } from './summary'
import { carriesWithheld } from '../../../shared/utils/sensitiveValues'

export type ExecutableKind = 'read' | 'write_light'
export type ToolCall = { call_id: string; tool: string; agent: string; input: Record<string, unknown> }

/**
 * Record one audit row as the caller and return Odoo's receipt; the receipt of a row that starts a run names the turn
 * (`id`) every usage receipt of that run is billed against. Odoo's refusal (limit reached, unknown tool, no capability) is forwarded.
 */
export async function audit(event: H3Event, body: AiAuditRequest, signal?: SignalOption): Promise<AiAuditReceipt> {
  const receipt = await odooJson(event, 'POST', '/api/v1/ai/audit', { body, signal })
  if (receipt.status !== 200) forwardUpstream(receipt)
  return AiAuditReceiptSchema.parse(receipt.body)
}

/** Audit one row without ever throwing; returns whether Odoo recorded it. */
export async function tryAudit(event: H3Event, body: AiAuditRequest, signal?: SignalOption): Promise<boolean> {
  try { await audit(event, body, signal) } catch (error) { logFailure('audit failed', error); return false }
  return true
}

const upstreamUnavailable = (): ToolResult => ({ ok: false, error: { code: 'upstream_unavailable', message: 'Odoo is unavailable' } })

export type ExecuteOptions = { signal?: SignalOption; onAuditFailed?: () => void }

/**
 * Executes one tool of the request's own catalog as the caller and audits it. Only `read` and `write_light` tools are ever
 * executed here, and only under the kind the call claims; anything else is answered as a failed result without calling Odoo.
 * Never throws: an Odoo network failure or timeout becomes `upstream_unavailable`, and a failed audit is reported through
 * `onAuditFailed` while the real result is still returned.
 */
export async function executeTool(event: H3Event, session: RunSession, runId: string, kind: ExecutableKind, call: ToolCall, options: ExecuteOptions = {}): Promise<ToolResult> {
  const tool: AiTool | undefined = session.byName.get(call.tool)
  if (!tool) return toolError('unknown_tool', `${call.tool} is not in the catalog`)
  if ((tool.kind !== 'read' && tool.kind !== 'write_light') || tool.kind !== kind) {
    return toolError('not_executable', `${call.tool} cannot be executed as ${kind}`)
  }
  // The model names a mobile number or an email by the token it was given; the tool and its audit get the value again.
  const input = restoreValue(call.input, session.tokenKey)
  let built
  try { built = buildToolRequest(tool, input) } catch (error) {
    return toolError('invalid_arguments', (error as Error).message)
  }
  let result: ToolResult
  let status: number | null = null
  try {
    const upstream = await odooJson(event, built.method, built.path, { query: built.query, body: built.body, signal: options.signal })
    status = upstream.status
    result = toolResultFromUpstream(upstream.status, upstream.body, tool, session.blockedFields, session.tokenKey)
  } catch (error) {
    logFailure('odoo call failed', error)
    result = upstreamUnavailable()
  }
  const recorded = await tryAudit(event, {
    conversation_id: runId, kind, agent: call.agent, tool_name: tool.name, input,
    result: result.ok ? 'ok' : status === 403 ? 'denied' : 'failed', http_status: status, draft: null, approved: null,
  }, options.signal)
  if (!recorded) options.onAuditFailed?.()
  return result
}

/** A tool_request the server or the browser acts on must name a catalog tool of the same kind. */
function inCatalogAs(session: RunSession, call: ToolCall, kind: ToolRequestEvent['kind']): boolean {
  return session.byName.get(call.tool)?.kind === kind
}

/**
 * Whether a read waits for the user: the administrator's setting in this request's catalog decides, never the service's
 * word alone, so a read set to approval can never run before the user says so.
 */
export function needsApproval(session: RunSession, call: { tool: string; requires_approval: boolean }): boolean {
  return call.requires_approval || session.byName.get(call.tool)?.requires_approval === true
}

/** Only an error this server built with `createError` may speak: anything else is a fixed text and its class name, never its message. */
export function errorEvent(error: unknown) {
  if (isError(error)) {
    const data = error.data as { code?: unknown; message?: unknown } | undefined
    return { event: 'error', data: JSON.stringify({ code: typeof data?.code === 'string' ? data.code : 'internal', message: String(data?.message ?? error.message) }) }
  }
  return { event: 'error', data: JSON.stringify({ code: 'internal', message: `Unexpected error (${(error as object | null)?.constructor?.name ?? 'unknown'})` }) }
}
export const resumeFailedEvent = () => ({ event: 'error', data: JSON.stringify({ code: 'resume_failed', message: 'The action ran but the assistant could not continue' }) })
export const auditFailedEvent = () => ({ event: 'error', data: JSON.stringify({ code: 'audit_failed', message: 'The action ran but its audit record could not be saved' }) })
export const doneEvent = (status: 'failed') => ({ event: 'done', data: JSON.stringify({ status }) })
/** What tells the browser that something of `sent`, as it leaves for the AI service, was withheld for good: only where, never what. */
export const withheldEvents = (source: 'message' | 'tool', sent: unknown): StreamEvent[] => (
  carriesWithheld(JSON.stringify(sent)) ? [{ event: 'withheld', data: JSON.stringify({ source }) }] : []
)
const push = (stream: EventStream, name: string, data: unknown) => stream.push({ event: name, data: JSON.stringify(data) })

type EventStream = ReturnType<typeof createEventStream>
export type StreamEvent = { event: string; data: string }
type ToolRequestEvent = ToolCall & { kind: 'read' | 'write_light' | 'draft'; requires_approval: boolean }
/** A call this server answers itself: `unknown_tool` for a call the catalog does not back, `preview_unavailable` when its card could not be described. */
type Action = { kind: 'read'; call: ToolRequestEvent } | { kind: 'unknown'; call: ToolCall; code: 'unknown_tool' | 'preview_unavailable'; message: string }
/** `runId`: the run this stream belongs to (named by this server for a new run, taken from the route for a resume); the service must echo it.
 * `shielded`: a claimed write was executed, so the service stream is read to its end even when the browser is gone (silently).
 * `preface`: the events the stream opens with (the result of a read the server ran again, what was withheld from the assistant). */
export type PumpOptions = { runId: string; auditFailed?: boolean; shielded?: boolean; preface?: StreamEvent[] }

/** The events of one service stream that concern the browser: the provider usage events are taken out first (counted even when the browser is gone), and the attempts left open when the stream ends are closed. */
async function* serviceEvents(response: Response, usage: UsageLedger): AsyncGenerator<[string, any]> {
  try {
    for await (const [name, data] of readSse(response)) if (!usage.observe(name, data)) yield [name, data]
  } finally {
    usage.endStream()
  }
}

/**
 * Relays the service stream to the browser. A tool_request the server must answer (a read, or a call the catalog does not back)
 * is acted on only after that service stream delivered its `done` and the reader was cancelled, so the service has saved its
 * waiting state before the resume arrives. Every stream ends with exactly one `done`; a failed audit shows up as `audit_failed`
 * just before it. When the browser is gone nothing more is executed or resumed; a shielded stream is still read to its end,
 * without pushing, so the run settles. The provider attempts the service reports (`model_call`, `model_usage`) are counted even
 * then, never relayed, and gathered in `usage`; `relay` sends them to Odoo once the browser stream is closed, so the report never
 * keeps the browser waiting.
 */
export async function pumpRun(event: H3Event, session: RunSession, stream: EventStream, response: Response, options: PumpOptions, usage: UsageLedger): Promise<void> {
  const gone = clientSignal(event)
  const { runId } = options
  for (const item of options.preface ?? []) await stream.push(item)
  let auditFailed = options.auditFailed ?? false
  let announced = false
  let finalDone: unknown = { status: 'failed' }
  // A read this server turned into a card (its catalog asks for approval, the run's tool list did not): the run now waits
  // for the user, whatever status the service reported.
  let upgraded = false
  // Everything the browser hears carries the real values again: whole events at once, the streamed text piece by piece.
  const restorer = streamRestorer(session.tokenKey)
  const show = async (name: string, data: unknown) => {
    if (name === 'token') {
      const text = restorer.push((data as { text: string }).text)
      if (text) await push(stream, 'token', { text })
      return
    }
    const rest = restorer.flush()
    if (rest) await push(stream, 'token', { text: rest })
    await push(stream, name, restoreValue(data, session.tokenKey))
  }
  let next: Response | null = response
  while (next) {
    const current: Response = next
    next = null
    let action: Action | null = null
    for await (const [name, data] of serviceEvents(current, usage)) {
      if (gone.aborted) {
        if (options.shielded) continue
        return
      }
      if (name === 'run') {
        if (data.run_id !== runId) throw createError({ statusCode: 502, data: { code: 'ai_upstream', message: 'AI service answered for another run' } })
        // A resumed service stream announces the run again; the browser hears it once.
        if (announced) continue
        announced = true
      }
      if (name === 'done') {
        // The done of a stream that is about to be resumed is not the end of the run.
        if (!action) finalDone = upgraded && data.status === 'waiting_tool' ? { ...data, status: 'waiting_user' } : data
        break
      }
      if (name === 'tool_request') {
        if (action) continue
        if (!inCatalogAs(session, data, data.kind)) {
          // The browser never hears of it and nothing is audited; the service run is told and ends cleanly.
          action = { kind: 'unknown', call: data, code: 'unknown_tool', message: `${data.tool} is not a ${data.kind} tool of the catalog` }
          continue
        }
        // The card's sentence comes from Odoo, never from the model or the service. Without it there is no card to consent to:
        // the call is answered as a tool error, and a draft is not audited as proposed.
        const summary = await toolSummary(event, session, data)
        if (gone.aborted) {
          if (options.shielded) continue
          return
        }
        if (!summary) {
          action = { kind: 'unknown', call: data, code: 'preview_unavailable', message: `the details of ${data.tool} could not be shown` }
          continue
        }
        if (data.kind === 'read' && !needsApproval(session, data)) {
          action = { kind: 'read', call: data }
        } else if (data.kind === 'read') {
          // The catalog asks for approval although the run's tool list did not (it changed since): the browser shows a card.
          data.requires_approval = true
          upgraded = true
        } else if (data.kind === 'draft') {
          const draft = restoreValue(data.input, session.tokenKey)
          const recorded = await tryAudit(event, { conversation_id: runId, kind: 'draft', agent: data.agent, tool_name: data.tool, input: draft, result: 'proposed', http_status: null, draft, approved: null })
          auditFailed ||= !recorded
        }
        await show(name, { ...data, summary_ar: summary.ar, summary_en: summary.en })
        continue
      }
      await show(name, data)
    }
    if (gone.aborted) return
    if (!action) break
    const { call } = action
    let result: ToolResult
    if (action.kind === 'read') {
      result = await executeTool(event, session, runId, 'read', call, { onAuditFailed: () => { auditFailed = true } })
      if (gone.aborted) return
      await show('tool_result', { call_id: call.call_id, tool: call.tool, kind: 'read', ok: result.ok })
      for (const item of withheldEvents('tool', result)) await stream.push(item)
    } else {
      result = toolError(action.code, action.message)
    }
    next = await serviceFetch(event, 'POST', `/v1/runs/${encodeURIComponent(runId)}/resume`, session.owner, { call_id: call.call_id, result, policy: runPolicy(session) })
  }
  const rest = restorer.flush()
  if (rest) await push(stream, 'token', { text: rest })
  if (auditFailed) await stream.push(auditFailedEvent())
  await stream.push({ event: 'done', data: JSON.stringify(finalDone) })
}

/** Answers with a stream that carries only the given events (then closes): for a failure after the request was already accepted. */
export function settle(stream: EventStream, events: StreamEvent[]) {
  Promise.resolve()
    .then(async () => { for (const item of events) await stream.push(item) })
    .finally(() => stream.close())
    .catch(error => logFailure('stream close failed', error))
  return stream.send()
}

/** Starts the pump in the background and returns the stream response; errors reach the browser as an `error` event followed by `done`. */
export function relay(event: H3Event, session: RunSession, stream: EventStream, response: Response, options: PumpOptions) {
  const usage = createUsageLedger()
  pumpRun(event, session, stream, response, options, usage)
    .catch(async (error) => {
      if (clientSignal(event).aborted) { logFailure('stream after disconnect failed', error); return }
      try {
        await stream.push(errorEvent(error))
        await stream.push(doneEvent('failed'))
      } catch (pushError) { logFailure('stream push failed', pushError) }
    })
    .finally(() => stream.close())
    .catch(error => logFailure('stream close failed', error))
    // The browser stream is closed before the usage report, so a slow or failing Odoo write never holds the UI busy.
    .finally(() => usage.flush(event, options.runId, session))
  return stream.send()
}
