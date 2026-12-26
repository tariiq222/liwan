import http from 'node:http'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AiUsageServiceBatchSchema } from '@liwan/contracts'
import { usageBearer } from '../recorder'
import { appendResponseHeader, createApp, createError, createEventStream, defineEventHandler, getCookie, getHeader, getQuery, getRequestHeader, getRouterParam, readBody, setResponseHeader, toNodeListener } from 'h3'

// Every charge to a budget of the session admission; no client address is attested here, so each one is a session's own.
const charges = vi.hoisted(() => [] as string[])
vi.mock('../../apiSessionBudget', async (original) => {
  const { createKeyedBudget } = await original<typeof import('../../apiSessionBudget')>()
  return { createKeyedBudget: (options: Parameters<typeof createKeyedBudget>[0]) => {
    const budget = createKeyedBudget(options)
    return { ...budget, charge: (key: string) => { charges.push(key); return budget.charge(key) } }
  } }
})

let odoo: http.Server, service: http.Server, deadService: http.Server, app: http.Server
let odooUrl: string, serviceUrl: string, url: string
let odooCalls: { method: string; url: string; cookie?: string; authorization?: string; body?: string; company?: string }[] = []
/** The admission's session checks, kept apart from the calls a route makes itself: a warm session has none. */
let sessionChecks: http.IncomingHttpHeaders[] = []
/** Runs when the fake Odoo receives a call of a route, before it answers. */
let onOdooCall: ((path: string) => void) | null = null
let serviceCalls: { method: string; url: string; headers: http.IncomingHttpHeaders; body: string; at: number }[] = []
let scenario: 'read' | 'draft' | 'limit' | 'unknown' | 'draft_as_read' | 'write_request' | 'write_light' | 'bogus_draft' | 'draft_wrong_kind' | 'abort' | 'read_slow_done' | 'error_only' | 'usage' | 'usage_cut' | 'usage_gone' | 'wrong_run' | 'malformed_usage' | 'echo' = 'read'
let pending: Record<string, unknown> | null = null
let odooToolsStatus = 200
let deadServiceUrl = ''
let serviceDown = false
let serviceToken = ''
const TOKEN_KEY = 'test-secret-of-at-least-32-characters'
let tokenKey = TOKEN_KEY
let companyNoteList: unknown = { items: [], total: 0 }
let claimMode: 'atomic' | 'conflict' = 'atomic'
let claimed = false
let doneSentAt = 0
let odooMode: 'normal' | 'destroy_writes' | 'hang_writes' | 'destroy_reads' = 'normal'
let auditFailKind: string | null = null
let runStatus = 'waiting_user'
let runCompany: string | null = '1' // the company the fake run's checkpoint was admitted in
let runBilling: string | null = 'platform' // the billing the fake run's latest message was admitted with
let sessionCompany = 1 // the session's working company in the fake Odoo
let policyReadOnly: string | null = null // the read-only state Odoo's run policy names for the caller
let policyProviderMode = 'platform' // the provider mode Odoo's run policy names when the request reads it
let settingsProviderMode = 'platform' // the tenant's provider mode when the start row is written: what Odoo stamps as its billing
let switchCompanyOn: string | null = null // the Odoo path on which the fake session switches to company 2, before it answers
let resumeMode: 'ok' | 'http500' | 'destroy' | 'slow' | 'usage_slow' = 'ok'
let resumeStreamFinished = false
let resumeStreamCancelled = false
const RUN_LIST = { items: [{ run_id: 'r_1', title: 'هلا', status: 'done', updated_at: '2026-10-16T10:00:00.123456Z', archived: false }], total: 1 }
let runList: unknown = RUN_LIST
let patchStatus = 200
let runId = 'r_1' // what the fake service announces: the run id the start request names
let usageStatus = 200
let usageDelayMs = 0
let usageAnsweredAt = 0
let usageBatches: { user_id: number; user_company_id: number; items: Record<string, unknown>[] }[] = []
let usageInvalid: string[] = []
let companyAuthorizeStatus = 200
let conversationModes: Record<string, string> = {}
let taskName = 'تقرير'
let taskState = 'done' // what the fake Odoo answers a transition with
let previewMode: 'ok' | 'refused' | 'destroy' = 'ok'
let draftInput: Record<string, unknown> = { name: 'بوابة' } // what the fake service's draft request carries

const TOOLS = {
  items: [
    { name: 'pmo.list_my_tasks', kind: 'read', description: { ar: 'م', en: 'm' }, input_schema: { type: 'object' }, route: { method: 'GET', path: '/api/v1/tasks' }, input_map: { query: { filter: 'mine' } }, result_summary: ['items[].id', 'items[].name', 'total'], draft_target: null, draft_model: null, requires_approval: false, platform: false },
    { name: 'pmo.update_task_state', kind: 'write_light', description: { ar: 'م', en: 'm' }, input_schema: { type: 'object' }, route: { method: 'POST', path: '/api/v1/tasks/{task_id}/transition' }, input_map: { path: { task_id: '$task_id' }, body: { state: '$state' } }, result_summary: ['id', 'state'], draft_target: null, draft_model: null, requires_approval: true, platform: false },
    { name: 'pmo.draft_project', kind: 'draft', description: { ar: 'م', en: 'm' }, input_schema: { type: 'object' }, route: null, input_map: {}, result_summary: [], draft_target: '/projects/new', draft_model: 'project.project', requires_approval: true, platform: false },
  ],
  total: 3,
  agents: [],
  limits: { tool_calls_per_run: 8, messages_monthly: 100, messages_used: 1, assist_monthly: null, assist_used: 0, policy: { provider_mode: 'platform', consent_signed: true, read_only: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null, output_tokens_per_run: 8000, input_tokens_per_run: 100000 } }, blocked_fields: [],
}
/** The deployment root and the database the recorder derives its credential for; every run of this file needs them (D2). */
const ROOT = 'ab'.repeat(32), DATABASE = 'liwan_wire_db'
const ME = { id: 42, name: 'سارة', company: { id: 1, name: 'ليوان' }, platform: { state: 'active' } }

const CALL_A = '00000000000000a1', CALL_B = '00000000000000b2', CALL_C = '00000000000000c3', CALL_D = '00000000000000d4'
// The policy every resume sends: the tools response's, with the platform output cap and the tenant's input ceiling.
const POLICY = { provider_mode: 'platform', consent_signed: true, max_output_tokens: 8000, max_input_tokens: 100000 }
// The id Odoo answers for every audit row it writes: on a start row, the turn the run's calls are billed against.
const AUDIT_ID = 314
const modelCall = (id: string, kind = 'plan'): [string, unknown] => ['model_call', { call_id: id, turn_id: AUDIT_ID, kind, capability: 'standard', billing: 'platform', provider: 'openrouter', model: 'anthropic/claude-sonnet-4.5', called_at: '2026-10-27T10:00:00Z' }]
const modelUsage = (id: string, outcome: string, input: number | null, output: number | null): [string, unknown] => ['model_usage', { call_id: id, outcome, input_tokens: input, output_tokens: output, cost: input === null ? null : 4, charge: input === null ? null : 5 }]
const MODEL_PLAN_RETRIED = [modelCall(CALL_A), modelUsage(CALL_A, 'retried', null, null)]
const MODEL_PLAN_OK = [modelCall(CALL_B), modelUsage(CALL_B, 'ok', 120, 7)]
const MODEL_PLAN_OK_2 = [modelCall(CALL_C), modelUsage(CALL_C, 'ok', 200, 15)]
const MODEL_TITLE = [modelCall(CALL_D, 'title'), modelUsage(CALL_D, 'ok', 20, 3)]

