import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { applyEvent, parseSseChunk, useAiRun, type AiThreadItem } from '../useAiRun'
import { useAiStreamingRun } from '../useAiConversation'

describe('parseSseChunk', () => {
  it('splits complete blocks and keeps the remainder', () => {
    const { events, rest } = parseSseChunk('event: run\ndata: {"run_id":"r_1"}\n\nevent: token\ndata: {"text":"م')
    expect(events).toEqual([{ event: 'run', data: { run_id: 'r_1' } }])
    expect(rest).toBe('event: token\ndata: {"text":"م')
  })
})

describe('applyEvent', () => {
  const start = (): AiThreadItem[] => [{ kind: 'user', text: 'هلا' }]
  it('accumulates tokens into one assistant item and finalizes on answer', () => {
    let items = start()
    items = applyEvent(items, { event: 'token', data: { text: 'عن' } })
    items = applyEvent(items, { event: 'token', data: { text: 'دك' } })
    items = applyEvent(items, { event: 'answer', data: { text: 'عندك مهمة', records: [{ type: 'task', id: 5, label: 'تقرير' }] } })
    expect(items.at(-1)).toEqual({ kind: 'assistant', text: 'عندك مهمة', records: [{ type: 'task', id: 5, label: 'تقرير' }], streaming: false })
  })
  it('closes the streaming text when a tool request follows it', () => {
    let items = start()
    items = applyEvent(items, { event: 'token', data: { text: 'سأفحص' } })
    items = applyEvent(items, { event: 'tool_request', data: { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {}, summary_ar: 'أ', summary_en: 'r' } })
    expect(items[1]).toMatchObject({ kind: 'assistant', text: 'سأفحص', streaming: false })
  })
  it('records read tools as traces and write/draft requests as pending cards', () => {
    let items = start()
    items = applyEvent(items, { event: 'tool_request', data: { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {}, summary_ar: 'سأقرأ مهامك', summary_en: 'read' } })
    items = applyEvent(items, { event: 'tool_result', data: { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: false } })
    expect(items.at(-1)).toEqual({ kind: 'tool', callId: 'c_1', summaryAr: 'سأقرأ مهامك', summaryEn: 'read', state: 'denied' })
    items = applyEvent(items, { event: 'tool_request', data: { call_id: 'c_2', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة' }, summary_ar: 'سأجهّز', summary_en: 'draft' } })
    expect(items.at(-1)).toMatchObject({ kind: 'draft', callId: 'c_2', tool: 'pmo.draft_project', payload: { name: 'بوابة' }, state: 'pending' })
  })
  it('marks a pending card decided', () => {
    let items = start()
    items = applyEvent(items, { event: 'tool_request', data: { call_id: 'c_3', tool: 'pmo.update_task_state', kind: 'write_light', agent: 'pmo', requires_approval: true, input: { task_id: 7, state: 'done' }, summary_ar: 'سأغيّر', summary_en: 'change' } })
    items = applyEvent(items, { event: 'decided', data: { call_id: 'c_3', decision: 'approved' } })
    expect(items.at(-1)).toMatchObject({ kind: 'confirm', toolKind: 'write_light', state: 'approved' })
  })
  it('turns a stalled read back to running on retry and to stalled when the retry never reached the server', () => {
    let items: AiThreadItem[] = [{ kind: 'tool', callId: 'c_5', summaryAr: 'أ', summaryEn: 'a', state: 'stalled' }]
    items = applyEvent(items, { event: 'decided', data: { call_id: 'c_5', decision: 'approved' } })
    expect(items[0]).toMatchObject({ kind: 'tool', state: 'running' })
    items = applyEvent(items, { event: 'decided', data: { call_id: 'c_5', decision: 'pending' } })
    expect(items[0]).toMatchObject({ kind: 'tool', state: 'stalled' })
  })
  it('asks the user before a read the administrator set to approval', () => {
    const items = applyEvent(start(), { event: 'tool_request', data: { call_id: 'c_6', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: true, input: {}, summary_ar: 'سأقرأ', summary_en: 'read' } })
    expect(items.at(-1)).toMatchObject({ kind: 'confirm', callId: 'c_6', toolKind: 'read', state: 'pending' })
  })
  it('shows a hand-over to another agent and closes the text before it', () => {
    let items = applyEvent(start(), { event: 'token', data: { text: 'لحظة' } })
    items = applyEvent(items, { event: 'agent', data: { agent: 'hr', name: { ar: 'وكيل الموارد البشرية', en: 'HR agent' } } })
    expect(items.at(-2)).toMatchObject({ kind: 'assistant', streaming: false })
    expect(items.at(-1)).toEqual({ kind: 'agent', agent: 'hr', nameAr: 'وكيل الموارد البشرية', nameEn: 'HR agent' })
  })
  it('notices a withheld sentence under the user message', () => {
    let items = applyEvent(start(), { event: 'token', data: { text: 'لحظة' } })
    items = applyEvent(items, { event: 'withheld', data: { source: 'message' } })
    expect(items.map(item => item.kind)).toEqual(['user', 'withheld', 'assistant'])
    expect(items[1]).toEqual({ kind: 'withheld', source: 'message' })
  })
  it('notices a withheld value right after the read it concerns', () => {
    let items = applyEvent(start(), { event: 'tool_request', data: { call_id: 'c_7', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {}, summary_ar: 'أ', summary_en: 'a' } })
    items = applyEvent(items, { event: 'tool_result', data: { call_id: 'c_7', tool: 'pmo.list_my_tasks', kind: 'read', ok: true } })
    items = applyEvent(items, { event: 'withheld', data: { source: 'tool' } })
    expect(items.map(item => item.kind)).toEqual(['user', 'tool', 'withheld'])
    expect(items.at(-1)).toEqual({ kind: 'withheld', source: 'tool' })
  })
  it('marks a successful read as ok', () => {
    let items = start()
    items = applyEvent(items, { event: 'tool_request', data: { call_id: 'c_4', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {}, summary_ar: 'أ', summary_en: 'a' } })
    items = applyEvent(items, { event: 'tool_result', data: { call_id: 'c_4', tool: 'pmo.list_my_tasks', kind: 'read', ok: true } })
    expect(items.at(-1)).toMatchObject({ kind: 'tool', state: 'ok' })
  })
})

const sse = (...blocks: Array<[string, unknown]>) => blocks.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join('')
const streamResponse = (body: string) => new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode(body)); controller.close() } }), { status: 200, headers: { 'content-type': 'text/event-stream' } })
const jsonResponse = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
/** A response that stays open: the test decides when each event arrives and when the stream ends. */
function openStream() {
  const encoder = new TextEncoder()
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start(current) { controller = current } })
  return {
    response: new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } }),
    send(event: string, data: unknown) { controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)) },
    end() { controller.close() },
  }
}

