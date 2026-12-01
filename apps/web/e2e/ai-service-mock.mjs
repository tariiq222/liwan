#!/usr/bin/env node
// A scripted Liwan AI service for the mock stack: no model, deterministic runs.
// A message containing «مشروع» asks for a project draft (a plain answer when the request's catalog has no draft tool);
// any other message reads the caller's tasks once and answers from the result.
import http from 'node:http'

const PORT = Number(process.env.AI_MOCK_PORT ?? 4499)
const runs = new Map()
let clock = 0
const TITLE_MAX = 60
const titleOf = message => { const text = message.split(/\s+/).filter(Boolean).join(' '); return text.length <= TITLE_MAX ? text : `${text.slice(0, TITLE_MAX - 1)}…` }
// The real service asks the model for a title after the first answer; the mock names a conversation by what it answered.
const generatedTitle = message => (/مشروع/.test(message) ? 'مسودة مشروع' : 'ملخص المهام')
const summary = (run_id, run) => ({ run_id, title: run.title, status: run.status, updated_at: run.updatedAt, archived: run.archived })
// Provider usage the real service reports before every model call (plan) and after the first answer (title); the Nuxt server forwards it to Odoo and never to the browser.
// Each call names the turn and the billing of the message its run continues (the Odoo start row the request named in `turn_id`
// and its policy's provider mode), a resume included.
let callSeq = 0
function modelPair(run, kind, inputTokens, outputTokens) {
  const call_id = (++callSeq).toString(16).padStart(16, '0')
  const called_at = new Date(Date.UTC(2026, 9, 16, 8, 0, ++clock)).toISOString()
  return [
    ['model_call', { call_id, turn_id: run.turn, kind, capability: kind === 'title' ? 'quick' : 'standard', billing: run.billing, provider: 'mock', model: 'mock-model', called_at }],
    ['model_usage', { call_id, outcome: 'ok', input_tokens: inputTokens, output_tokens: outputTokens, cost: null, charge: null }],
  ]
}
const touch = run => { run.updatedAt = new Date(Date.UTC(2026, 9, 16, 8, 0, ++clock)).toISOString() }

function sse(res, events) {
  res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' })
  for (const [event, data] of events) res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
  res.end()
}
function reply(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}
const readBody = req => new Promise((resolve) => { let b = ''; req.on('data', c => (b += c)); req.on('end', () => resolve(b)) })
const owner = req => `${req.headers['x-liwan-tenant']}|${req.headers['x-liwan-user']}`

function finish(run, text, records) {
  run.pending = null
  run.status = 'done'
  run.messages.push({ role: 'assistant', content: text })
  const users = run.messages.filter(message => message.role === 'user')
  if (users.length === 1 && !run.titleLocked) run.title = generatedTitle(users[0].content)
  return [...modelPair(run, 'plan', 120, 12), ['token', { text: text.slice(0, 5) }], ['answer', { text, records }], ...(users.length === 1 ? modelPair(run, 'title', 40, 4) : []), ['done', { status: 'done' }]]
}