function sse(res: http.ServerResponse, events: [string, unknown][]) {
  res.writeHead(200, { 'content-type': 'text/event-stream' })
  for (const [name, data] of events) res.write(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`)
  res.end()
}

beforeAll(async () => {
  for (const [name, value] of Object.entries({ appendResponseHeader, createError, createEventStream, defineEventHandler, getCookie, getHeader, getQuery, getRequestHeader, getRouterParam, readBody, setResponseHeader })) vi.stubGlobal(name, value)
  odoo = http.createServer(async (req, res) => {
    let body = ''
    for await (const chunk of req) body += chunk
    const stated = req.headers['x-liwan-expected-company-id'] as string | undefined
    // The check is the one call that asks for an unencoded body.
    if (req.headers['accept-encoding'] === 'identity') {
      sessionChecks.push(req.headers)
      res.setHeader('content-type', 'application/json')
      return res.end(JSON.stringify(ME))
    }
    onOdooCall?.(req.url!)
    odooCalls.push({ method: req.method!, url: req.url!, cookie: req.headers.cookie, authorization: req.headers.authorization, body, company: stated })
    res.setHeader('content-type', 'application/json')
    if (switchCompanyOn && req.url?.split('?')[0] === switchCompanyOn) sessionCompany = 2
    // Odoo's `require_expected_company`: a stated company that is no longer the session's is refused before anything runs.
    if (stated !== undefined && stated !== String(sessionCompany)) { res.statusCode = 409; return res.end(JSON.stringify({ code: 'request_context_changed', message: 'reload' })) }
    if (req.url === '/api/v1/me') return res.end(JSON.stringify({ ...ME, company: { ...ME.company, id: sessionCompany } }))
    if (req.url === '/api/v1/ai/company-memory/authorize') {
      res.statusCode = companyAuthorizeStatus
      return res.end(JSON.stringify(companyAuthorizeStatus === 200 ? { company_id: 1 } : { code: 'forbidden', message: 'no' }))
    }
    const modeMatch = req.url?.match(/^\/api\/v1\/ai\/conversations\/([^/]+)\/mode$/)
    if (modeMatch) return res.end(JSON.stringify({ mode: conversationModes[decodeURIComponent(modeMatch[1]!)] ?? null }))
    if (req.url?.split('?')[0] === '/api/v1/ai/tools') { res.statusCode = odooToolsStatus; return res.end(JSON.stringify(odooToolsStatus === 200 ? { ...TOOLS, limits: { ...TOOLS.limits, policy: { ...TOOLS.limits.policy, provider_mode: policyProviderMode, read_only: policyReadOnly } } } : { code: 'feature_not_included', message: 'limit', details: { reason: 'limit', limit_key: 'ai.messages.monthly' } })) }
    if (req.url === '/api/v1/ai/tools/preview') {
      if (previewMode === 'destroy') return req.socket.destroy()
      if (previewMode === 'refused') { res.statusCode = 404; return res.end(JSON.stringify({ code: 'not_found', message: 'no preview' })) }
      const asked = JSON.parse(body) as { tool: string; input: unknown }
      return res.end(JSON.stringify({ summary: { ar: `سأعالج ${asked.tool}: ${JSON.stringify(asked.input)}`, en: `I will handle ${asked.tool}` } }))
    }
    if (req.url === '/api/v1/ai/audit') {
      if (auditFailKind && JSON.parse(body).kind === auditFailKind) { res.statusCode = 500; return res.end(JSON.stringify({ code: 'boom', message: 'secret detail from odoo' })) }
      // The approval payload is verified against a real record, as Odoo does (issue #556): only id 42 exists.
      if (JSON.parse(body).result === 'approved' && JSON.parse(body).approved?.id !== 42) {
        res.statusCode = 422
        return res.end(JSON.stringify({ code: 'not_found', message: 'record does not exist', field: 'approved' }))
      }
      // Odoo stamps the billing of a row that starts a run from the settings at that moment, and writes no row for a caller
      // about to run it under another one.
      const start = JSON.parse(body) as { kind: string; expected_billing?: string }
      const stamped = start.kind === 'message' ? settingsProviderMode : 'setup'
      if (start.expected_billing !== undefined && start.expected_billing !== stamped) { res.statusCode = 409; return res.end(JSON.stringify({ code: 'run_billing_changed', message: 'send it again' })) }
      odooToolsStatus === 200 ? res.end(JSON.stringify({ id: AUDIT_ID, messages_used: 2, messages_limit: 100 })) : (res.statusCode = 403, res.end(JSON.stringify({ code: 'feature_not_included', message: 'limit', details: { reason: 'limit', limit_key: 'ai.messages.monthly' } }))); return }
    if (req.url === '/api/v1/ai/usage/service') {
      // No items is the web gate's probe of the recorder: answered at once, never counted as a report.
      if (!JSON.parse(body).items?.length) return res.end(JSON.stringify({ items: [], total: 0 }))
      const parsed = AiUsageServiceBatchSchema.safeParse(JSON.parse(body))
      if (!parsed.success) usageInvalid.push(parsed.error.message)
      else usageBatches.push(parsed.data)
      await new Promise(resolve => setTimeout(resolve, usageDelayMs))
      usageAnsweredAt = Date.now()
      res.statusCode = usageStatus
      return res.end(JSON.stringify(usageStatus === 200 ? { items: parsed.success ? parsed.data.items.map((item, index) => ({ id: index + 1, ...item })) : [], total: usageBatches.length } : { code: 'boom', message: 'secret detail from odoo' }))
    }
    if (req.url?.startsWith('/api/v1/tasks/') && odooMode === 'destroy_writes') return req.socket.destroy()
    if (req.url?.startsWith('/api/v1/tasks/') && odooMode === 'hang_writes') return
    if (req.url?.startsWith('/api/v1/tasks?') && odooMode === 'destroy_reads') return req.socket.destroy()
    if (req.url === '/api/v1/tasks/7/transition') {
      if (req.headers.cookie !== 'session_id=s1') { res.statusCode = 403; return res.end(JSON.stringify({ code: 'forbidden', message: 'no' })) }
      return res.end(JSON.stringify({ id: 7, state: taskState, secret: 'x' }))
    }
    if (req.url?.startsWith('/api/v1/tasks')) {
      if (req.headers.cookie !== 'session_id=s1') { res.statusCode = 403; return res.end(JSON.stringify({ code: 'forbidden', message: 'no' })) }
      return res.end(JSON.stringify({ items: [{ id: 5, name: taskName, secret: 'x' }], total: 1 }))
    }
    res.statusCode = 404; res.end('{}')
  })
  service = http.createServer(async (req, res) => {
    let body = ''
    for await (const chunk of req) body += chunk
    if (req.method === 'POST' && req.url === '/v1/runs') {
      const started = JSON.parse(body) as { new_run_id?: string; run_id?: string }
      runId = started.new_run_id ?? started.run_id ?? 'r_1'
    }
    // The tests name the run `r_1` whatever id the start request chose.
    req.url = req.url!.replace(`/v1/runs/${runId}`, '/v1/runs/r_1')
    serviceCalls.push({ method: req.method!, url: req.url!, headers: req.headers, body, at: Date.now() })
    if (req.url?.startsWith('/v1/memory') || req.url?.startsWith('/v1/company-memory/')) {
      res.setHeader('content-type', 'application/json')
      return res.end(JSON.stringify(req.url.startsWith('/v1/company-memory/') ? companyNoteList : { items: [], total: 0 }))
    }
    if (req.url === '/v1/tenant/config') {
      res.setHeader('content-type', 'application/json')
      return res.end(JSON.stringify({ retention_days: 30, leaver_retention_days: 30, key: { configured: true, provider: 'openrouter', model: 'anthropic/claude-sonnet-4.5', last4: 'abcd', updated_at: null, base_url: null }, platform: null, providers: [] }))
    }
    if (req.url === '/v1/runs/r_1/claim') {
      const ok = claimMode === 'atomic' && !claimed
      claimed ||= ok
      res.statusCode = ok ? 200 : 409
      res.setHeader('content-type', 'application/json')
      return res.end(JSON.stringify(ok ? { ok: true } : { code: 'conflict', message: 'not claimable' }))
    }
    if (req.url === '/v1/runs/r_1/resume' && resumeMode === 'http500') { res.statusCode = 500; return res.end('{}') }
    if (req.url === '/v1/runs/r_1/resume' && resumeMode === 'destroy') return res.destroy()
    if (req.url === '/v1/runs/r_1/resume' && resumeMode === 'usage_slow') {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`event: run\ndata: {"run_id":"${runId}"}\n\n`)
      setTimeout(() => res.write(`event: model_call\ndata: ${JSON.stringify(modelCall(CALL_A)[1])}\n\n`), 100)
      setTimeout(() => res.write(`event: model_usage\ndata: ${JSON.stringify(modelUsage(CALL_A, 'ok', 120, 7)[1])}\n\n`), 300)
      setTimeout(() => res.end('event: token\ndata: {"text":"x"}\n\nevent: done\ndata: {"status":"done"}\n\n'), 500)
      return
    }
    if (req.url === '/v1/runs/r_1/resume' && resumeMode === 'slow') {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.on('close', () => { if (!resumeStreamFinished) resumeStreamCancelled = true })
      setTimeout(() => res.write(`event: run\ndata: {"run_id":"${runId}"}\n\n`), 100)
      setTimeout(() => res.write('event: token\ndata: {"text":"x"}\n\n'), 300)
      setTimeout(() => res.end('event: done\ndata: {"status":"done"}\n\n', () => { resumeStreamFinished = true }), 500)
      return
    }
    if (req.method === 'PATCH') {
      res.setHeader('content-type', 'application/json')
      res.statusCode = patchStatus
      return res.end(JSON.stringify(patchStatus === 200 ? { ...RUN_LIST.items[0], ...JSON.parse(body) } : { detail: 'x' }))
    }
    if (req.method === 'GET' && req.url?.split('?')[0] === '/v1/runs') {
      res.setHeader('content-type', 'application/json')
      return res.end(JSON.stringify(runList))
    }
    if (req.method === 'GET') { res.setHeader('content-type', 'application/json'); return res.end(JSON.stringify({ run_id: 'r_1', status: runStatus, messages: [{ role: 'user', content: 'هلا' }], pending, company: runCompany, billing: runBilling })) }
    if (req.url === '/v1/runs') {
      if (scenario === 'abort') { res.writeHead(200, { 'content-type': 'text/event-stream' }); res.write(`event: run\ndata: {"run_id":"${runId}"}\n\n`); setTimeout(() => res.destroy(), 20); return }
      if (scenario === 'read_slow_done') {
        res.writeHead(200, { 'content-type': 'text/event-stream' })
        res.write(`event: run\ndata: {"run_id":"${runId}"}\n\n`)
        res.write('event: tool_request\ndata: {"call_id":"c_1","tool":"pmo.list_my_tasks","kind":"read","input":{}}\n\n')
        setTimeout(() => { doneSentAt = Date.now(); res.write('event: done\ndata: {"status":"waiting_tool"}\n\n'); res.end() }, 300)
        return
      }
      if (scenario === 'usage') {
        return sse(res, [['run', { run_id: runId }], ...MODEL_PLAN_RETRIED, ...MODEL_PLAN_OK,
          ['tool_request', { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }], ['done', { status: 'waiting_tool' }]])
      }
      if (scenario === 'usage_cut') return sse(res, [['run', { run_id: runId }], modelCall(CALL_A)]) // the stream ends with no usage and no done
      if (scenario === 'usage_gone') {
        res.writeHead(200, { 'content-type': 'text/event-stream' })
        res.write(`event: run\ndata: {"run_id":"${runId}"}\n\nevent: model_call\ndata: ${JSON.stringify(modelCall(CALL_A)[1])}\n\n`)
        setTimeout(() => {
          res.write('event: token\ndata: {"text":"x"}\n\n')
          res.end()
        }, 300)
        return
      }
      if (scenario === 'echo') {
        // The model repeats the message it was given (its tokens included), streamed in two pieces that split a token.
        const message = (JSON.parse(body) as { message: string }).message
        const cut = message.indexOf('[') + 5
        return sse(res, [['run', { run_id: runId }], ['token', { text: message.slice(0, cut) }], ['token', { text: message.slice(cut) }], ['answer', { text: message, records: [] }], ['done', { status: 'done' }]])
      }
      if (scenario === 'wrong_run') return sse(res, [['run', { run_id: 'r_other' }], ['done', { status: 'done' }]])
      if (scenario === 'malformed_usage') return sse(res, [['run', { run_id: runId }], ['model_call', { call_id: 'nope' }], ['done', { status: 'done' }]])
      if (scenario === 'error_only') return sse(res, [['run', { run_id: runId }], ['error', { code: 'model_failed', message: 'boom' }]])
      if (scenario === 'read') return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }], ['done', { status: 'waiting_tool' }]])
      if (scenario === 'draft_as_read') return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_4', tool: 'pmo.draft_project', kind: 'read', agent: 'pmo', requires_approval: false, input: { name: 'x' } }], ['done', { status: 'waiting_tool' }]])
      if (scenario === 'write_request') return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_3', tool: 'pmo.update_task_state', kind: 'write_light', agent: 'pmo', requires_approval: true, input: { task_id: 7, state: 'done' } }], ['done', { status: 'waiting_user' }]])
      if (scenario === 'bogus_draft') return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_7', tool: 'pmo.draft_nothing', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'x' } }], ['done', { status: 'waiting_user' }]])
      if (scenario === 'draft_wrong_kind') return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_8', tool: 'pmo.list_my_tasks', kind: 'write_light', agent: 'pmo', requires_approval: true, input: {} }], ['done', { status: 'waiting_user' }]])
      if (scenario === 'unknown') return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_9', tool: 'pmo.delete_all', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }], ['done', { status: 'waiting_tool' }]])
      return sse(res, [['run', { run_id: runId }], ['tool_request', { call_id: 'c_2', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: draftInput }], ['done', { status: 'waiting_user' }]])
    }
    const resumeUsage = scenario === 'usage' ? [...MODEL_PLAN_OK_2] : []
    return sse(res, [['run', { run_id: runId }], ['token', { text: 'عندك' }], ...resumeUsage, ['answer', { text: 'عندك مهمة', records: [{ type: 'task', id: 5, label: 'تقرير' }] }], ...(scenario === 'usage' ? MODEL_TITLE : []), ['done', { status: 'done' }]])
  })
  await new Promise<void>(r => odoo.listen(0, '127.0.0.1', r))
  await new Promise<void>(r => service.listen(0, '127.0.0.1', r))
  odooUrl = `http://127.0.0.1:${(odoo.address() as any).port}`
  serviceUrl = `http://127.0.0.1:${(service.address() as any).port}`
  // Stays bound for the whole file: a freed port can be reused by a parallel test file, which would then answer.
  deadService = http.createServer(req => req.socket.destroy())
  await new Promise<void>(r => deadService.listen(0, '127.0.0.1', r))
  deadServiceUrl = `http://127.0.0.1:${(deadService.address() as any).port}`
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl, aiServiceUrl: serviceDown ? deadServiceUrl : serviceUrl, aiServiceToken: serviceToken, aiTokenKey: tokenKey, odooDb: 'x', authProxyClientIpHeader: '' }))
  // The usage spool registers its drain on the server's close hook.
  vi.stubGlobal('useNitroApp', () => ({ hooks: { hook: () => undefined } }))
  const { assertSameSiteJson } = await import('../../same-site')
  vi.stubGlobal('assertSameSiteJson', assertSameSiteJson)
  const start = (await import('../../../api/ai/runs/index.post')).default
  const resume = (await import('../../../api/ai/runs/[id]/resume.post')).default
  const status = (await import('../../../api/ai/runs/[id]/index.get')).default
  const list = (await import('../../../api/ai/runs/index.get')).default
  const patch = (await import('../../../api/ai/runs/[id]/index.patch')).default
  const h3app = createApp()
  h3app.use('/api/ai/runs', defineEventHandler((event) => {
    const match = event.path.match(/^\/([^/?]+)(\/resume)?/) // h3 strips the mount prefix
    if (!match) return event.method === 'GET' ? list(event) : start(event)
    event.context.params = { id: match[1]! }
    return match[2] ? resume(event) : event.method === 'PATCH' ? patch(event) : status(event)
  }))
  const memory = {
    list: (await import('../../../api/ai/memory/index.get')).default,
    clear: (await import('../../../api/ai/memory/index.delete')).default,
    forget: (await import('../../../api/ai/memory/[id].delete')).default,
    company: (await import('../../../api/ai/company-memory/index.get')).default,
    approve: (await import('../../../api/ai/company-memory/[id]/approve.post')).default,
    discard: (await import('../../../api/ai/company-memory/[id]/index.delete')).default,
  }
  h3app.use('/api/ai/memory', defineEventHandler((event) => {
    const id = event.path.match(/^\/([^/?]+)/)?.[1]
    if (!id) return event.method === 'GET' ? memory.list(event) : memory.clear(event)
    event.context.params = { id: decodeURIComponent(id) }
    return memory.forget(event)
  }))
  h3app.use('/api/ai/company-memory', defineEventHandler((event) => {
    const match = event.path.match(/^\/([^/?]+)(\/approve)?/)
    if (!match) return memory.company(event)
    event.context.params = { id: match[1]! }
    return match[2] ? memory.approve(event) : memory.discard(event)
  }))
  app = http.createServer(toNodeListener(h3app))
  await new Promise<void>(r => app.listen(0, '127.0.0.1', r))
  url = `http://127.0.0.1:${(app.address() as any).port}`
})
afterAll(() => { odoo.close(); service.close(); deadService.close(); app.close() })
const DRAFT_PENDING = { call_id: 'c_2', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة' } }
const WRITE_PENDING = { call_id: 'c_3', tool: 'pmo.update_task_state', kind: 'write_light', agent: 'pmo', requires_approval: true, input: { task_id: 7, state: 'done' } }
beforeEach(() => { vi.stubEnv('LIWAN_AI_USAGE_KEY', ROOT); vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated'); vi.stubEnv('NUXT_ODOO_DB', DATABASE); odooCalls = []; sessionChecks = []; charges.length = 0; onOdooCall = null; serviceCalls = []; scenario = 'read'; serviceDown = false; odooToolsStatus = 200; pending = DRAFT_PENDING; serviceToken = ''; tokenKey = TOKEN_KEY; companyNoteList = { items: [], total: 0 }; claimMode = 'atomic'; claimed = false; doneSentAt = 0; odooMode = 'normal'; auditFailKind = null; runStatus = 'waiting_user'; runCompany = '1'; runBilling = 'platform'; sessionCompany = 1; switchCompanyOn = null; policyReadOnly = null; policyProviderMode = 'platform'; settingsProviderMode = 'platform'; resumeMode = 'ok'; resumeStreamFinished = false; resumeStreamCancelled = false; runList = RUN_LIST; patchStatus = 200; runId = 'r_1'; usageStatus = 200; usageDelayMs = 0; usageAnsweredAt = 0; usageBatches = []; usageInvalid = []; companyAuthorizeStatus = 200; conversationModes = {}; taskName = 'تقرير'; taskState = 'done'; previewMode = 'ok'; draftInput = { name: 'بوابة' }; ME.platform.state = 'active' })

const post = (path: string, body: unknown, cookie = 'session_id=s1') => fetch(`${url}${path}`, {
  method: 'POST', headers: { 'content-type': 'application/json', cookie, origin: url, 'sec-fetch-site': 'same-origin' }, body: JSON.stringify(body),
})
const events = async (response: Response) => (await response.text()).trim().split('\n\n').map((block) => {
  const name = block.match(/^event: (.+)$/m)![1]!
  return [name, JSON.parse(block.match(/^data: (.+)$/m)![1]!)] as [string, any]
})

describe('POST /api/ai/runs', () => {
  it('hands a read the administrator set to approval to the browser and runs nothing', async () => {
    const tool = TOOLS.items[0]!
    tool.requires_approval = true
    try {
      const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
      expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'done'])
      // The service's tool list predates the setting; the browser still gets a card to approve.
      expect(list[1]![1]).toMatchObject({ kind: 'read', requires_approval: true })
      expect(list[2]![1]).toEqual({ status: 'waiting_user' })
      expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(false)
      expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
    } finally {
      tool.requires_approval = false
    }
  })

  it('starts nothing when the provider was switched between the policy read and the start row', async () => {
    // The policy read says one provider and Odoo, a moment later, would stamp the start row with the other. Running on the
    // first would be a platform run whose balance was never checked and whose receipts Odoo refuses (or a run on the tenant's
    // key whose usage rows are lost). The start row names the provider this request would run on, so Odoo refuses it
    // unwritten and the service is never asked, in both directions.
    for (const [read, stamped] of [['platform', 'tenant_key'], ['tenant_key', 'platform']] as const) {
      odooCalls = []
      serviceCalls = []
      policyProviderMode = read
      settingsProviderMode = stamped
      const response = await post('/api/ai/runs', { message: 'هلا' })
      expect(response.status, read).toBe(409)
      expect((await response.json()).data).toMatchObject({ code: 'run_billing_changed' })
      expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).expected_billing)).toEqual([read])
      expect(serviceCalls.filter(c => c.method === 'POST')).toEqual([])
    }
  })

  it('starts the run under the turn Odoo wrote for the message: the start row\'s id travels to the service as turn_id', async () => {
    for (const continued of [undefined, 'r_continued']) {
      serviceCalls = []
      const response = await post('/api/ai/runs', { message: 'هلا', ...(continued ? { run_id: continued } : {}) })
      expect(response.status, continued).toBe(200)
      await response.text()
      expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).turn_id, continued).toBe(AUDIT_ID)
    }
  })

  it('names the provider it runs on in the start row, and the free agents\' budget for theirs', async () => {
    for (const mode of ['platform', 'tenant_key']) {
      serviceCalls = []
      policyProviderMode = mode
      settingsProviderMode = mode
      const response = await post('/api/ai/runs', { message: 'هلا' })
      expect(response.status, mode).toBe(200)
      await response.text()
      expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).policy.provider_mode).toBe(mode)
    }
    odooCalls = []
    await events(await post('/api/ai/runs', { message: 'كيف أضيف موظفًا؟', mode: 'help' }))
    expect(JSON.parse(odooCalls.find(c => c.url === '/api/v1/ai/audit')!.body!).expected_billing).toBe('setup')
  })

  it('runs a setup conversation on the setup catalog, the setup budget and the platform provider', async () => {
    await events(await post('/api/ai/runs', { message: 'ساعدني أضبط النظام', mode: 'setup' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=setup')).toBe(true)
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)[0]).toBe('setup')
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).policy.provider_mode).toBe('setup')
  })

  it('runs a help conversation on the help catalog, the assistance budget and the platform provider', async () => {
    await events(await post('/api/ai/runs', { message: 'كيف أضيف موظفًا؟', mode: 'help' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=help')).toBe(true)
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)[0]).toBe('help')
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).policy.provider_mode).toBe('setup')
  })

  it('keeps a continued conversation in the mode it started in, whatever the browser sends', async () => {
    conversationModes = { r_help: 'help' }
    await events(await post('/api/ai/runs', { message: 'وبعد؟', run_id: 'r_help', mode: 'setup' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=help')).toBe(true)
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)[0]).toBe('help')
    odooCalls = []
    conversationModes = { r_setup: 'setup' }
    await events(await post('/api/ai/runs', { message: 'وبعد؟', run_id: 'r_setup' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=setup')).toBe(true)
    odooCalls = []
    conversationModes = { r_plain: 'assistant' }
    await events(await post('/api/ai/runs', { message: 'وبعد؟', run_id: 'r_plain', mode: 'setup' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=setup')).toBe(false)
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)[0]).toBe('message')
  })

  it('passes the agents with the tools and the current company to the service', async () => {
    await events(await post('/api/ai/runs', { message: 'هلا' }))
    const started = JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body)
    expect([started.agents, started.company]).toEqual([TOOLS.agents, '1'])
  })

  it('executes a read tool with the caller cookie, audits it, and resumes in one stream', async () => {
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    const names = list.map(([n]) => n)
    expect(names).toEqual(['run', 'tool_request', 'tool_result', 'token', 'answer', 'done'])
    expect(list[2]![1]).toMatchObject({ call_id: 'c_1', tool: 'pmo.list_my_tasks', ok: true })
    const tasksCall = odooCalls.find(c => c.url.startsWith('/api/v1/tasks'))!
    expect(tasksCall.cookie).toBe('session_id=s1')
    expect(tasksCall.url).toBe('/api/v1/tasks?filter=mine')
    const resumeCall = serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!
    expect(resumeCall.headers['x-liwan-tenant']).toBe('x')
    expect(resumeCall.headers['x-liwan-user']).toBe('42')
    expect(JSON.parse(resumeCall.body)).toEqual({ call_id: 'c_1', policy: POLICY, result: { ok: true, data: { items: [{ id: 5, name: 'تقرير' }], total: 1 } } })
    const audits = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!))
    expect(audits.map(a => [a.kind, a.result])).toEqual([['message', 'ok'], ['read', 'ok']])
    expect(audits[1].agent).toBe('pmo')
    const started = JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body)
    expect(started.tools.map((t: any) => t.name)).toEqual(['pmo.list_my_tasks', 'pmo.update_task_state', 'pmo.draft_project'])
    expect(started.limits).toEqual({ max_steps: 12, max_tool_calls: 8, timeout_seconds: 120 })
  })

  it('protects identity and contact values in the message and the tool result before the service sees them', async () => {
    taskName = 'اتصل بأحمد على 0551234567'
    await events(await post('/api/ai/runs', { message: 'هويتي 1000000008 وبريدي a@b.sa، ما مهام أحمد؟' }))
    const started = JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body)
    expect(started.message).toMatch(/^هويتي \[national_id withheld\] وبريدي \[email:[A-Za-z0-9_-]+\]، ما مهام أحمد؟$/)
    const resumed = JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body)
    expect(resumed.result.data.items[0].name).toMatch(/^اتصل بأحمد على \[phone:[A-Za-z0-9_-]+\]$/)
  })

  it('withholds a sentence with a sensitive term from the message and the tool result, and tells the browser where', async () => {
    taskName = 'متابعة العقد. الموظف لديه إعاقة.'
    const list = await events(await post('/api/ai/runs', { message: 'أحمد مريض اليوم. ما مهامه؟' }))
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).message).toBe('[sensitive text withheld] ما مهامه؟')
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body).result.data.items[0].name).toBe('متابعة العقد. [sensitive text withheld]')
    expect(serviceCalls.some(c => c.body.includes('مريض') || c.body.includes('إعاقة'))).toBe(false)
    expect(list.map(([n]) => n)).toEqual(['withheld', 'run', 'tool_request', 'tool_result', 'withheld', 'token', 'answer', 'done'])
    expect(list.filter(([n]) => n === 'withheld').map(([, data]) => data)).toEqual([{ source: 'message' }, { source: 'tool' }])
  })

  it.each([
    ['an identity number', 'هويتي 1000000008', ['message']],
    ['an IBAN', 'آيباني SA0380000000608010167519', ['message']],
    ['a card number', 'بطاقتي 4111 1111 1111 1111', ['message']],
    ['a phone number and an email, which come back', 'جوالي 0551234567 وبريدي a@b.sa', []],
    ['nothing covered', 'هلا', []],
  ])('tells the browser that %s was withheld from the message, or stays silent', async (_name, message, sources) => {
    const list = await events(await post('/api/ai/runs', { message }))
    expect(list.filter(([n]) => n === 'withheld').map(([, data]) => data.source)).toEqual(sources)
  })

  it('shows the browser the real values the model only knew as tokens, even split across streamed pieces', async () => {
    scenario = 'echo'
    const list = await events(await post('/api/ai/runs', { message: 'راسل a@b.sa أو اتصل 0551234567' }))
    const streamed = list.filter(([name]) => name === 'token').map(([, data]) => data.text).join('')
    expect(streamed).toBe('راسل a@b.sa أو اتصل 0551234567')
    expect(list.find(([name]) => name === 'answer')![1].text).toBe('راسل a@b.sa أو اتصل 0551234567')
  })

  it('refuses a message that grows past the service limit once protected, before the quota is spent', async () => {
    const response = await post('/api/ai/runs', { message: 'a@b.sa '.repeat(1000).trim() })
    expect(response.status).toBe(422)
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls.some(c => c.url === '/v1/runs')).toBe(false)
  })

  it('reports a denied read as a failed tool result and keeps streaming', async () => {
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }, 'session_id=other'))
    expect(list.map(([n]) => n)).toContain('answer')
    const resumeCall = serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!
    expect(JSON.parse(resumeCall.body).result).toEqual({ ok: false, error: { code: 'forbidden', message: 'no' } })
    const audit = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect([audit.kind, audit.result, audit.http_status]).toEqual(['read', 'denied', 403])
  })

  it('never calls Odoo for a tool outside the fetched catalog', async () => {
    scenario = 'unknown'
    await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(odooCalls.some(c => c.url.includes('delete'))).toBe(false)
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body).result).toEqual({ ok: false, error: { code: 'unknown_tool', message: 'pmo.delete_all is not a read tool of the catalog' } })
  })

  it('passes a draft request through and stops at waiting_user', async () => {
    scenario = 'draft'
    const list = await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'done'])
    expect(list.at(-1)![1]).toEqual({ status: 'waiting_user' })
    const audit = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect([audit.kind, audit.result, audit.draft]).toEqual(['draft', 'proposed', { name: 'بوابة' }])
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })

  it('never executes a draft tool even when the service names it as a read request', async () => {
    scenario = 'draft_as_read'
    await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    expect(odooCalls.filter(c => !['/api/v1/me', '/api/v1/ai/tools', '/api/v1/ai/audit'].includes(c.url))).toEqual([])
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)).toEqual(['message'])
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body).result).toEqual({ ok: false, error: { code: 'unknown_tool', message: 'pmo.draft_project is not a read tool of the catalog' } })
  })

  it('answers a draft request for a tool missing from the catalog with unknown_tool and finishes the run', async () => {
    scenario = 'bogus_draft'
    const list = await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body)).toEqual({ call_id: 'c_7', policy: POLICY, result: { ok: false, error: { code: 'unknown_tool', message: 'pmo.draft_nothing is not a draft tool of the catalog' } } })
    expect(odooCalls.filter(c => c.url !== '/api/v1/me' && c.url !== '/api/v1/ai/tools').map(c => c.url)).toEqual(['/api/v1/ai/audit'])
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)).toEqual(['message'])
  })

  it('answers a write_light request whose catalog kind differs with unknown_tool and executes nothing', async () => {
    scenario = 'draft_wrong_kind'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body).result.error.code).toBe('unknown_tool')
    expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(false)
  })

  it('answers 403 with the limit code before contacting the service when the monthly limit is reached', async () => {
    odooToolsStatus = 403
    const response = await post('/api/ai/runs', { message: 'هلا' })
    expect(response.status).toBe(403)
    expect(await response.json()).toMatchObject({ data: { code: 'feature_not_included', details: { limit_key: 'ai.messages.monthly' } } })
    expect(serviceCalls).toEqual([])
  })

  it('refuses a resume from a read-only tenant, seat or branch, before any tool or model call', async () => {
    pending = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: true, input: {} }
    for (const code of ['tenant_read_only', 'user_read_only', 'branch_read_only']) {
      policyReadOnly = code
      const response = await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'approved' })
      expect(response.status, code).toBe(403)
      expect(await response.json()).toMatchObject({ data: { code } })
    }
    expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks') || c.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })

  it('answers 503 ai_unavailable when the service refuses the connection', async () => {
    serviceDown = true
    const response = await post('/api/ai/runs', { message: 'هلا' })
    expect(response.status).toBe(503)
    const json = await response.json()
    expect(json.data.code).toBe('ai_unavailable')
    expect(JSON.stringify(json)).not.toMatch(/fetch failed|ECONNREFUSED/)
  })

  it('ends a stream whose service connection drops with one ai_unavailable error event', async () => {
    scenario = 'abort'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'error', 'done'])
    expect(list[1]![1].code).toBe('ai_unavailable')
    expect(list[2]![1]).toEqual({ status: 'failed' })
    expect(JSON.stringify(list[1]![1])).not.toMatch(/terminated|ECONNRESET|fetch failed/)
  })

  it('sends the service locale from the liwan-locale cookie', async () => {
    await events(await post('/api/ai/runs', { message: 'هلا' }, 'session_id=s1; liwan-locale=en'))
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).locale).toBe('en')
    serviceCalls = []
    await events(await post('/api/ai/runs', { message: 'هلا' }, 'session_id=s1; i18n_redirected=en'))
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).locale).toBe('ar')
  })

  it('rejects a cross-site post', async () => {
    const response = await fetch(`${url}/api/ai/runs`, { method: 'POST', headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: 'https://evil.example', 'sec-fetch-site': 'cross-site' }, body: '{"message":"x"}' })
    expect(response.status).toBeGreaterThanOrEqual(400)
    expect(serviceCalls).toEqual([])
  })
})