describe('useAiRun', () => {
  let companyMe: { company: { id: number } } | null = null
  const fetchMock = vi.fn()
  beforeEach(() => {
    companyMe = null
    // The shared conversation state Nuxt provides to every surface.
    const states = new Map<string, ReturnType<typeof ref>>()
    vi.stubGlobal('useState', (key: string, init: () => unknown) => {
      if (!states.has(key)) states.set(key, ref(init()))
      return states.get(key)
    })
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
    vi.stubGlobal('useNuxtData', () => ({ data: { value: companyMe } }))
    vi.stubGlobal('fetch', fetchMock)
  })
  afterEach(() => {
    fetchMock.mockReset()
    vi.unstubAllGlobals()
  })

  it('streams a run: run id, tokens, answer and done', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(
      ['run', { run_id: 'r_1' }], ['token', { text: 'مرحبا' }],
      ['answer', { text: 'مرحبا بك', records: [] }], ['done', { status: 'done' }],
    )))
    const ai = useAiRun()
    await ai.send('هلا', { page: 'project', id: 12 })
    expect(ai.runId.value).toBe('r_1')
    expect(ai.status.value).toBe('done')
    expect(ai.items.value).toEqual([{ kind: 'user', text: 'هلا' }, { kind: 'assistant', text: 'مرحبا بك', records: [], streaming: false }])
    expect(JSON.parse(fetchMock.mock.calls[0]![1].body)).toMatchObject({ message: 'هلا', context: { page: 'project', id: 12 } })
  })

  it('places the streamed withheld notice and shows it again when the conversation is reloaded', async () => {
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_1' }], ['withheld', { source: 'message' }], ['done', { status: 'done' }])))
    const ai = useAiRun()
    await ai.send('هلا')
    expect(ai.items.value).toEqual([{ kind: 'user', text: 'هلا' }, { kind: 'withheld', source: 'message' }])
    fetchMock.mockResolvedValueOnce(jsonResponse(200, {
      run_id: 'r_1', status: 'done', mode: 'assistant', pending: null,
      messages: [{ role: 'user', content: '[sensitive text withheld] هلا' }, { role: 'assistant', content: 'أهلا' }, { role: 'user', content: 'شكرا' }],
    }))
    await ai.load('r_1')
    expect(ai.items.value.map(item => item.kind)).toEqual(['user', 'withheld', 'assistant', 'user'])
  })

  it('states the company the tab was loaded for on a send and on a decision, and none before me is known', async () => {
    fetchMock.mockImplementation(async () => streamResponse(sse(['run', { run_id: 'r_1' }], ['done', { status: 'waiting_user' }])))
    await useAiRun().send('هلا')
    expect(fetchMock.mock.calls[0]![1].headers).not.toHaveProperty('X-Liwan-Expected-Company-Id')
    companyMe = { company: { id: 4 } }
    const ai = useAiRun()
    await ai.send('مرة أخرى')
    expect(fetchMock.mock.calls[1]![1].headers).toMatchObject({ 'X-Liwan-Expected-Company-Id': '4' })
    await ai.decide('call_1', 'approved')
    expect(fetchMock.mock.calls[2]![0]).toContain('/resume')
    expect(fetchMock.mock.calls[2]![1].headers).toMatchObject({ 'X-Liwan-Expected-Company-Id': '4' })
  })

  it('states the loaded company when reopening a run', async () => {
    companyMe = { company: { id: 4 } }
    fetchMock.mockResolvedValue(jsonResponse(404, { code: 'not_found' }))
    await useAiRun().load('r_9')
    expect(fetchMock.mock.calls[0]![1].headers).toEqual({ 'X-Liwan-Expected-Company-Id': '4' })
  })

  it.each(['../other', 'bad/id', 'bad%2fid', '.'])('forwards no company identity to encoded or traversal run identifier %s', async (id) => {
    companyMe = { company: { id: 4 } }
    fetchMock.mockResolvedValue(jsonResponse(404, { code: 'not_found' }))
    await useAiRun().load(id)
    expect(fetchMock.mock.calls[0]![1].headers).toEqual({})
  })

  it('reloads the identity and says the company changed when the server refuses a stale tab', async () => {
    const refresh = vi.fn()
    vi.stubGlobal('refreshNuxtData', refresh)
    fetchMock.mockResolvedValue(jsonResponse(409, { data: { code: 'request_context_changed' } }))
    const ai = useAiRun()
    await ai.send('هلا')
    expect(refresh).toHaveBeenCalledWith('me')
    expect(ai.error.value).toBe('errors.codes.request_context_changed')
  })

  it('asks for the message again when the billing mode changed while it was starting', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(409, { data: { code: 'run_billing_changed', message: 'raw' } }))
    const ai = useAiRun()
    await ai.send('هلا')
    expect(ai.error.value).toBe('ai.errors.runBillingChanged')
    expect(ai.status.value).toBe('failed')
    expect(ai.unavailable.value).toBe(false)
  })

  it('keeps streaming on waiting_tool and moves to waiting_user on a pending card', async () => {
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_1' }], ['done', { status: 'waiting_tool' }])))
    const ai = useAiRun()
    await ai.send('أنشئ')
    expect(ai.status.value).toBe('streaming')
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['done', { status: 'waiting_user' }])))
    await ai.send('أكمل')
    expect(ai.status.value).toBe('waiting_user')
  })

  it('shows the limit event without a raw message', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['run', { run_id: 'r_1' }], ['limit_reached', { limit: 'max_steps' }], ['done', { status: 'limit_reached' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.limit.value).toBe('max_steps')
    expect(ai.status.value).toBe('limit_reached')
  })

  it('maps an error event to a fixed message, never the raw text', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['error', { code: 'provider_unavailable', message: 'sk-secret upstream stack trace' }], ['done', { status: 'failed' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.error.value).toBe('ai.errors.provider')
    fetchMock.mockResolvedValue(streamResponse(sse(['error', { code: 'weird', message: 'raw detail' }], ['done', { status: 'failed' }])))
    await ai.send('س')
    expect(ai.error.value).toBe('errors.generic')
    expect(ai.status.value).toBe('failed')
  })

  it('treats the monthly limit 403 as a limit state, not an error', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { data: { code: 'feature_not_included', details: { limit_key: 'ai.messages.monthly' } } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.limit.value).toBe('messages_monthly')
    expect(ai.status.value).toBe('limit_reached')
    expect(ai.error.value).toBeNull()
  })

  it('treats an empty prepaid balance as a limit state and keeps the instant it renews', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { data: { code: 'ai_balance_empty', message: 'الرصيد', details: { resets_at: '2026-11-15T21:00:00Z' } } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.limit.value).toBe('balance_empty')
    expect(ai.limitResetsAt.value).toBe('2026-11-15T21:00:00Z')
    expect(ai.status.value).toBe('limit_reached')
    expect(ai.error.value).toBeNull()
  })

  it('treats the monthly spend ceiling as a limit state that lifts at the month end', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { data: { code: 'ai_spend_ceiling', details: { resets_at: '2026-12-01T00:00:00Z' } } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.limit.value).toBe('spend_ceiling')
    expect(ai.limitResetsAt.value).toBe('2026-12-01T00:00:00Z')
    expect(ai.status.value).toBe('limit_reached')
    expect(ai.error.value).toBeNull()
  })

  it('shows no renewal instant for a refusal that names none', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { data: { code: 'ai_balance_empty', details: { resets_at: null } } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.limit.value).toBe('balance_empty')
    expect(ai.limitResetsAt.value).toBeNull()
  })

  it('clears the refusal and its renewal instant when the next message goes through', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(403, { data: { code: 'ai_spend_ceiling', details: { resets_at: '2026-12-01T00:00:00Z' } } }))
    const ai = useAiRun()
    await ai.send('س')
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_1' }], ['answer', { text: 'تم', records: [] }], ['done', { status: 'done' }])))
    await ai.send('وبعد؟')
    expect([ai.limit.value, ai.limitResetsAt.value, ai.status.value]).toEqual([null, null, 'done'])
  })

  it('falls to the generic error for the retired tokens_monthly limit key', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { data: { code: 'feature_not_included', details: { limit_key: 'ai.tokens.monthly' } } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.limit.value).toBeNull()
    expect(ai.status.value).toBe('failed')
    expect(ai.error.value).toBe('errors.generic')
  })

  it('does not keep a policy renewal instant when a limit event names a per-run limit', async () => {
    // A pending card keeps a run open, so a refused message can leave a renewal instant while the resume can still stream.
    fetchMock.mockResolvedValueOnce(jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user', messages: [],
      pending: { call_id: 'c_7', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة' }, summary_ar: 'مسودة مشروع باسم «بوابة»', summary_en: 'Project draft named "بوابة"' },
    }))
    const ai = useAiRun()
    await ai.load('r_9')
    fetchMock.mockResolvedValueOnce(jsonResponse(403, { data: { code: 'ai_balance_empty', details: { resets_at: '2026-11-15T21:00:00Z' } } }))
    await ai.send('س')
    expect(ai.limitResetsAt.value).toBe('2026-11-15T21:00:00Z')
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['limit_reached', { limit: 'max_steps' }], ['done', { status: 'limit_reached' }])))
    await ai.decide('c_7', 'approved')
    expect(ai.limit.value).toBe('max_steps')
    expect(ai.limitResetsAt.value).toBeNull()
  })

  it('takes the mode of a new conversation from its first message and of a reopened run from the server', async () => {
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_1' }], ['done', { status: 'done' }])))
    const ai = useAiRun()
    await ai.send('كيف؟', null, 'help')
    expect(ai.mode.value).toBe('help')
    await ai.send('وبعد؟', null, 'setup')
    expect(ai.mode.value).toBe('help')
    ai.reset()
    expect(ai.mode.value).toBeNull()
    fetchMock.mockResolvedValueOnce(jsonResponse(200, { run_id: 'r_9', mode: 'setup', status: 'done', messages: [], pending: null }))
    await ai.load('r_9')
    expect(ai.mode.value).toBe('setup')
  })

  it('shows the shared assistance budget as the limit of a setup or help conversation', async () => {
    fetchMock.mockResolvedValue(jsonResponse(403, { data: { code: 'feature_not_included', details: { limit_key: 'ai.assist.monthly' } } }))
    const ai = useAiRun()
    await ai.send('كيف؟', { page: 'hr', id: null }, 'help')
    expect(JSON.parse(fetchMock.mock.calls[0]![1].body)).toMatchObject({ message: 'كيف؟', mode: 'help', context: { page: 'hr', id: null } })
    expect(ai.limit.value).toBe('assist_monthly')
    expect(ai.status.value).toBe('limit_reached')
  })

  it('treats 503 ai_unavailable as the unavailable state', async () => {
    fetchMock.mockResolvedValue(jsonResponse(503, { data: { code: 'ai_unavailable' } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.unavailable.value).toBe(true)
    expect(ai.error.value).toBeNull()
  })

  it('treats a streamed ai_unavailable error as the unavailable state, like the 503 status', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['error', { code: 'ai_unavailable', message: 'the AI platform provider is not configured' }], ['done', { status: 'failed' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.unavailable.value).toBe(true)
    expect(ai.error.value).toBeNull()
    expect(ai.status.value).toBe('idle')
  })

  it('still shows a streamed upstream outage as a generic failure', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['error', { code: 'ai_upstream', message: 'AI service status 502' }], ['done', { status: 'failed' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.unavailable.value).toBe(false)
    expect(ai.error.value).toBe('errors.generic')
    expect(ai.status.value).toBe('failed')
  })

  it('clears the unavailable state on reset, so a fresh conversation can try again', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['error', { code: 'ai_unavailable', message: 'x' }], ['done', { status: 'failed' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.unavailable.value).toBe(true)
    ai.reset()
    expect(ai.unavailable.value).toBe(false)
  })

  it('reports a generic error for any other failed response', async () => {
    fetchMock.mockResolvedValue(jsonResponse(500, { data: { code: 'boom' } }))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.error.value).toBe('errors.generic')
    expect(ai.status.value).toBe('failed')
  })

  describe('reset', () => {
    it('forgets the open conversation and cancels its request, so a late answer cannot reappear', async () => {
      let aborted = false
      fetchMock.mockImplementationOnce((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
        init.signal!.addEventListener('abort', () => { aborted = true; reject(new DOMException('aborted', 'AbortError')) })
      }))
      const ai = useAiRun()
      const pending = ai.send('هلا')
      ai.reset()
      await pending
      expect(aborted).toBe(true)
      expect([ai.runId.value, ai.status.value, ai.items.value, ai.error.value, ai.limit.value]).toEqual([null, 'idle', [], null, null])
    })

    it('starts the next conversation fresh: the new send carries no run id and is not blocked', async () => {
      fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_1' }], ['answer', { text: 'أ', records: [] }], ['done', { status: 'done' }])))
      const ai = useAiRun()
      await ai.send('الأولى')
      ai.reset()
      fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_2' }], ['answer', { text: 'ب', records: [] }], ['done', { status: 'done' }])))
      await ai.send('الثانية')
      expect(JSON.parse(fetchMock.mock.calls[1]![1].body).run_id).toBeUndefined()
      expect(ai.runId.value).toBe('r_2')
      expect(ai.items.value).toEqual([{ kind: 'user', text: 'الثانية' }, { kind: 'assistant', text: 'ب', records: [], streaming: false }])
    })
  })

  it('load() rebuilds messages and a pending card with the sentences Odoo built for it', async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user',
      messages: [{ role: 'user', content: 'أنشئ مشروعًا' }, { role: 'assistant', content: 'جهزت' }],
      pending: { call_id: 'c_7', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة' }, summary_ar: 'مسودة مشروع باسم «بوابة»', summary_en: 'Project draft named "بوابة"' },
    }))
    const ai = useAiRun()
    await ai.load('r_9')
    expect(ai.runId.value).toBe('r_9')
    expect(ai.status.value).toBe('waiting_user')
    expect(ai.items.value).toHaveLength(3)
    expect(ai.items.value.at(-1)).toMatchObject({ kind: 'draft', callId: 'c_7', summaryAr: 'مسودة مشروع باسم «بوابة»', summaryEn: 'Project draft named "بوابة"', state: 'pending' })
  })

  it('load() keeps null sentences as null: the raw tool name is never shown in their place', async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user', messages: [],
      pending: { call_id: 'c_3', tool: 'pmo.update_task_state', kind: 'write_light', agent: 'pmo', requires_approval: true, input: { task_id: 7 }, summary_ar: null, summary_en: null },
    }))
    const ai = useAiRun()
    await ai.load('r_9')
    expect(ai.items.value.at(-1)).toMatchObject({ kind: 'confirm', toolKind: 'write_light', summaryAr: null, summaryEn: null, state: 'pending' })
  })

  it('load() refuses a run detail whose pending call names no sentences at all', async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user', messages: [],
      pending: { call_id: 'c_7', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: {} },
    }))
    const ai = useAiRun()
    await ai.load('r_9')
    expect(ai.items.value).toEqual([])
    expect(ai.status.value).toBe('failed')
  })

  it('decide() marks the card and posts the decision with data once', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user', messages: [],
      pending: { call_id: 'c_7', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة' }, summary_ar: 'مسودة مشروع باسم «بوابة»', summary_en: 'Project draft named "بوابة"' },
    }))
    const ai = useAiRun()
    await ai.load('r_9')
    fetchMock.mockResolvedValueOnce(streamResponse(sse(['answer', { text: 'تم', records: [] }], ['done', { status: 'done' }])))
    await ai.decide('c_7', 'approved', { id: 41 })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[1]![0]).toBe('/api/ai/runs/r_9/resume')
    expect(JSON.parse(fetchMock.mock.calls[1]![1].body)).toEqual({ call_id: 'c_7', decision: 'approved', data: { id: 41 } })
    expect(ai.items.value[0]).toMatchObject({ kind: 'draft', state: 'approved' })
    expect(ai.status.value).toBe('done')
  })

  it('load() of a missing run reports a generic error', async () => {
    fetchMock.mockResolvedValue(jsonResponse(404, { data: { code: 'not_found' } }))
    const ai = useAiRun()
    await ai.load('r_x')
    expect(ai.error.value).toBe('errors.generic')
    expect(ai.runId.value).toBeNull()
  })

  it('ends in failed when an error event is the last thing on the stream', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['run', { run_id: 'r_1' }], ['error', { code: 'weird', message: 'raw detail' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.status.value).toBe('failed')
    expect(ai.error.value).toBe('errors.generic')
  })

  it('ends in failed when the stream closes without done', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['run', { run_id: 'r_1' }], ['token', { text: 'نص' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.status.value).toBe('failed')
    expect(ai.error.value).toBe('errors.generic')
  })

  it('keeps the provider message when error is followed by done failed', async () => {
    fetchMock.mockResolvedValue(streamResponse(sse(['error', { code: 'provider_unavailable', message: 'x' }], ['done', { status: 'failed' }])))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.status.value).toBe('failed')
    expect(ai.error.value).toBe('ai.errors.provider')
  })

  it('fails with a fixed message when the fetch rejects', async () => {
    fetchMock.mockRejectedValue(new TypeError('NetworkError sk-secret'))
    const ai = useAiRun()
    await ai.send('س')
    expect(ai.status.value).toBe('failed')
    expect(ai.error.value).toBe('errors.generic')
  })

  it('aborts the request when the owning scope is disposed, without an error state', async () => {
    let signal: AbortSignal | undefined
    fetchMock.mockImplementation((_url: string, init: RequestInit) => {
      signal = init.signal as AbortSignal
      return new Promise((_resolve, reject) => signal!.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))))
    })
    const scope = effectScope()
    const ai = scope.run(() => useAiRun())!
    const pending = ai.send('س')
    expect(signal?.aborted).toBe(false)
    scope.stop()
    await pending
    expect(signal?.aborted).toBe(true)
    expect(ai.status.value).not.toBe('failed')
    expect(ai.error.value).toBeNull()
  })

  it('ignores a send while another request is in flight', async () => {
    let release!: () => void
    fetchMock.mockImplementation(() => new Promise((resolve) => { release = () => resolve(streamResponse(sse(['done', { status: 'done' }]))) }))
    const ai = useAiRun()
    const first = ai.send('أ')
    await ai.send('ب')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(ai.items.value).toEqual([{ kind: 'user', text: 'أ' }])
    release()
    await first
  })

  describe('decide() failures', () => {
    const pendingRun = jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user', messages: [],
      pending: { call_id: 'c_7', tool: 'pmo.draft_project', kind: 'draft', agent: 'pmo', requires_approval: true, input: { name: 'بوابة' }, summary_ar: 'مسودة مشروع باسم «بوابة»', summary_en: 'Project draft named "بوابة"' },
    })

    it.each([409, 503])('reverts the card to pending on a %s and shows a fixed error', async (status) => {
      fetchMock.mockResolvedValueOnce(pendingRun.clone())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(jsonResponse(status, { data: { code: 'ai_unavailable', message: 'raw' } }))
      await ai.decide('c_7', 'approved', { id: 1 })
      expect(ai.items.value[0]).toMatchObject({ kind: 'draft', state: 'pending' })
      expect(ai.error.value).toBe('ai.errors.decide')
      expect(ai.unavailable.value).toBe(false)
      expect(ai.status.value).toBe('waiting_user')
      expect(fetchMock).toHaveBeenCalledTimes(2)
    })

    it('asks the user to switch back when the run waits in another company', async () => {
      fetchMock.mockResolvedValueOnce(pendingRun.clone())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(jsonResponse(409, { data: { code: 'run_company_mismatch', message: 'raw' } }))
      await ai.decide('c_7', 'approved', { id: 1 })
      expect(ai.items.value[0]).toMatchObject({ kind: 'draft', state: 'pending' })
      expect(ai.error.value).toBe('ai.errors.runCompanyMismatch')
      // A later failure of another kind is not named as the company mismatch.
      fetchMock.mockRejectedValueOnce(new TypeError('offline'))
      await ai.decide('c_7', 'approved', { id: 1 })
      expect(ai.error.value).toBe('ai.errors.decide')
    })

    it('asks for a new message when the billing mode changed since the run started', async () => {
      fetchMock.mockResolvedValueOnce(pendingRun.clone())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(jsonResponse(409, { data: { code: 'run_billing_changed', message: 'raw' } }))
      await ai.decide('c_7', 'approved', { id: 1 })
      expect(ai.items.value[0]).toMatchObject({ kind: 'draft', state: 'pending' })
      expect(ai.error.value).toBe('ai.errors.runBillingChanged')
      expect(ai.unavailable.value).toBe(false)
      expect(ai.status.value).toBe('waiting_user')
    })

    it('reverts the card to pending on a network failure', async () => {
      fetchMock.mockResolvedValueOnce(pendingRun.clone())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockRejectedValueOnce(new TypeError('offline'))
      await ai.decide('c_7', 'rejected')
      expect(ai.items.value[0]).toMatchObject({ state: 'pending' })
      expect(ai.error.value).toBe('ai.errors.decide')
    })

    it('posts once on a rapid double decide', async () => {
      fetchMock.mockResolvedValueOnce(pendingRun.clone())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(streamResponse(sse(['done', { status: 'done' }])))
      await Promise.all([ai.decide('c_7', 'approved'), ai.decide('c_7', 'approved')])
      expect(fetchMock).toHaveBeenCalledTimes(2)
    })
  })

  describe('load() of a run that is not simply waiting for the user', () => {
    const run = (status: string, pending: unknown) => jsonResponse(200, { mode: 'assistant', run_id: 'r_9', status, messages: [{ role: 'user', content: 'س' }], pending })
    const read = { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {}, summary_ar: 'يعرض مهامي', summary_en: 'List my tasks' }
    const write = { call_id: 'c_3', tool: 'pmo.update_task_state', kind: 'write_light', agent: 'pmo', requires_approval: true, input: { task_id: 7, state: 'done' }, summary_ar: 'سأغيّر حالة المهمة «تقرير» (رقم 7، مشروع «بوابة») إلى «منجز»', summary_en: 'I will change the status of the task "تقرير" (#7, project "بوابة") to "Done"' }

    it('offers a stalled read (waiting_tool) as a retry, not a spinner', async () => {
      fetchMock.mockResolvedValueOnce(run('waiting_tool', read))
      const ai = useAiRun()
      await ai.load('r_9')
      expect(ai.status.value).toBe('waiting_user')
      expect(ai.items.value.at(-1)).toMatchObject({ kind: 'tool', callId: 'c_1', state: 'stalled' })
    })
    it('retrying the stalled read posts "approved" and the result settles the item', async () => {
      fetchMock.mockResolvedValueOnce(run('waiting_tool', read))
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(streamResponse(sse(
        ['tool_result', { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: true }],
        ['answer', { text: 'تم', records: [] }], ['done', { status: 'done' }],
      )))
      expect(await ai.decide('c_1', 'approved')).toBe(true)
      expect(JSON.parse(fetchMock.mock.calls[1]![1].body)).toEqual({ call_id: 'c_1', decision: 'approved' })
      expect(ai.items.value.find(item => item.kind === 'tool')).toMatchObject({ state: 'ok' })
      expect(ai.status.value).toBe('done')
    })
    it('puts a stalled read back to stalled when the retry never reached the server', async () => {
      fetchMock.mockResolvedValueOnce(run('waiting_tool', read))
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(jsonResponse(409, { data: { code: 'conflict' } }))
      expect(await ai.decide('c_1', 'approved')).toBe(false)
      expect(ai.items.value.find(item => item.kind === 'tool')).toMatchObject({ state: 'stalled' })
      expect(ai.status.value).toBe('waiting_user')
    })
    it('shows an executing run as waiting_user with its pending write card disabled', async () => {
      fetchMock.mockResolvedValueOnce(run('executing', write))
      const ai = useAiRun()
      await ai.load('r_9')
      expect(ai.status.value).toBe('waiting_user')
      expect(ai.items.value.at(-1)).toMatchObject({ kind: 'confirm', callId: 'c_3', state: 'pending', busy: true })
    })
    it('does not mark a normal waiting_user write card busy', async () => {
      fetchMock.mockResolvedValueOnce(run('waiting_user', write))
      const ai = useAiRun()
      await ai.load('r_9')
      expect(ai.status.value).toBe('waiting_user')
      expect(ai.items.value.at(-1)).not.toHaveProperty('busy')
    })
    it('maps running to idle when this page started no stream', async () => {
      fetchMock.mockResolvedValueOnce(run('running', null))
      const ai = useAiRun()
      await ai.load('r_9')
      expect(ai.status.value).toBe('idle')
    })
    it('keeps running as streaming while this page is streaming', async () => {
      let release!: () => void
      fetchMock.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve(streamResponse(sse(['done', { status: 'done' }]))) }))
      const ai = useAiRun()
      const sending = ai.send('س')
      fetchMock.mockResolvedValueOnce(run('running', null))
      await ai.load('r_9')
      expect(ai.status.value).toBe('streaming')
      release()
      await sending
    })
    it('maps waiting_tool without a pending call to idle, never a permanent spinner', async () => {
      fetchMock.mockResolvedValueOnce(run('waiting_tool', null))
      const ai = useAiRun()
      await ai.load('r_9')
      expect(ai.status.value).toBe('idle')
    })
  })

  describe('failures after the server accepted the decision', () => {
    const pendingWrite = () => jsonResponse(200, {
      mode: 'assistant', run_id: 'r_9', status: 'waiting_user', messages: [],
      pending: { call_id: 'c_3', tool: 'pmo.update_task_state', kind: 'write_light', agent: 'pmo', requires_approval: true, input: { task_id: 7 }, summary_ar: 'سأغيّر حالة المهمة «تقرير» (رقم 7، مشروع «بوابة») إلى «منجز»', summary_en: 'I will change the status of the task "تقرير" (#7, project "بوابة") to "Done"' },
    })
    it('keeps the card approved and shows the resume_failed message when the write ran but the resume failed', async () => {
      fetchMock.mockResolvedValueOnce(pendingWrite())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(streamResponse(sse(['error', { code: 'resume_failed', message: 'raw detail' }], ['done', { status: 'failed' }])))
      expect(await ai.decide('c_3', 'approved')).toBe(true)
      expect(ai.items.value[0]).toMatchObject({ kind: 'confirm', state: 'approved' })
      expect(ai.error.value).toBe('ai.errors.resumeFailed')
      expect(ai.status.value).toBe('failed')
    })
    it('shows audit_failed with its own message, not the generic one', async () => {
      fetchMock.mockResolvedValueOnce(pendingWrite())
      const ai = useAiRun()
      await ai.load('r_9')
      fetchMock.mockResolvedValueOnce(streamResponse(sse(['answer', { text: 'تم', records: [] }], ['error', { code: 'audit_failed', message: 'raw' }], ['done', { status: 'done' }])))
      await ai.decide('c_3', 'approved')
      expect(ai.error.value).toBe('ai.errors.auditFailed')
      expect(ai.items.value[0]).toMatchObject({ state: 'approved' })
    })
    it('keeps the card approved when the stream breaks after the server took the decision', async () => {
      fetchMock.mockResolvedValueOnce(pendingWrite())
      const ai = useAiRun()
      await ai.load('r_9')
      const broken = new Response(new ReadableStream({ start(controller) { controller.error(new TypeError('network')) } }), { status: 200 })
      fetchMock.mockResolvedValueOnce(broken)
      expect(await ai.decide('c_3', 'approved')).toBe(true)
      expect(ai.items.value[0]).toMatchObject({ state: 'approved' })
      expect(ai.error.value).toBe('errors.generic')
    })
  })

  describe('a run another surface is streaming', () => {
    const running = { mode: 'assistant', run_id: 'r_1', status: 'running', messages: [{ role: 'user', content: 'سؤال' }], pending: null }
    const settled = { mode: 'assistant', run_id: 'r_1', status: 'done', messages: [{ role: 'user', content: 'سؤال' }, { role: 'assistant', content: 'جواب' }], pending: null }
    const loads = () => fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method !== 'POST').length

    /** One surface is mid-answer on `r_1`; another surface opens the same run, as the page does from the shared id. */
    async function followerOfStreamingRun(options?: { enabled: () => boolean }) {
      const stream = openStream()
      let done = false
      fetchMock.mockImplementation(async (_url, init) => (init as RequestInit | undefined)?.method === 'POST' ? stream.response : jsonResponse(200, done ? settled : running))
      const streamer = useAiRun()
      const sending = streamer.send('سؤال')
      stream.send('run', { run_id: 'r_1' })
      await vi.waitFor(() => expect(streamer.runId.value).toBe('r_1'))
      const follower = useAiRun(options)
      await follower.load('r_1')
      return {
        streamer,
        follower,
        async settle() {
          done = true
          stream.send('answer', { text: 'جواب', records: [] })
          stream.send('done', { status: 'done' })
          stream.end()
          await sending
          await nextTick()
        },
      }
    }

    it('publishes the run it streams for the other surface, and clears it when its own stream settles', async () => {
      const stream = openStream()
      fetchMock.mockResolvedValue(stream.response)
      const ai = useAiRun()
      const sending = ai.send('س')
      stream.send('run', { run_id: 'r_1' })
      await vi.waitFor(() => expect(useAiStreamingRun().value).toBe('r_1'))
      stream.send('answer', { text: 'ج', records: [] })
      stream.send('done', { status: 'done' })
      stream.end()
      await sending
      expect(ai.status.value).toBe('done')
      expect(useAiStreamingRun().value).toBeNull()
      // Its own settle is not a reason to reload the thread it just built.
      expect(loads()).toBe(0)
    })

    it('shows its snapshot while the other surface streams, and reloads that run once the stream settles', async () => {
      const { follower, settle } = await followerOfStreamingRun()
      // Nothing streams here: the answer belongs to the other surface, so only the question is here for now.
      expect([follower.status.value, follower.items.value]).toEqual(['idle', [{ kind: 'user', text: 'سؤال' }]])
      expect(loads()).toBe(1)
      await settle()
      // nextTick starts the async watcher; it does not await the refreshed response body.
      await vi.waitFor(() => {
        expect(loads()).toBe(2)
        expect(follower.items.value).toEqual([{ kind: 'user', text: 'سؤال' }, { kind: 'assistant', text: 'جواب', records: [], streaming: false }])
        expect(follower.status.value).toBe('done')
      })
    })

    it('keeps a hidden surface silent when the other stream settles', async () => {
      const shown = ref(true)
      const { follower, settle } = await followerOfStreamingRun({ enabled: () => shown.value })
      shown.value = false
      await settle()
      expect(loads()).toBe(1)
      expect(follower.items.value).toEqual([{ kind: 'user', text: 'سؤال' }])
    })
  })

  describe('stop and failedPrompt recovery', () => {
    it('aborts and cancels an in-flight stream cleanly, keeps partial history and prevents late chunks from corrupting the next send', async () => {
      let aborted = false
      let cancelled = false
      const encoder = new TextEncoder()
      let firstController!: ReadableStreamDefaultController<Uint8Array>
      const firstBody = new ReadableStream<Uint8Array>({
        start(current) { firstController = current },
        cancel() { cancelled = true },
      })
      fetchMock.mockImplementationOnce((_url: string, init: RequestInit) => {
        init.signal!.addEventListener('abort', () => { aborted = true })
        return Promise.resolve(new Response(firstBody, { status: 200, headers: { 'content-type': 'text/event-stream' } }))
      })
      const ai = useAiRun()
      const sending = ai.send('سؤال أول')
      firstController.enqueue(encoder.encode('event: run\ndata: {"run_id":"r_stop"}\n\nevent: token\ndata: {"text":"بداية الجواب"}\n\n'))
      await vi.waitFor(() => expect(ai.items.value.at(-1)).toMatchObject({ kind: 'assistant', text: 'بداية الجواب', streaming: true }))
      ai.stop()
      expect(aborted).toBe(true)
      expect(cancelled).toBe(true)
      expect(ai.status.value).toBe('idle')
      expect(ai.error.value).toBeNull()
      expect(ai.runId.value).toBe('r_stop')
      expect(ai.items.value.at(-1)).toMatchObject({ kind: 'assistant', text: 'بداية الجواب', streaming: false })
      await sending
      const second = openStream()
      fetchMock.mockResolvedValueOnce(second.response)
      const followUp = ai.send('سؤال ثان')
      second.send('answer', { text: 'متابعة', records: [] })
      second.send('done', { status: 'done' })
      second.end()
      await followUp
      expect(ai.status.value).toBe('done')
      expect(ai.error.value).toBeNull()
      expect(ai.items.value.at(-1)).toMatchObject({ kind: 'assistant', text: 'متابعة', streaming: false })
    })

    it('drops the unsent user bubble on a pre-accept failure so retrying never duplicates it or traps an empty thread', async () => {
      fetchMock.mockRejectedValueOnce(new TypeError('offline'))
      const ai = useAiRun()
      expect(await ai.send('احفظ رسالتي')).toBe(false)
      expect(ai.failedPrompt.value).toBe('احفظ رسالتي')
      expect(ai.items.value).toEqual([])
      fetchMock.mockResolvedValueOnce(streamResponse(sse(['run', { run_id: 'r_ok' }], ['answer', { text: 'تم', records: [] }], ['done', { status: 'done' }])))
      expect(await ai.send('احفظ رسالتي')).toBe(true)
      expect(ai.failedPrompt.value).toBeNull()
      expect(ai.items.value).toEqual([
        { kind: 'user', text: 'احفظ رسالتي' },
        { kind: 'assistant', text: 'تم', records: [], streaming: false },
      ])
    })

    it('does not set failedPrompt or drop user history on a mid-stream failure after partial assistant tokens', async () => {
      fetchMock.mockResolvedValueOnce(streamResponse(sse(
        ['run', { run_id: 'r_mid' }],
        ['token', { text: 'جزء من الرد' }],
        ['error', { code: 'provider_unavailable', message: 'upstream dropped' }],
        ['done', { status: 'failed' }],
      )))
      const ai = useAiRun()
      expect(await ai.send('سؤال مقبول')).toBe(false)
      expect(ai.status.value).toBe('failed')
      expect(ai.error.value).toBe('ai.errors.provider')
      expect(ai.failedPrompt.value).toBeNull()
      expect(ai.items.value).toEqual([
        { kind: 'user', text: 'سؤال مقبول' },
        { kind: 'assistant', text: 'جزء من الرد', records: [], streaming: true },
      ])
    })
  })
})