function start(run, id, message) {
  const hasDraftTool = run.tools.some(tool => tool.name === 'pmo.draft_project' && tool.kind === 'draft')
  if (/مشروع/.test(message)) {
    if (!hasDraftTool) return [['run', { run_id: id }], ...finish(run, 'لا أملك أداة لتجهيز مسودة مشروع لك، فصلاحياتك لا تسمح بإنشاء المشاريع.', [])]
    run.pending = { call_id: `c_${run.messages.length}`, tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة إرادة', objectives: [{goal:'إطلاق البوابة'}], success_criteria:'تشغيل البوابة خلال شهر' } }
    run.status = 'waiting_user'
    return [['run', { run_id: id }], ...modelPair(run, 'plan', 90, 20), ['tool_request', { ...run.pending, summary_ar: 'سأجهّز مسودة مشروع', summary_en: 'I will prepare a project draft' }], ['done', { status: 'waiting_user' }]]
  }
  run.pending = { call_id: `c_${run.messages.length}`, tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: { limit: 10 } }
  run.status = 'waiting_tool'
  return [['run', { run_id: id }], ...modelPair(run, 'plan', 90, 20), ['tool_request', { ...run.pending, summary_ar: 'سأقرأ مهامك', summary_en: 'I will read your tasks' }], ['done', { status: 'waiting_tool' }]]
}

function resume(run, id, result) {
  const wasDraft = run.pending.kind === 'draft'
  if (wasDraft) {
    const approved = result.decision === 'approved'
    const records = approved ? [{ type: 'project', id: result.data.id, label: 'بوابة إرادة' }] : []
    return [['run', { run_id: id }], ...finish(run, approved ? 'أُنشئ المشروع بعد اعتمادك.' : 'حسنًا، ألغيت المسودة.', records)]
  }
  if (!result.ok) return [['run', { run_id: id }], ...finish(run, 'لا تملك صلاحية قراءة المهام.', [])]
  const records = result.data.items.slice(0, 3).map(item => ({ type: 'task', id: item.id, label: item.name }))
  return [['run', { run_id: id }], ...finish(run, `عندك ${result.data.total} مهمة، منها «${result.data.items[0]?.name ?? '—'}».`, records)]
}

// The tenant's own AI configuration: never the key, only whether one is set and its last four characters.
const NOTES = [{ id: 1, owner: '2', content: 'يفضّل الإجابات في نقاط مختصرة', created_at: '2026-11-05T09:00:00Z' }]
const COMPANY_NOTES = [
  { id: 11, company: '1', content: 'نسمّي العملاء «شركاء»', status: 'proposed', proposed_by: '2', created_at: '2026-11-05T09:00:00Z' },
  { id: 12, company: '1', content: 'نكتب بالعربية الفصحى المختصرة', status: 'approved', proposed_by: '2', created_at: '2026-11-04T09:00:00Z' },
]
const TENANT = {
  retention_days: 30, leaver_retention_days: 30, key: { configured: false, provider: null, model: null, last4: null, updated_at: null, base_url: null },
  platform: { provider: 'mock', model: 'mock-model' },
  providers: [
    { name: 'anthropic', needs_api_key: true, needs_base_url: false }, { name: 'openai', needs_api_key: true, needs_base_url: false },
    { name: 'openai_compatible', needs_api_key: true, needs_base_url: true }, { name: 'ollama', needs_api_key: false, needs_base_url: false },
  ],
}

http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://127.0.0.1:${PORT}`)
  const body = JSON.parse((await readBody(req)) || '{}')
  if (req.method === 'POST' && url.pathname === '/v1/runs') {
    const id = body.run_id ?? body.new_run_id
    const run = runs.get(id) ?? { owner: owner(req), title: titleOf(body.message), titleLocked: false, archived: false, messages: [], pending: null, status: 'running', tools: [], company: null, billing: null }
    runs.set(id, run)
    touch(run)
    run.tools = body.tools ?? run.tools
    run.turn = body.turn_id
    run.company = body.company ?? null
    run.billing = body.policy?.provider_mode ?? 'platform'
    run.messages.push({ role: 'user', content: body.message })
    return sse(res, start(run, id, body.message))
  }
  const resumeMatch = url.pathname.match(/^\/v1\/runs\/([^/]+)\/resume$/)
  if (req.method === 'POST' && resumeMatch) {
    const run = runs.get(resumeMatch[1])
    if (!run || run.owner !== owner(req)) return reply(res, 404, {})
    if (!run.pending || run.pending.call_id !== body.call_id) return reply(res, 409, {})
    return sse(res, resume(run, resumeMatch[1], body.result))
  }
  if (req.method === 'GET' && url.pathname === '/v1/runs') {
    const archived = url.searchParams.get('archived') === 'true'
    const mine = [...runs.entries()].filter(([, run]) => run.owner === owner(req) && run.archived === archived).sort(([, a], [, b]) => b.updatedAt.localeCompare(a.updatedAt))
    const items = mine.map(([run_id, run]) => summary(run_id, run))
    return reply(res, 200, { items, total: items.length })
  }
  const get = url.pathname.match(/^\/v1\/runs\/([^/]+)$/)
  if (req.method === 'PATCH' && get) {
    const run = runs.get(get[1])
    if (!run || run.owner !== owner(req)) return reply(res, 404, {})
    const title = typeof body.title === 'string' ? body.title.trim() : undefined
    if ((title === undefined && body.archived === undefined) || (title !== undefined && (title.length < 1 || title.length > 80))) return reply(res, 422, {})
    if (title !== undefined) Object.assign(run, { title, titleLocked: true })
    if (body.archived !== undefined) run.archived = body.archived
    return reply(res, 200, summary(get[1], run))
  }
  if (req.method === 'GET' && get) {
    const run = runs.get(get[1])
    if (!run || run.owner !== owner(req)) return reply(res, 404, {})
    return reply(res, 200, { run_id: get[1], status: run.status, messages: run.messages, pending: run.pending, company: run.company ?? null, billing: run.billing ?? null })
  }
  if (url.pathname === '/v1/tenant/config' || url.pathname.startsWith('/v1/tenant/config/')) {
    if (req.method === 'PUT' && url.pathname === '/v1/tenant/config/retention') TENANT.retention_days = body.retention_days
    if (req.method === 'PUT' && url.pathname === '/v1/tenant/config/leaver-retention') TENANT.leaver_retention_days = body.leaver_retention_days
    if (req.method === 'PUT' && url.pathname === '/v1/tenant/config/key') TENANT.key = { configured: true, provider: body.provider, model: body.model, last4: String(body.api_key).slice(-4), updated_at: new Date().toISOString(), base_url: body.base_url ?? null }
    if (req.method === 'DELETE' && url.pathname === '/v1/tenant/config/key') TENANT.key = { configured: false, provider: null, model: null, last4: null, updated_at: null, base_url: null }
    return reply(res, 200, TENANT)
  }
  // Memory: each employee's notes by the owner header, the company's notes by the company the Nuxt server names.
  const mine = req.headers['x-liwan-user']
  if (url.pathname === '/v1/memory' || url.pathname.startsWith('/v1/memory/')) {
    const id = Number(url.pathname.split('/')[3])
    if (req.method === 'DELETE') NOTES.splice(0, NOTES.length, ...NOTES.filter(n => n.owner !== mine || (id && n.id !== id)))
    const items = NOTES.filter(n => n.owner === mine).map(({ id: noteId, content, created_at }) => ({ id: noteId, content, created_at }))
    return reply(res, 200, { items, total: items.length })
  }
  const companyMatch = url.pathname.match(/^\/v1\/company-memory\/(\d+)(?:\/(\d+)(\/approve)?)?$/)
  if (companyMatch) {
    const [, company, noteId, approve] = companyMatch
    const note = COMPANY_NOTES.find(n => n.company === company && n.id === Number(noteId))
    if (noteId && !note) return reply(res, 404, { detail: 'not_found' })
    if (approve) note.status = 'approved'
    else if (req.method === 'DELETE') COMPANY_NOTES.splice(COMPANY_NOTES.indexOf(note), 1)
    const items = COMPANY_NOTES.filter(n => n.company === company).map(({ company: _c, ...rest }) => rest)
    return reply(res, 200, { items, total: items.length })
  }
  if (url.pathname === '/healthz') return reply(res, 200, { ok: true })
  reply(res, 404, {})
}).listen(PORT, '127.0.0.1', () => process.stderr.write(`ai mock on ${PORT}\n`))