describe('provider usage', () => {
  const startedBody = () => JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body)
  // Bounded at 5 s: the usage report runs after the browser stream closes, so a loaded run needs headroom.
  const waitFor = async (done: () => boolean) => { for (let i = 0; i < 250 && !done(); i++) await new Promise(r => setTimeout(r, 20)) }

  it('names a new run itself: the message audit and the service request carry the same r_<24 hex> id', async () => {
    await events(await post('/api/ai/runs', { message: 'هلا' }))
    const started = startedBody()
    expect(started.new_run_id).toMatch(/^r_[0-9a-f]{24}$/)
    expect('run_id' in started).toBe(false)
    const audits = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!))
    expect(audits[0]).toMatchObject({ kind: 'message', conversation_id: started.new_run_id })
    expect(audits.some(a => a.conversation_id === 'pending')).toBe(false)
  })

  it('continues a run with run_id, audits that id and sends no new_run_id', async () => {
    await events(await post('/api/ai/runs', { message: 'هلا', run_id: 'r_old' }))
    const started = startedBody()
    expect(started.run_id).toBe('r_old')
    expect('new_run_id' in started).toBe(false)
    expect(JSON.parse(odooCalls.find(c => c.url === '/api/v1/ai/audit')!.body!).conversation_id).toBe('r_old')
  })

  it('does not name the run twice: an over-limit tenant is refused before the service is reached', async () => {
    odooToolsStatus = 403
    expect((await post('/api/ai/runs', { message: 'هلا' })).status).toBe(403)
    expect(serviceCalls).toEqual([])
  })

  it('reports every attempt of the start and the resume in one batch as the run\'s user, by the derived bearer alone, and relays no model event to the browser', async () => {
    scenario = 'usage'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'tool_result', 'token', 'answer', 'done'])
    expect(list.at(-1)![1]).toEqual({ status: 'done' })
    await waitFor(() => usageBatches.length > 0)
    expect(usageInvalid).toEqual([])
    expect(usageBatches).toHaveLength(1)
    expect(usageBatches[0]).toMatchObject({ user_id: ME.id, user_company_id: ME.company.id })
    const id = startedBody().new_run_id
    expect(usageBatches[0]!.items.map(item => [item.conversation_id, item.kind, item.outcome, item.input_tokens, item.output_tokens])).toEqual([
      [id, 'plan', 'retried', null, null], [id, 'plan', 'ok', 120, 7], [id, 'plan', 'ok', 200, 15], [id, 'title', 'ok', 20, 3],
    ])
    // Every row, the resume's included, names the turn the service named for its call: the start row of the message.
    expect(usageBatches[0]!.items.map(item => item.turn_id)).toEqual([AUDIT_ID, AUDIT_ID, AUDIT_ID, AUDIT_ID])
    const report = odooCalls.filter(call => call.url === '/api/v1/ai/usage/service' && JSON.parse(call.body ?? '{}').items?.length)
    expect(report).toHaveLength(1)
    expect(report[0]).toMatchObject({ method: 'POST', authorization: `Bearer ${usageBearer(ROOT, DATABASE)}`, cookie: undefined })
    // The bearer travels on the usage requests only: every other Odoo call of the run carries the user's cookie and no Authorization header.
    expect(odooCalls.filter(call => call.url !== '/api/v1/ai/usage/service').every(call => call.authorization === undefined)).toBe(true)
    expect(odooCalls.some(call => call.url === '/api/v1/ai/usage')).toBe(false)
  })

  it.each([
    ['a missing root', { LIWAN_AI_USAGE_KEY: '' }],
    ['a malformed root', { LIWAN_AI_USAGE_KEY: 'not-hex' }],
    ['no database', { NUXT_ODOO_DB: '' }],
  ])('refuses a run with 503 ai_unavailable before its audit row and the service when it has %s', async (_label, env) => {
    for (const [name, value] of Object.entries(env)) vi.stubEnv(name, value)
    const response = await post('/api/ai/runs', { message: 'هلا' })
    expect(response.status).toBe(503)
    expect((await response.json()).data.code).toBe('ai_unavailable')
    expect(odooCalls.some(call => call.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls).toEqual([])
  })

  it('reports a call whose stream was cut as aborted', async () => {
    scenario = 'usage_cut'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'done'])
    await waitFor(() => usageBatches.length > 0)
    expect(usageBatches[0]!.items).toEqual([expect.objectContaining({ kind: 'plan', outcome: 'aborted', input_tokens: null, output_tokens: null })])
  })

  it('reports a call as aborted when the browser disconnects before the service answered it', async () => {
    scenario = 'usage_gone'
    const controller = new AbortController()
    const response = await fetch(`${url}/api/ai/runs`, {
      method: 'POST', headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: url, 'sec-fetch-site': 'same-origin' }, body: JSON.stringify({ message: 'هلا' }), signal: controller.signal,
    })
    await response.body!.getReader().read() // the `run` event
    controller.abort()
    await waitFor(() => usageBatches.length > 0)
    expect(usageBatches).toHaveLength(1)
    expect(usageBatches[0]!.items).toEqual([expect.objectContaining({ kind: 'plan', outcome: 'aborted', input_tokens: null, output_tokens: null })])
  })

  it('still counts the attempts of a shielded stream (a claimed write) whose browser is gone', async () => {
    pending = WRITE_PENDING
    resumeMode = 'usage_slow'
    const controller = new AbortController()
    const response = await fetch(`${url}/api/ai/runs/r_1/resume`, {
      method: 'POST', headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: url, 'sec-fetch-site': 'same-origin' }, body: JSON.stringify({ call_id: 'c_3', decision: 'approved' }), signal: controller.signal,
    })
    expect(response.status).toBe(200)
    controller.abort()
    await waitFor(() => usageBatches.length > 0)
    expect(usageBatches).toHaveLength(1)
    expect(usageBatches[0]!.items).toEqual([expect.objectContaining({ conversation_id: 'r_1', kind: 'plan', outcome: 'ok', input_tokens: 120, output_tokens: 7 })])
  })

  it('leaves the browser stream untouched when Odoo refuses the usage report, and logs only a class name and the row count', async () => {
    scenario = 'usage'
    usageStatus = 500
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'tool_result', 'token', 'answer', 'done'])
    expect(list.at(-1)![1]).toEqual({ status: 'done' })
    const reported = '[liwan-ai] usage report of 4 rows failed with status 500: UsageRefused'
    await waitFor(() => spy.mock.calls.some(call => call[0] === reported))
    expect(spy.mock.calls.map(call => call[0])).toContain(reported)
    expect(JSON.stringify(spy.mock.calls)).not.toContain('secret detail')
    spy.mockRestore()
  })

  it('answers 502 ai_upstream when the service announces another run than the requested one', async () => {
    scenario = 'wrong_run'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['error', 'done'])
    expect(list[0]![1].code).toBe('ai_upstream')
    expect(list[1]![1]).toEqual({ status: 'failed' })
  })

  it('logs and skips a malformed model event: the turn finishes normally and nothing is reported', async () => {
    scenario = 'malformed_usage'
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'done'])
    expect(list.at(-1)![1]).toEqual({ status: 'done' })
    expect(usageBatches).toEqual([])
    expect(spy.mock.calls.map(call => call[0])).toContain('[liwan-ai] skipped a malformed model_call event: MalformedUsageEvent')
    spy.mockRestore()
  })

  it('ends the browser stream before the usage report is answered, so a slow Odoo never holds the UI busy', async () => {
    scenario = 'usage'
    usageDelayMs = 400
    const response = await post('/api/ai/runs', { message: 'هلا' })
    const reader = response.body!.getReader()
    const decoder = new TextDecoder()
    let doneSeenAt = 0
    for (let chunk = await reader.read(); !chunk.done; chunk = await reader.read()) {
      if (!doneSeenAt && decoder.decode(chunk.value).includes('event: done')) doneSeenAt = Date.now()
    }
    const streamEndedAt = Date.now()
    expect(doneSeenAt).toBeGreaterThan(0)
    await waitFor(() => usageAnsweredAt > 0)
    expect(usageAnsweredAt).toBeGreaterThanOrEqual(streamEndedAt + 200) // Odoo answered well after the browser stream had closed
    expect(usageBatches).toHaveLength(1)
  })
})

describe('resume and status', () => {
  it('reports the mode the conversation started in, from Odoo and never from the browser', async () => {
    conversationModes = { r_1: 'help' }
    const help = await (await fetch(`${url}/api/ai/runs/r_1`, { headers: { cookie: 'session_id=s1' } })).json()
    expect(help.mode).toBe('help')
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=help')).toBe(true)
    conversationModes = {}
    expect((await (await fetch(`${url}/api/ai/runs/r_1`, { headers: { cookie: 'session_id=s1' } })).json()).mode).toBe('assistant')
  })
  it('keeps the run company on the server', async () => {
    const run = await (await fetch(`${url}/api/ai/runs/r_1`, { headers: { cookie: 'session_id=s1' } })).json()
    expect(run).not.toHaveProperty('company')
  })
  it('resumes nothing from a session switched to another company than the run was admitted in', async () => {
    // The checkpoint continues in company 2 while this session reports the usage in company 1, where no start row bills it.
    for (const [company, waiting] of [['2', WRITE_PENDING], [null, DRAFT_PENDING]] as const) {
      runCompany = company
      pending = waiting
      const response = await post('/api/ai/runs/r_1/resume', { call_id: waiting.call_id, decision: 'approved', data: waiting === DRAFT_PENDING ? { id: 42 } : undefined })
      expect(response.status, String(company)).toBe(409)
      expect((await response.json()).data).toMatchObject({ code: 'run_company_mismatch' })
    }
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit' || c.url.startsWith('/api/v1/tasks'))).toBe(false)
    expect(serviceCalls.filter(c => c.method === 'POST')).toEqual([])
  })
  it('resumes nothing under another billing than the run was admitted with', async () => {
    // A run started on the tenant's key waits for a tool; the tenant switches to the platform provider. Resuming it now would
    // bill the rest of the run to the balance, which its start never checked: refused before any tool, audit or service write.
    runBilling = 'tenant_key'
    for (const waiting of [WRITE_PENDING, DRAFT_PENDING]) {
      pending = waiting
      const response = await post('/api/ai/runs/r_1/resume', { call_id: waiting.call_id, decision: 'approved', data: waiting === DRAFT_PENDING ? { id: 42 } : undefined })
      expect(response.status, waiting.call_id).toBe(409)
      expect((await response.json()).data).toMatchObject({ code: 'run_billing_changed' })
    }
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit' || c.url.startsWith('/api/v1/tasks'))).toBe(false)
    expect(serviceCalls.filter(c => c.method === 'POST')).toEqual([])
  })
  describe('a company pinned for the whole request', () => {
    it('states the run\'s company on the tool and audit calls when the browser stated none', async () => {
      pending = WRITE_PENDING
      await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'approved' }))
      const calls = odooCalls.filter(c => c.url === '/api/v1/tasks/7/transition' || c.url === '/api/v1/ai/audit')
      expect(calls.map(c => [c.url, c.company])).toEqual([['/api/v1/tasks/7/transition', '1'], ['/api/v1/ai/audit', '1']])
      // Only the first `/api/v1/me` of the user's session goes out unpinned: it names the company the rest of the request
      // states. The usage recorder's probe is no session call and states none.
      expect(odooCalls.filter(c => c.company === undefined && c.url !== '/api/v1/ai/usage/service').map(c => c.url)).toEqual(['/api/v1/me'])
    })
    it('stops a read whose session switched company after the run\'s company was checked, and resumes nothing', async () => {
      pending = { call_id: 'c_6', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }
      switchCompanyOn = '/api/v1/ai/tools'
      // The switch happens while this request loads the catalog: that call itself states company 1 and is refused.
      const refused = await post('/api/ai/runs/r_1/resume', { call_id: 'c_6', decision: 'approved' })
      expect(refused.status).toBe(409)
      expect((await refused.json()).data).toMatchObject({ code: 'request_context_changed' })
      expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks') || c.url === '/api/v1/ai/audit')).toBe(false)
      expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
    })
    it('refuses the tool call itself when the session switches just before it, and resumes nothing', async () => {
      pending = { call_id: 'c_6', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }
      switchCompanyOn = '/api/v1/tasks'
      const refused = await post('/api/ai/runs/r_1/resume', { call_id: 'c_6', decision: 'approved' })
      expect(refused.status).toBe(409)
      expect((await refused.json()).data).toMatchObject({ code: 'request_context_changed' })
      // The tool and its audit row were both refused in company 2: nothing ran or was recorded there.
      expect(odooCalls.filter(c => c.url.startsWith('/api/v1/tasks') || c.url === '/api/v1/ai/audit').map(c => c.company)).toEqual(['1', '1'])
      expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
    })
    it('records no approval and resumes nothing when the session switched before the draft\'s audit', async () => {
      switchCompanyOn = '/api/v1/ai/audit'
      const refused = await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data: { id: 42 } })
      expect(refused.status).toBe(409)
      expect((await refused.json()).data).toMatchObject({ code: 'request_context_changed' })
      expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
    })
  })
  it('resumes with the user decision and relays the stream', async () => {
    const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data: { id: 42 } }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    expect(JSON.parse(serviceCalls.at(-1)!.body)).toEqual({ call_id: 'c_2', policy: POLICY, result: { ok: true, decision: 'approved', data: { id: 42 } } })
  })
  it('refuses a draft approval whose data is not just the created record', async () => {
    // Issue #556: the shape is strict, so nothing else can ride along into the audit row.
    for (const data of [{ id: 0 }, { id: -1 }, { id: 1.5 }, { id: '42' }, { id: 42, name: 'بوابة' }, { name: 'بوابة' }, {}]) {
      const response = await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data })
      expect(response.status, JSON.stringify(data)).toBe(422)
      await response.text()
    }
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })
  it('refuses a draft approval of a record Odoo does not hold for this caller, and records nothing', async () => {
    // Issue #556: the approval is recorded with the user's session, and Odoo verifies the id before it writes the row.
    const response = await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data: { id: 999 } })
    expect(response.status).toBe(422)
    expect((await response.json()).data).toMatchObject({ code: 'not_found' })
    // The row reached Odoo, which refused it: the approval was never recorded and the run was never resumed as approved.
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).result)).toEqual(['approved'])
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })
  it('executes an approved write_light with the caller cookie, audits it, and passes the real result', async () => {
    pending = WRITE_PENDING
    const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'approved', data: { task_id: 99, state: 'cancelled' } }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    const call = odooCalls.find(c => c.url === '/api/v1/tasks/7/transition')!
    expect(call.method).toBe('POST')
    expect(call.cookie).toBe('session_id=s1')
    expect(JSON.parse(call.body!)).toEqual({ state: 'done' })
    const audit = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect([audit.kind, audit.result, audit.tool_name, audit.http_status]).toEqual(['write_light', 'ok', 'pmo.update_task_state', 200])
    expect(JSON.parse(serviceCalls.at(-1)!.body)).toEqual({ call_id: 'c_3', policy: POLICY, result: { ok: true, data: { id: 7, state: 'done' }, decision: 'approved' } })
    expect(serviceCalls.filter(c => c.method === 'POST').map(c => c.url)).toEqual(['/v1/runs/r_1/claim', '/v1/runs/r_1/resume'])
    expect(JSON.parse(serviceCalls.find(c => c.url.endsWith('/claim'))!.body)).toEqual({ call_id: 'c_3' })
  })

  it.each([
    ['ok', ['withheld', 'run', 'token', 'answer', 'done']],
    ['http500', ['withheld', 'error', 'done']],
  ] as const)('tells the browser when something of a write\'s result was withheld (service resume: %s)', async (mode, names) => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    pending = WRITE_PENDING
    resumeMode = mode
    taskState = 'بانتظار تشخيص الطبيب'
    const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'approved' }))
    spy.mockRestore()
    expect(list.map(([n]) => n)).toEqual(names)
    expect(list[0]![1]).toEqual({ source: 'tool' })
    expect(JSON.parse(serviceCalls.at(-1)!.body).result.data).toEqual({ id: 7, state: '[sensitive text withheld]' })
  })

  it('reports a denied write_light as a failed real result', async () => {
    pending = WRITE_PENDING
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'approved' }, 'session_id=other'))
    const audit = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect([audit.kind, audit.result, audit.http_status]).toEqual(['write_light', 'denied', 403])
    expect(JSON.parse(serviceCalls.at(-1)!.body).result).toEqual({ ok: false, error: { code: 'forbidden', message: 'no' }, decision: 'approved' })
  })

  it('audits a rejected draft with the real values the model only knew as tokens', async () => {
    const { protectText, tokenKeyFrom } = await import('../outbound')
    const token = protectText('0551234567', tokenKeyFrom('test-secret-of-at-least-32-characters', { tenant: 'x', user: '42' }))
    pending = { ...DRAFT_PENDING, input: { name: `بوابة ${token}` } }
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'rejected' }))
    const audit = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect([audit.result, audit.input, audit.draft]).toEqual(['rejected', { name: 'بوابة 0551234567' }, { name: 'بوابة 0551234567' }])
  })

  it('executes nothing for a rejected write_light', async () => {
    pending = WRITE_PENDING
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'rejected' }))
    expect(odooCalls.some(c => c.url.includes('transition') || c.url === '/api/v1/ai/audit')).toBe(false)
    expect(JSON.parse(serviceCalls.at(-1)!.body)).toEqual({ call_id: 'c_3', policy: POLICY, result: { ok: false, decision: 'rejected' } })
  })

  it('answers 409 and executes nothing when the call_id does not match the pending call', async () => {
    pending = WRITE_PENDING
    const response = await post('/api/ai/runs/r_1/resume', { call_id: 'c_other', decision: 'approved' })
    expect(response.status).toBe(409)
    expect(odooCalls.some(c => c.url.includes('transition'))).toBe(false)
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })

  it('answers 409 when the run has no pending call', async () => {
    pending = null
    expect((await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved' })).status).toBe(409)
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })

  describe('a stalled read call', () => {
    const READ_PENDING = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }
    it('is executed again by the server on "approved", audited, announced and resumed', async () => {
      pending = READ_PENDING
      runStatus = 'waiting_tool'
      const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'approved' }))
      expect(list.map(([n]) => n)).toEqual(['tool_result', 'run', 'token', 'answer', 'done'])
      expect(list[0]![1]).toMatchObject({ call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: true })
      const tasksCall = odooCalls.find(c => c.url.startsWith('/api/v1/tasks'))!
      expect([tasksCall.cookie, tasksCall.url]).toEqual(['session_id=s1', '/api/v1/tasks?filter=mine'])
      expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).map(a => [a.kind, a.result])).toEqual([['read', 'ok']])
      expect(lastResume()).toEqual({ call_id: 'c_1', policy: POLICY, result: { ok: true, data: { items: [{ id: 5, name: 'تقرير' }], total: 1 } } })
      expect(serviceCalls.some(c => c.url.endsWith('/claim'))).toBe(false)
    })
    it('tells the browser when something of its result was withheld', async () => {
      pending = READ_PENDING
      runStatus = 'waiting_tool'
      taskName = 'الموظف لديه إعاقة'
      const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'approved' }))
      expect(list.map(([n]) => n)).toEqual(['tool_result', 'withheld', 'run', 'token', 'answer', 'done'])
      expect(list[1]![1]).toEqual({ source: 'tool' })
      expect(JSON.parse(serviceCalls.at(-1)!.body).result.data.items[0].name).toBe('[sensitive text withheld]')
    })
    it('answers 409 to a rejection and executes nothing', async () => {
      pending = READ_PENDING
      expect((await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'rejected' })).status).toBe(409)
      expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(false)
      expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
    })
  })

  it('resumes a setup conversation on the setup catalog and the setup provider', async () => {
    // A free agent's run is admitted under the vendor's assistance budget, the billing its resume names.
    runBilling = 'setup'
    pending = { call_id: 'c_9', tool: 'ai.apply_setting', kind: 'write_light', agent: 'ai', requires_approval: true, input: { key: 'crm.visibility', value: 'all' } }
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_9', decision: 'rejected' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=setup')).toBe(true)
    expect(lastResume().policy.provider_mode).toBe('setup')
  })

  it('resumes a help conversation on the help catalog and the platform provider', async () => {
    runBilling = 'setup'
    pending = { call_id: 'c_8', tool: 'ai_help.search_guide', kind: 'read', agent: 'ai_help', requires_approval: true, input: { query: 'x' } }
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_8', decision: 'rejected' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=help')).toBe(true)
    expect(lastResume().policy.provider_mode).toBe('setup')
  })

  it('resumes a platform tool of an ordinary conversation on the assistant catalog, whatever its name prefix', async () => {
    pending = { call_id: 'c_5', tool: 'ai.search_knowledge', kind: 'read', agent: 'pmo', requires_approval: false, input: { query: 'x', refs: [] } }
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_5', decision: 'approved' }))
    expect(odooCalls.some(c => c.url === '/api/v1/ai/tools?mode=setup')).toBe(false)
    expect(lastResume().policy.provider_mode).not.toBe('setup')
  })

  describe('a read the administrator set to approval', () => {
    const GATED = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: true, input: {} }
    it('runs the read only after the user approves it', async () => {
      pending = GATED
      const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'approved' }))
      expect(list[0]![0]).toBe('tool_result')
      expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(true)
    })
    it('answers a refusal with the decision and reads nothing', async () => {
      pending = GATED
      await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'rejected' }))
      expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(false)
      expect(lastResume()).toEqual({ call_id: 'c_1', policy: POLICY, result: { ok: false, decision: 'rejected' } })
    })
  })

  it.each([
    ['approved a write_light', WRITE_PENDING, 'approved'],
    ['rejected a write_light', WRITE_PENDING, 'rejected'],
    ['approved a draft', DRAFT_PENDING, 'approved'],
    ['rejected a draft', DRAFT_PENDING, 'rejected'],
  ])('answers 409 for every decision while the run is executing (%s)', async (_label, call, decision) => {
    pending = call
    runStatus = 'executing'
    expect((await post('/api/ai/runs/r_1/resume', { call_id: call.call_id, decision })).status).toBe(409)
    expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks') || c.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls.some(c => c.method === 'POST')).toBe(false)
  })

  it('rejects a cross-site resume', async () => {
    const response = await fetch(`${url}/api/ai/runs/r_1/resume`, { method: 'POST', headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: 'https://evil.example', 'sec-fetch-site': 'cross-site' }, body: '{"call_id":"c_2","decision":"approved"}' })
    expect(response.status).toBe(403)
    expect(serviceCalls).toEqual([])
  })

  it('shows a pending read as a card to approve once the administrator set it to approval', async () => {
    pending = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }
    TOOLS.items[0]!.requires_approval = true
    try {
      const response = await fetch(`${url}/api/ai/runs/r_1`, { headers: { cookie: 'session_id=s1' } })
      expect((await response.json()).pending.requires_approval).toBe(true)
    } finally {
      TOOLS.items[0]!.requires_approval = false
    }
  })

  it('returns the run status with its pending call', async () => {
    const response = await fetch(`${url}/api/ai/runs/r_1`, { headers: { cookie: 'session_id=s1' } })
    expect((await response.json()).pending.tool).toBe('pmo.draft_project')
    expect(serviceCalls.at(-1)!.headers['x-liwan-user']).toBe('42')
  })
})

describe('the sentence an approval card shows', () => {
  const previews = () => odooCalls.filter(c => c.url === '/api/v1/ai/tools/preview')
  const pendingCall = async () => (await (await fetch(`${url}/api/ai/runs/r_1`, { headers: { cookie: 'session_id=s1' } })).json()).pending
  /** Nothing the browser is told of a call may reach the service: no sentence of either language travels to it. */
  const serviceHeardNoSentence = () => serviceCalls.every(c => !/summary_(ar|en)|"summary"/.test(c.body))

  it('uses the catalog description for a read and makes no preview call', async () => {
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list[1]![1]).toMatchObject({ call_id: 'c_1', kind: 'read', summary_ar: 'م', summary_en: 'm' })
    expect(previews()).toEqual([])
    expect(serviceHeardNoSentence()).toBe(true)
  })

  it('uses the catalog description for a read the administrator set to approval, with no preview call', async () => {
    const tool = TOOLS.items[0]!
    tool.requires_approval = true
    try {
      const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
      expect(list[1]![1]).toMatchObject({ kind: 'read', requires_approval: true, summary_ar: 'م', summary_en: 'm' })
      expect(previews()).toEqual([])
    } finally {
      tool.requires_approval = false
    }
  })

  it('tells the browser a read finished without any sentence', async () => {
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.find(([name]) => name === 'tool_result')![1]).toEqual({ call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: true })
  })

  it('asks Odoo to describe a write with the input it would run, and shows the browser what Odoo answered', async () => {
    scenario = 'write_request'
    const list = await events(await post('/api/ai/runs', { message: 'انقل المهمة' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'done'])
    expect(previews().map(c => [c.method, c.cookie, JSON.parse(c.body!)])).toEqual([['POST', 'session_id=s1', { tool: 'pmo.update_task_state', input: { task_id: 7, state: 'done' } }]])
    expect(list[1]![1]).toMatchObject({ kind: 'write_light', summary_ar: 'سأعالج pmo.update_task_state: {"task_id":7,"state":"done"}', summary_en: 'I will handle pmo.update_task_state' })
    expect(serviceHeardNoSentence()).toBe(true)
  })

  it('sends the real values the model only knew as tokens, and the conversation\'s own mode', async () => {
    const { protectText, tokenKeyFrom } = await import('../outbound')
    draftInput = { name: `بوابة ${protectText('0551234567', tokenKeyFrom(TOKEN_KEY, { tenant: 'x', user: '42' }))}` }
    scenario = 'draft'
    const list = await events(await post('/api/ai/runs', { message: 'سوّ مشروع', mode: 'setup' }))
    expect(JSON.parse(previews()[0]!.body!)).toEqual({ tool: 'pmo.draft_project', input: { name: 'بوابة 0551234567' }, mode: 'setup' })
    expect(list[1]![1].input).toEqual({ name: 'بوابة 0551234567' })
    expect(serviceHeardNoSentence()).toBe(true)
  })

  it('describes a draft before it is audited as proposed', async () => {
    scenario = 'draft'
    await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    const order = odooCalls.map(c => c.url).filter(url => url === '/api/v1/ai/tools/preview' || url === '/api/v1/ai/audit')
    expect(order).toEqual(['/api/v1/ai/audit', '/api/v1/ai/tools/preview', '/api/v1/ai/audit'])
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).result)).toEqual(['ok', 'proposed'])
  })

  it.each(['refused', 'destroy'] as const)('shows no card and answers the call preview_unavailable when the preview fails (%s)', async (mode) => {
    previewMode = mode
    scenario = 'draft'
    const list = await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)).toEqual(['message'])
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs/r_1/resume')!.body)).toEqual({ call_id: 'c_2', policy: POLICY, result: { ok: false, error: { code: 'preview_unavailable', message: 'the details of pmo.draft_project could not be shown' } } })
    expect(serviceHeardNoSentence()).toBe(true)
  })

  it('shows no card for a write whose preview fails, and executes nothing', async () => {
    previewMode = 'refused'
    scenario = 'write_request'
    const list = await events(await post('/api/ai/runs', { message: 'انقل المهمة' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    expect(lastResume().result.error.code).toBe('preview_unavailable')
    expect(odooCalls.some(c => c.url.includes('transition'))).toBe(false)
  })

  it('treats a session switched to another company during the preview like any failed preview', async () => {
    switchCompanyOn = '/api/v1/ai/tools/preview'
    scenario = 'draft'
    const list = await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'done'])
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!).kind)).toEqual(['message'])
    expect(lastResume().result.error.code).toBe('preview_unavailable')
  })

  it('stops at the preview for a call that is not in the catalog: nothing is asked of Odoo', async () => {
    scenario = 'bogus_draft'
    await events(await post('/api/ai/runs', { message: 'سوّ مشروع' }))
    expect(previews()).toEqual([])
    expect(lastResume().result.error.code).toBe('unknown_tool')
  })

  describe('after a reload', () => {
    it('carries the sentences Odoo built for the pending call, from its restored input', async () => {
      const { protectText, tokenKeyFrom } = await import('../outbound')
      pending = { ...DRAFT_PENDING, input: { name: `بوابة ${protectText('0551234567', tokenKeyFrom(TOKEN_KEY, { tenant: 'x', user: '42' }))}` } }
      const call = await pendingCall()
      expect(JSON.parse(previews()[0]!.body!)).toEqual({ tool: 'pmo.draft_project', input: { name: 'بوابة 0551234567' } })
      expect(call).toMatchObject({ summary_ar: 'سأعالج pmo.draft_project: {"name":"بوابة 0551234567"}', summary_en: 'I will handle pmo.draft_project', input: { name: 'بوابة 0551234567' } })
    })

    it('describes a write in the run\'s own mode', async () => {
      conversationModes = { r_1: 'setup' }
      pending = WRITE_PENDING
      await pendingCall()
      expect(JSON.parse(previews()[0]!.body!)).toEqual({ tool: 'pmo.update_task_state', input: { task_id: 7, state: 'done' }, mode: 'setup' })
    })

    it.each(['refused', 'destroy'] as const)('gives null sentences when the preview fails (%s), never the tool name', async (mode) => {
      previewMode = mode
      pending = WRITE_PENDING
      const call = await pendingCall()
      expect([call.summary_ar, call.summary_en]).toEqual([null, null])
      expect(call).toMatchObject({ call_id: 'c_3', tool: 'pmo.update_task_state' })
    })

    it('uses the catalog description for a pending read, with no preview call', async () => {
      pending = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }
      expect(await pendingCall()).toMatchObject({ summary_ar: 'م', summary_en: 'm' })
      expect(previews()).toEqual([])
    })

    it('gives null sentences for a pending call whose tool left the catalog', async () => {
      pending = { call_id: 'c_1', tool: 'pmo.gone', kind: 'read', agent: 'pmo', requires_approval: false, input: {} }
      const call = await pendingCall()
      expect([call.summary_ar, call.summary_en]).toEqual([null, null])
      expect(previews()).toEqual([])
    })

    it('has no pending sentences for a run that waits for nothing', async () => {
      pending = null
      expect(await pendingCall()).toBeNull()
    })
  })

  it('tells the browser an approved read finished without any sentence', async () => {
    pending = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: true, input: {} }
    const list = await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_1', decision: 'approved' }))
    expect(list[0]).toEqual(['tool_result', { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: true }])
  })
})

describe('GET /api/ai/runs', () => {
  const get = (cookie = 'session_id=s1') => fetch(`${url}/api/ai/runs`, { headers: { cookie } })

  it('lists the caller own runs by asking the service with the caller identity only', async () => {
    const response = await get()
    expect(response.status).toBe(200)
    expect(await response.json()).toMatchObject({ total: 1, items: [{ run_id: 'r_1', title: 'هلا', status: 'done' }] })
    const call = serviceCalls.at(-1)!
    expect([call.method, call.url, call.headers['x-liwan-tenant'], call.headers['x-liwan-user'], call.headers.cookie]).toEqual(['GET', '/v1/runs', 'x', '42', undefined])
    expect(odooCalls.map(c => c.url)).toEqual(['/api/v1/me', '/api/v1/ai/tools'])
  })

  it('forwards an Odoo denial and never reaches the service', async () => {
    odooToolsStatus = 403
    expect((await get()).status).toBe(403)
    expect(serviceCalls).toEqual([])
  })

  it('answers 503 ai_unavailable when the service is down and refuses a list that breaks the contract', async () => {
    serviceDown = true
    const down = await get()
    expect([down.status, (await down.json()).data.code]).toEqual([503, 'ai_unavailable'])
    serviceDown = false
    runList = { items: [{ run_id: 'r_1', title: 'x', status: 'done', updated_at: 'yesterday', archived: false }], total: 1 }
    expect((await get()).status).toBe(500)
  })
})

describe('GET /api/ai/runs?archived=true', () => {
  const get = (query: string, cookie = 'session_id=s1') => fetch(`${url}/api/ai/runs${query}`, { headers: { cookie } })

  it('asks the service for the archived conversations only when told to', async () => {
    expect((await get('?archived=true')).status).toBe(200)
    expect(serviceCalls.at(-1)!.url).toBe('/v1/runs?archived=true')
    await get('?archived=false')
    expect(serviceCalls.at(-1)!.url).toBe('/v1/runs')
    await get('')
    expect(serviceCalls.at(-1)!.url).toBe('/v1/runs')
  })

  it('refuses an unknown archived value before calling anything', async () => {
    const response = await get('?archived=maybe')
    expect([response.status, (await response.json()).data.code]).toEqual([422, 'invalid'])
    expect(serviceCalls).toEqual([])
    expect(odooCalls).toEqual([])
  })
})

describe('PATCH /api/ai/runs/{id}', () => {
  const patch = (body: unknown, extra: Record<string, string> = {}, path = '/api/ai/runs/r_1') => fetch(`${url}${path}`, {
    method: 'PATCH', headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: url, 'sec-fetch-site': 'same-origin', ...extra }, body: JSON.stringify(body),
  })

  it('renames and archives through the service as the caller and returns the updated row', async () => {
    const response = await patch({ title: '  مشروع البوابة ', archived: true })
    expect(response.status).toBe(200)
    expect(await response.json()).toMatchObject({ run_id: 'r_1', title: 'مشروع البوابة', archived: true })
    const call = serviceCalls.at(-1)!
    expect([call.method, call.url, call.headers['x-liwan-tenant'], call.headers['x-liwan-user'], call.headers.cookie]).toEqual(['PATCH', '/v1/runs/r_1', 'x', '42', undefined])
    expect(JSON.parse(call.body)).toEqual({ title: 'مشروع البوابة', archived: true })
  })

  it('sends a typed title as typed: the service stores it and its 80-character contract holds', async () => {
    const title = `${'م'.repeat(40)} someone.with.long.address@example.com`
    const response = await patch({ title })
    expect(response.status).toBe(200)
    expect(JSON.parse(serviceCalls.at(-1)!.body).title).toBe(title)
  })

  it('sends the service only the fields of the contract', async () => {
    expect((await patch({ archived: false })).status).toBe(200)
    expect(JSON.parse(serviceCalls.at(-1)!.body)).toEqual({ archived: false })
    const bad = await patch({ title: 'ok', owner: 'x' })
    expect(bad.status).toBe(422)
  })

  it.each([{}, { title: '' }, { title: '   ' }, { title: 'x'.repeat(81) }, { title: 'a\nb' }, { archived: 'yes' }])('refuses %j before reaching Odoo or the service', async (body) => {
    const response = await patch(body)
    expect([response.status, (await response.json()).data.code]).toEqual([422, 'invalid'])
    expect(serviceCalls).toEqual([])
    expect(odooCalls).toEqual([])
  })

  it('refuses a rename or an archive in a read-only tenant before the service stores it', async () => {
    ME.platform.state = 'payment_suspended'
    const response = await patch({ title: 'x', archived: true })
    expect([response.status, (await response.json()).data.code]).toEqual([403, 'tenant_read_only'])
    expect(serviceCalls).toEqual([])
  })

  it('refuses a cross-site or non-JSON request', async () => {
    expect((await patch({ title: 'x' }, { 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect((await patch({ title: 'x' }, { 'content-type': 'text/plain' })).status).toBe(415)
    expect(serviceCalls).toEqual([])
  })

  it('answers 404 not_found for a run that is not the caller own and 502 for any other service failure', async () => {
    patchStatus = 404
    const missing = await patch({ title: 'x' })
    expect([missing.status, (await missing.json()).data.code]).toEqual([404, 'not_found'])
    patchStatus = 500
    const broken = await patch({ title: 'x' })
    expect([broken.status, (await broken.json()).data.code]).toEqual([502, 'ai_upstream'])
  })

  it('forwards an Odoo denial and answers 503 when the service is down', async () => {
    odooToolsStatus = 403
    expect((await patch({ title: 'x' })).status).toBe(403)
    expect(serviceCalls).toEqual([])
    odooToolsStatus = 200
    serviceDown = true
    const down = await patch({ title: 'x' })
    expect([down.status, (await down.json()).data.code]).toEqual([503, 'ai_unavailable'])
  })
})

const approve = (callId = 'c_3') => post('/api/ai/runs/r_1/resume', { call_id: callId, decision: 'approved' })
const transitions = () => odooCalls.filter(c => c.url.includes('/transition'))
const lastResume = () => JSON.parse(serviceCalls.filter(c => c.url.endsWith('/resume')).at(-1)!.body)

describe('claim before executing a write_light', () => {
  it('executes exactly once for two concurrent approvals', async () => {
    pending = WRITE_PENDING
    const [a, b] = await Promise.all([approve(), approve()])
    await Promise.all([a.text(), b.text()])
    expect([a.status, b.status].sort()).toEqual([200, 409])
    expect(transitions()).toHaveLength(1)
    expect(serviceCalls.filter(c => c.url.endsWith('/resume'))).toHaveLength(1)
  })

  it('answers 409 and executes nothing when the claim is refused', async () => {
    pending = WRITE_PENDING
    claimMode = 'conflict'
    expect((await approve()).status).toBe(409)
    expect(transitions()).toHaveLength(0)
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })

  it('does not claim drafts or rejections', async () => {
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data: { id: 42 } }))
    pending = WRITE_PENDING
    await events(await post('/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'rejected' }))
    expect(serviceCalls.some(c => c.url.endsWith('/claim'))).toBe(false)
  })

  it('keeps the real result and does not repeat the write when the audit fails afterwards', async () => {
    pending = WRITE_PENDING
    auditFailKind = 'write_light'
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await approve())
    expect(transitions()).toHaveLength(1)
    expect(lastResume()).toEqual({ call_id: 'c_3', policy: POLICY, result: { ok: true, data: { id: 7, state: 'done' }, decision: 'approved' } })
    expect(list.map(([n]) => n)).toEqual(['run', 'token', 'answer', 'error', 'done'])
    expect(list.find(([n]) => n === 'error')![1]).toEqual({ code: 'audit_failed', message: expect.any(String) })
    expect(JSON.stringify(list)).not.toContain('secret detail')
    expect(list.at(-1)![1]).toEqual({ status: 'done' })
    expect(JSON.stringify(spy.mock.calls)).not.toContain('secret detail')
    expect(spy).toHaveBeenCalled()
    spy.mockRestore()
  })

  it('answers invalid_arguments to the service for a path value that would traverse', async () => {
    pending = { ...WRITE_PENDING, input: { task_id: '..', state: 'done' } }
    await events(await approve())
    expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(false)
    expect(lastResume().result).toMatchObject({ ok: false, error: { code: 'invalid_arguments' }, decision: 'approved' })
  })
})

describe('Odoo network failures never strand the run', () => {
  it('resumes a claimed write with upstream_unavailable when the Odoo socket is destroyed', async () => {
    pending = WRITE_PENDING
    odooMode = 'destroy_writes'
    const list = await events(await approve())
    expect(lastResume()).toEqual({ call_id: 'c_3', policy: POLICY, result: { ok: false, error: { code: 'upstream_unavailable', message: expect.any(String) }, decision: 'approved' } })
    expect(JSON.stringify(lastResume())).not.toMatch(/ECONNRESET|fetch failed|socket/)
    expect(list.at(-1)![0]).toBe('done')
  })

  it('resumes a claimed write with upstream_unavailable when Odoo hangs past the timeout', async () => {
    pending = WRITE_PENDING
    odooMode = 'hang_writes'
    const original = AbortSignal.timeout.bind(AbortSignal)
    const spy = vi.spyOn(AbortSignal, 'timeout').mockImplementation(ms => original(ms === 15000 ? 150 : ms))
    try {
      await events(await approve())
    } finally { spy.mockRestore() }
    expect(lastResume().result).toMatchObject({ ok: false, error: { code: 'upstream_unavailable' }, decision: 'approved' })
  })

  it('resumes a read with upstream_unavailable when the Odoo socket is destroyed', async () => {
    odooMode = 'destroy_reads'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(lastResume()).toEqual({ call_id: 'c_1', policy: POLICY, result: { ok: false, error: { code: 'upstream_unavailable', message: expect.any(String) } } })
    expect(list.map(([n]) => n)).toContain('answer')
  })
})

describe('stream shape', () => {
  it('ends an error-only stream with done failed', async () => {
    scenario = 'error_only'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(list.map(([n]) => n)).toEqual(['run', 'error', 'done'])
    expect(list.at(-1)![1]).toEqual({ status: 'failed' })
  })

  it('resumes only after the service stream delivered done', async () => {
    scenario = 'read_slow_done'
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    const resumeAt = serviceCalls.find(c => c.url.endsWith('/resume'))!.at
    expect(doneSentAt).toBeGreaterThan(0)
    expect(resumeAt).toBeGreaterThanOrEqual(doneSentAt)
    expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'tool_result', 'token', 'answer', 'done'])
  })

  it('surfaces audit_failed for a failed read audit but still hands the result to the service', async () => {
    auditFailKind = 'read'
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await post('/api/ai/runs', { message: 'هلا' }))
    spy.mockRestore()
    expect(list.map(([n]) => n)).toEqual(['run', 'tool_request', 'tool_result', 'token', 'answer', 'error', 'done'])
    expect(lastResume().result.ok).toBe(true)
  })

  it('stops silently when the browser aborts mid-stream: no more Odoo calls, no service resume', async () => {
    scenario = 'read_slow_done'
    const controller = new AbortController()
    const response = await fetch(`${url}/api/ai/runs`, {
      method: 'POST', signal: controller.signal,
      headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: url, 'sec-fetch-site': 'same-origin' }, body: JSON.stringify({ message: 'هلا' }),
    })
    const reader = response.body!.getReader()
    await reader.read()
    controller.abort()
    await reader.cancel().catch(() => undefined)
    await new Promise(r => setTimeout(r, 700))
    expect(odooCalls.some(c => c.url.startsWith('/api/v1/tasks'))).toBe(false)
    expect(serviceCalls.some(c => c.url.endsWith('/resume'))).toBe(false)
  })
})

describe('draft rejection audit', () => {
  const rejectDraft = () => post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'rejected' })
  it('audits a rejected draft before resuming', async () => {
    await events(await rejectDraft())
    const rejected = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect(rejected).toEqual({ conversation_id: 'r_1', kind: 'draft', agent: 'pmo', tool_name: 'pmo.draft_project', input: { name: 'بوابة' }, result: 'rejected', http_status: null, draft: { name: 'بوابة' }, approved: null })
    expect(lastResume()).toEqual({ call_id: 'c_2', policy: POLICY, result: { ok: false, decision: 'rejected' } })
  })
  it('resumes even when that audit fails', async () => {
    auditFailKind = 'draft'
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await rejectDraft())
    spy.mockRestore()
    expect(lastResume()).toEqual({ call_id: 'c_2', policy: POLICY, result: { ok: false, decision: 'rejected' } })
    expect(list.map(([n]) => n)).toContain('answer')
  })
})

describe('draft approval audit (issue #556)', () => {
  const approveDraft = (data: Record<string, unknown> = { id: 42 }) => post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data })
  it('records the approval itself, taking the call and the payload from what the service and the create page named', async () => {
    await events(await approveDraft())
    const approved = odooCalls.filter(c => c.url === '/api/v1/ai/audit').map(c => JSON.parse(c.body!)).at(-1)
    expect(approved).toEqual({
      conversation_id: 'r_1', kind: 'draft', agent: 'pmo', tool_name: 'pmo.draft_project',
      input: { name: 'بوابة' }, result: 'approved', http_status: 201, draft: { name: 'بوابة' }, approved: { id: 42 },
    })
    // The service is resumed with the same decision and the same payload.
    expect(lastResume()).toEqual({ call_id: 'c_2', policy: POLICY, result: { ok: true, decision: 'approved', data: { id: 42 } } })
  })

  it('takes the payload from the browser but the call, the tool and the signer from the server', async () => {
    // A browser that names another call id never reaches the audit: the pending call of the service is the only one.
    expect((await post('/api/ai/runs/r_1/resume', { call_id: 'c_other', decision: 'approved', data: { id: 42 } })).status).toBe(409)
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit' && JSON.parse(c.body!).result === 'approved')).toBe(false)
    await events(await approveDraft({ id: 42 }))
    // The owner headers of the audit are the session's, never the browser's: nothing in the body names a user.
    const call = odooCalls.filter(c => c.url === '/api/v1/ai/audit').at(-1)!
    expect(call.cookie).toBe('session_id=s1')
    expect(JSON.parse(call.body!)).not.toHaveProperty('user_id')
    expect(JSON.parse(call.body!).approved).toEqual({ id: 42 })
  })

  it('still resumes the assistant when the approval row cannot be recorded', async () => {
    auditFailKind = 'draft'
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await approveDraft())
    spy.mockRestore()
    expect(lastResume()).toEqual({ call_id: 'c_2', policy: POLICY, result: { ok: true, decision: 'approved', data: { id: 42 } } })
    expect(list.map(([n]) => n)).toContain('answer')
    // The failure reaches the browser as the fixed `audit_failed` error event, and the assistant still answers.
    expect(list).toContainEqual(['error', { code: 'audit_failed', message: 'The action ran but its audit record could not be saved' }])
  })
})

describe('service token', () => {
  it('sends X-Liwan-Service-Token only when configured', async () => {
    await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(serviceCalls.every(c => c.headers['x-liwan-service-token'] === undefined)).toBe(true)
    serviceCalls = []; serviceToken = 'tok-123'
    await events(await post('/api/ai/runs', { message: 'هلا' }))
    expect(serviceCalls.length).toBeGreaterThan(0)
    expect(serviceCalls.every(c => c.headers['x-liwan-service-token'] === 'tok-123')).toBe(true)
  })
})

describe('start validation', () => {
  it.each([
    [{ message: 5 }], [{ message: 'x', run_id: 7 }], [{ message: 'x', context: 'project' }], [{ message: 'x', context: { page: 3 } }],
    [{ message: 'x', context: { page: 'project', id: 'a' } }], [{ message: ['x'] }],
  ])('answers 422 for %j', async (body) => {
    const response = await post('/api/ai/runs', body)
    expect(response.status).toBe(422)
    expect(odooCalls).toEqual([])
    expect(serviceCalls).toEqual([])
  })
  it('accepts a context with a page slug and an integer id', async () => {
    const list = await events(await post('/api/ai/runs', { message: 'هلا', context: { page: 'project', id: 12 } }))
    expect(list.at(-1)![0]).toBe('done')
    expect(JSON.parse(serviceCalls.find(c => c.url === '/v1/runs')!.body).context).toEqual({ page: 'project', id: 12 })
  })
})


describe('a failed service resume after the write ran', () => {
  it.each(['http500', 'destroy'] as const)('answers 200 with resume_failed and done failed (%s), having executed once', async (mode) => {
    pending = WRITE_PENDING
    resumeMode = mode
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const response = await approve()
    expect(response.status).toBe(200)
    const list = await events(response)
    spy.mockRestore()
    expect(list).toEqual([['error', { code: 'resume_failed', message: expect.any(String) }], ['done', { status: 'failed' }]])
    expect(JSON.stringify(list)).not.toMatch(/ECONNRESET|socket|fetch failed|status 500/)
    expect(transitions()).toHaveLength(1)
  })
  it('puts audit_failed before resume_failed when the audit also failed', async () => {
    pending = WRITE_PENDING
    resumeMode = 'destroy'
    auditFailKind = 'write_light'
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const list = await events(await approve())
    spy.mockRestore()
    expect(list.map(([n, d]) => [n, d.code ?? d.status])).toEqual([['error', 'audit_failed'], ['error', 'resume_failed'], ['done', 'failed']])
  })
  it('still fails with the service status when nothing was executed (an approved draft)', async () => {
    resumeMode = 'destroy'
    const response = await post('/api/ai/runs/r_1/resume', { call_id: 'c_2', decision: 'approved', data: { id: 42 } })
    expect(response.status).toBe(503)
    await response.text()
  })
})

describe('a request that outlives the verified session entry', () => {
  // The longest lifetime an entry can be given (NUXT_SESSION_CHECK_TTL_MS).
  const LIFETIME_MS = 60_000
  // Only ever forward, over both cases: they share the session, and an entry of the first must be expired in the second.
  let clock = Date.now()
  const later = () => { vi.setSystemTime(clock += LIFETIME_MS + 1) }
  beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }) })
  afterEach(() => { vi.useRealTimers() })

  it.each([
    ['a start that executes a read', '/api/ai/runs', { message: 'هلا' }, '/api/v1/tasks?filter=mine'],
    ['a resume that executes a claimed write', '/api/ai/runs/r_1/resume', { call_id: 'c_3', decision: 'approved' }, '/api/v1/tasks/7/transition'],
  ])('admits and charges %s once', async (_what, path, body, tool) => {
    pending = WRITE_PENDING
    later()
    // The entry expires while the run loads its catalog; the tool, its audit and a claimed write's shielded calls come after.
    onOdooCall = (called) => { if (called === '/api/v1/ai/tools') later() }
    const response = await post(path, body)
    expect(response.status).toBe(200)
    expect((await events(response)).at(-1)).toEqual(['done', { status: 'done' }])
    const called = odooCalls.map(call => call.url)
    expect(called.indexOf(tool)).toBeGreaterThan(called.indexOf('/api/v1/ai/tools'))
    expect(called.lastIndexOf('/api/v1/ai/audit')).toBeGreaterThan(called.indexOf(tool))
    expect([sessionChecks.length, charges.length]).toEqual([1, 1])
    expect(sessionChecks[0]).not.toHaveProperty('x-liwan-expected-company-id')
    // The entry really had expired: the next request is checked again.
    onOdooCall = null
    await (await post(path, body)).text()
    expect([sessionChecks.length, charges.length]).toEqual([2, 2])
  })
})

describe('a claimed write outlives the browser', () => {
  it('reads the service resume stream to its end silently when the browser aborts after the claim', async () => {
    pending = WRITE_PENDING
    resumeMode = 'slow'
    const controller = new AbortController()
    const response = await fetch(`${url}/api/ai/runs/r_1/resume`, {
      method: 'POST', signal: controller.signal,
      headers: { 'content-type': 'application/json', cookie: 'session_id=s1', origin: url, 'sec-fetch-site': 'same-origin' }, body: JSON.stringify({ call_id: 'c_3', decision: 'approved' }),
    })
    const reader = response.body!.getReader()
    await reader.read()
    controller.abort()
    await reader.cancel().catch(() => undefined)
    await new Promise(r => setTimeout(r, 900))
    expect(transitions()).toHaveLength(1)
    expect(resumeStreamFinished).toBe(true)
    expect(resumeStreamCancelled).toBe(false)
  })
})

describe('memory', () => {
  const call = (method: string, path: string) => fetch(`${url}${path}`, { method, headers: { cookie: 'session_id=s1', 'content-type': 'application/json', origin: url, 'sec-fetch-site': 'same-origin' }, ...(method === 'GET' ? {} : { body: '{}' }) })

  it('reads and deletes only the caller\'s own notes, named by the session', async () => {
    expect((await call('GET', '/api/ai/memory')).status).toBe(200)
    expect((await call('DELETE', '/api/ai/memory/5')).status).toBe(200)
    const memoryCalls = serviceCalls.filter(c => c.url.startsWith('/v1/memory'))
    expect(memoryCalls.map(c => [c.method, c.url, c.headers['x-liwan-user']])).toEqual([['GET', '/v1/memory', '42'], ['DELETE', '/v1/memory/5', '42']])
    expect((await call('DELETE', '/api/ai/memory/..%2Fruns')).status).toBe(422)
  })

  it('keeps the caller\'s own notes readable but not erasable while the tenant is read-only', async () => {
    ME.platform.state = 'payment_suspended'
    expect((await call('GET', '/api/ai/memory')).status).toBe(200)
    for (const path of ['/api/ai/memory', '/api/ai/memory/5']) {
      const response = await call('DELETE', path)
      expect(response.status, path).toBe(403)
      expect((await response.json()).data).toMatchObject({ code: 'tenant_read_only' })
    }
    expect(serviceCalls.filter(c => c.url.startsWith('/v1/memory')).map(c => c.method)).toEqual(['GET'])
  })

  it('reviews company notes only for the company Odoo authorized', async () => {
    companyAuthorizeStatus = 403
    expect((await call('GET', '/api/ai/company-memory')).status).toBe(403)
    expect(serviceCalls.some(c => c.url.startsWith('/v1/company-memory'))).toBe(false)
    companyAuthorizeStatus = 200
    expect((await call('POST', '/api/ai/company-memory/7/approve')).status).toBe(200)
    // The note is read first, so one that cannot be shared is never approved.
    expect(serviceCalls.filter(c => c.url.startsWith('/v1/company-memory')).map(c => c.url)).toEqual(['/v1/company-memory/1', '/v1/company-memory/1/7/approve'])
    // Reading asks Odoo with a GET (a read-only tenant keeps it); a change asks with the POST Odoo gates as a write.
    expect((await call('GET', '/api/ai/company-memory')).status).toBe(200)
    expect(odooCalls.filter(c => c.url === '/api/v1/ai/company-memory/authorize').map(c => c.method)).toEqual(['GET', 'GET', 'POST', 'GET'])
  })

  it('never approves a company note that carries the proposer\'s token', async () => {
    companyNoteList = { items: [{ id: 7, content: 'راسلنا على [email:AAAAAAAAAAAAAAAAAAAAAAAA]', status: 'proposed', proposed_by: '9', created_at: '2026-11-05T10:00:00Z' }], total: 1 }
    const response = await call('POST', '/api/ai/company-memory/7/approve')
    expect(response.status).toBe(422)
    expect((await response.json()).data).toMatchObject({ code: 'company_note_personal_value' })
    expect(serviceCalls.filter(c => c.method !== 'GET')).toEqual([])
  })

  it('refuses without the token key before anything is counted or deleted', async () => {
    tokenKey = ''
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    for (const response of [await post('/api/ai/runs', { message: 'هلا' }), await call('DELETE', '/api/ai/memory')]) {
      expect(response.status).toBe(503)
      expect((await response.json()).data).toMatchObject({ code: 'ai_unavailable' })
    }
    expect(odooCalls.some(c => c.url === '/api/v1/ai/audit')).toBe(false)
    expect(serviceCalls).toEqual([])
    vi.restoreAllMocks()
  })

  it('answers a dot-segment run id without reaching another route', async () => {
    // `fetch` would resolve the dots itself, so the path is sent as written.
    const raw = (method: string, path: string) => new Promise<number>((resolve, reject) => {
      const request = http.request(url, { method, path, headers: { cookie: 'session_id=s1', 'content-type': 'application/json', origin: url, 'sec-fetch-site': 'same-origin' } }, (response) => { response.resume(); resolve(response.statusCode!) })
      request.on('error', reject)
      request.end(method === 'GET' ? undefined : JSON.stringify({ title: 'x', call_id: 'c_1', decision: 'approved' }))
    })
    for (const id of ['.', '..']) {
      expect(await raw('GET', `/api/ai/runs/${id}`), id).toBe(404)
      expect(await raw('PATCH', `/api/ai/runs/${id}`), id).toBe(404)
      expect(await raw('POST', `/api/ai/runs/${id}/resume`), id).toBe(404)
    }
    expect((await post('/api/ai/runs', { message: 'هلا', run_id: '..' })).status).toBe(422)
    expect(odooCalls).toEqual([])
    expect(serviceCalls).toEqual([])
  })
})
