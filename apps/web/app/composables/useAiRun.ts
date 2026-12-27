import { computed, getCurrentScope, onScopeDispose, ref, toRaw, watch } from 'vue'
import { AiEventSchema, AiRunDetailSchema, type AiConversationMode, type AiEvent, type AiRecordRef, type Me, type AiRunMode, type AiRunDetail, type AiRunStatusValue, type AiToolRequest } from '@liwan/contracts'
import { carriesWithheld } from '../../shared/utils/sensitiveValues'
import { useAiStreamingRun } from './useAiConversation'
import { EXPECTED_COMPANY_HEADER, forwardsApiIdentity } from './useApi'

/** The two sentences of a call as Odoo described it; both null on a reloaded card Odoo could not describe (it cannot be approved). */
type ItemSummary = { summaryAr: string | null; summaryEn: string | null }
export type AiThreadItem =
  | { kind: 'user'; text: string }
  | { kind: 'assistant'; text: string; records: AiRecordRef[]; streaming: boolean }
  | ({ kind: 'tool'; callId: string; state: 'running' | 'ok' | 'denied' | 'failed' | 'stalled' } & ItemSummary)
  | ({ kind: 'confirm'; callId: string; tool: string; toolKind: 'read' | 'write_light'; input: Record<string, unknown>; state: 'pending' | 'approved' | 'rejected'; busy?: boolean } & ItemSummary)
  | ({ kind: 'draft'; callId: string; tool: string; payload: Record<string, unknown>; state: 'pending' | 'approved' | 'rejected' } & ItemSummary)
  | { kind: 'agent'; agent: string; nameAr: string; nameEn: string }
  | { kind: 'withheld'; source: 'message' | 'tool' }

export type AiLimit = 'max_tool_calls' | 'max_steps' | 'timeout' | 'messages_monthly' | 'messages_per_user' | 'assist_monthly' | 'output_tokens' | 'input_tokens' | 'balance_empty' | 'spend_ceiling' | 'consent_required' | 'tenant_key_missing'
/** The limits that stop every new message until something changes (a new month, a top-up, a signature, a key), not just this run. */
const BLOCKING_LIMITS: ReadonlySet<AiLimit> = new Set(['messages_monthly', 'messages_per_user', 'assist_monthly', 'balance_empty', 'spend_ceiling', 'consent_required', 'tenant_key_missing'])
export const isBlockingLimit = (limit: AiLimit | null) => limit !== null && BLOCKING_LIMITS.has(limit)
export type AiRunState = 'idle' | 'streaming' | 'waiting_user' | 'done' | 'failed' | 'limit_reached'
/** A reloaded call carries null sentences when Odoo could not describe it; a live one always has both. */
type PendingRequest = Omit<AiToolRequest, 'summary_ar' | 'summary_en'> & { summary_ar: string | null; summary_en: string | null }
type LocalEvent =
  | Exclude<AiEvent, { event: 'tool_request' }>
  | { event: 'tool_request'; data: PendingRequest }
  | { event: 'decided'; data: { call_id: string; decision: 'approved' | 'rejected' | 'pending' } }
type DecidableItem = Extract<AiThreadItem, { kind: 'confirm' | 'draft' }>

// The package limit a 403 names, as the limit the assistant shows.
const MONTHLY_LIMITS: Record<string, AiLimit> = {
  'ai.messages.monthly': 'messages_monthly', 'ai.messages.per_user_monthly': 'messages_per_user', 'ai.assist.monthly': 'assist_monthly',
}
// The tenant policy refusals the Nuxt server answers before a message is counted: the acknowledgement, the prepaid balance
// (and the free allowance), the monthly spend ceiling and the own-key setup. `ai.tokens.monthly` is retired (spec 2026-11-10 §5.4).
const POLICY_REFUSALS: Record<string, AiLimit> = {
  ai_consent_required: 'consent_required',
  ai_balance_empty: 'balance_empty',
  ai_spend_ceiling: 'spend_ceiling',
  ai_tenant_key_missing: 'tenant_key_missing',
}
const ERROR_MESSAGES: Record<string, string> = {
  provider_unavailable: 'ai.errors.provider',
  audit_failed: 'ai.errors.auditFailed',
  resume_failed: 'ai.errors.resumeFailed',
}
// The refusals a retry of the same request cannot lift: the run was admitted under another company or another billing mode
// (a resume), or the billing mode changed while a new message was starting, so the user is told the one action that works.
const RUN_REFUSALS: Record<string, string> = {
  run_company_mismatch: 'ai.errors.runCompanyMismatch',
  run_billing_changed: 'ai.errors.runBillingChanged',
}

export function parseSseChunk(buffer: string): { events: AiEvent[]; rest: string } {
  const events: AiEvent[] = []
  let rest = buffer
  let index: number
  while ((index = rest.indexOf('\n\n')) >= 0) {
    const block = rest.slice(0, index)
    rest = rest.slice(index + 2)
    const name = block.match(/^event: (.+)$/m)?.[1]
    const data = block.match(/^data: (.+)$/m)?.[1]
    if (name && data) events.push(AiEventSchema.parse({ event: name, data: JSON.parse(data) }))
  }
  return { events, rest }
}

export function applyEvent(items: AiThreadItem[], event: LocalEvent): AiThreadItem[] {
  const next = [...items]
  const last = next.at(-1)
  switch (event.event) {
    case 'token': {
      if (last?.kind === 'assistant' && last.streaming) next[next.length - 1] = { ...last, text: last.text + event.data.text }
      else next.push({ kind: 'assistant', text: event.data.text, records: [], streaming: true })
      return next
    }
    case 'answer': {
      const item = { kind: 'assistant' as const, text: event.data.text, records: event.data.records, streaming: false }
      if (last?.kind === 'assistant' && last.streaming) next[next.length - 1] = item
      else next.push(item)
      return next
    }
    case 'tool_request': {
      // Text streamed before a tool call is final: close it so it does not stay "thinking".
      if (last?.kind === 'assistant' && last.streaming) next[next.length - 1] = { ...last, streaming: false }
      const { call_id: callId, kind, tool, input, summary_ar: summaryAr, summary_en: summaryEn } = event.data
      const base = { callId, summaryAr, summaryEn }
      // A read the administrator set to approval waits for the user like a write.
      if (kind === 'read' && !event.data.requires_approval) next.push({ kind: 'tool', ...base, state: 'running' })
      else if (kind === 'draft') next.push({ kind: 'draft', ...base, tool, payload: input, state: 'pending' })
      else next.push({ kind: 'confirm', ...base, tool, toolKind: kind, input, state: 'pending' })
      return next
    }
    case 'agent': {
      if (last?.kind === 'assistant' && last.streaming) next[next.length - 1] = { ...last, streaming: false }
      next.push({ kind: 'agent', agent: event.data.agent, nameAr: event.data.name.ar, nameEn: event.data.name.en })
      return next
    }
    case 'withheld': {
      if (event.data.source === 'tool') next.push({ kind: 'withheld', source: 'tool' })
      // Under the message it concerns, even when a reply has already started.
      else next.splice(next.findLastIndex(item => item.kind === 'user') + 1, 0, { kind: 'withheld', source: 'message' })
      return next
    }
    case 'tool_result': {
      const index = next.findIndex(item => item.kind === 'tool' && item.callId === event.data.call_id)
      if (index >= 0) next[index] = { ...(next[index] as Extract<AiThreadItem, { kind: 'tool' }>), state: event.data.ok ? 'ok' : 'denied' }
      return next
    }
    case 'decided': {
      const index = next.findIndex(item => (item.kind === 'confirm' || item.kind === 'draft' || item.kind === 'tool') && item.callId === event.data.call_id)
      const found = next[index]
      // A stalled read is retried with "approved": it runs again, and goes back to stalled if the server never took the retry.
      if (found?.kind === 'tool') next[index] = { ...found, state: event.data.decision === 'pending' ? 'stalled' : 'running' }
      else if (found) next[index] = { ...(found as DecidableItem), state: event.data.decision }
      return next
    }
    default:
      return next
  }
}

/**
 * One surface's open run. `enabled` is false while the surface may not fetch at all (a closed sheet): it then never
 * reloads a run, so a hidden surface keeps making no request.
 */
export function useAiRun(options: { enabled?: () => boolean } = {}) {
  const runId = ref<string | null>(null)
  // The mode of the open conversation: set by a new message, and read from the server for a run opened by link.
  const mode = ref<AiRunMode | null>(null)
  const status = ref<AiRunState>('idle')
  const items = ref<AiThreadItem[]>([])
  const limit = ref<AiLimit | null>(null)
  // When a policy refusal lifts (naive UTC ISO from Odoo/`assertRunnable`): the allowance renewal, or the month's end for the
  // spend ceiling. Null when nothing lifts it but a top-up, a signature or a key.
  const limitResetsAt = ref<string | null>(null)
  const error = ref<string | null>(null)
  const failedPrompt = ref<string | null>(null)
  // The service or the feature is switched off (503 ai_unavailable, or the same code in a streamed error): the page shows a state, not an error.
  const unavailable = ref(false)
  // The run `load()` is reading now: the surface is opening it even before the answer names it.
  const loadingRunId = ref<string | null>(null)
  const { t } = useI18n()
  const loadedMe = useNuxtData<Me | null>('me').data

  // One controller owns every request of the open conversation; leaving the page or switching conversation cancels them.
  let lifecycle = new AbortController()
  let streamController: AbortController | null = null
  let activeReader: ReadableStreamDefaultReader<Uint8Array> | null = null
  if (getCurrentScope()) onScopeDispose(() => {
    lifecycle.abort()
    void activeReader?.cancel().catch(() => {})
    activeReader = null
  })
  let busy = false
  // The code of the last refusal `post` met, for a decision to name the one the user can act on.
  let refusedCode: string | undefined
  const deciding = new Set<string>()
  let loadGeneration = 0

  // The conversation is shared, the stream is not: only the surface that started the request receives its events, so
  // the run it streams is published for the others. This surface keeps the publication its own request created, so it
  // never clears one it is only following.
  const sharedStreamingRunId = useAiStreamingRun()
  const streaming = computed(() => status.value === 'streaming')
  let publishedRunId: string | null = null

  function clearPublishedStream() {
    if (publishedRunId !== null && sharedStreamingRunId.value === publishedRunId) sharedStreamingRunId.value = null
    publishedRunId = null
  }

  watch([runId, status], ([id, state]) => {
    if (state !== 'streaming' || id === null) {
      clearPublishedStream()
      return
    }
    publishedRunId = id
    if (sharedStreamingRunId.value !== id) sharedStreamingRunId.value = id
  }, { flush: 'sync' })
  // A surface that goes away mid-stream (a sheet unmounting) must not leave its run marked as streaming elsewhere.
  if (getCurrentScope()) onScopeDispose(clearPublishedStream)

  // A run another surface is streaming is only a snapshot here, and the events that settle it never reach this surface.
  const peerStreamingRunId = computed(() => {
    const shared = sharedStreamingRunId.value
    if (shared === null || streaming.value) return null
    return shared === runId.value || shared === loadingRunId.value ? shared : null
  })
  watch(peerStreamingRunId, async (id, before) => {
    if (id !== null || before === null || streaming.value) return
    if (runId.value !== before && loadingRunId.value !== before) return
    if (options.enabled && !options.enabled()) return
    await load(before)
  })

  function fail(message: string) {
    error.value = message
    status.value = 'failed'
  }

  /** The one place that enters the unavailable state, for the 503 status and for a streamed `ai_unavailable` error. */
  function markUnavailable() {
    unavailable.value = true
    status.value = 'idle'
  }

  /** The one writer of `limit` and the instant it lifts, so a new state never keeps an old reset time. */
  function setLimit(value: AiLimit | null, resetsAt: string | null = null) {
    limit.value = value
    limitResetsAt.value = value === null ? null : resetsAt
  }

  async function refuse(response: Response, signal?: AbortSignal) {
    const body = await response.json().catch(() => null)
    if (signal?.aborted) return
    const code: string | undefined = body?.data?.code ?? body?.code
    refusedCode = code
    const details = body?.data?.details ?? body?.details
    const limitKey: string | undefined = details?.limit_key
    const refused = response.status === 403 && code === 'feature_not_included' && limitKey ? MONTHLY_LIMITS[limitKey] : code ? POLICY_REFUSALS[code] : undefined
    const runRefusal = response.status === 409 && code ? RUN_REFUSALS[code] : undefined
    if (refused) {
      setLimit(refused, typeof details?.resets_at === 'string' ? details.resets_at : null)
      status.value = 'limit_reached'
    } else if (response.status === 409 && code === 'request_context_changed') {
      // The working company changed in another tab: reload the identity (it replaces this tab's views) and say why.
      void refreshNuxtData('me')
      fail(t('errors.codes.request_context_changed'))
    } else if (response.status === 503 && code === 'ai_unavailable') {
      markUnavailable()
    } else if (runRefusal) {
      fail(t(runRefusal))
    } else {
      fail(t('errors.generic'))
    }
  }

  async function consume(body: ReadableStream<Uint8Array>, signal: AbortSignal) {
    if (signal.aborted) return
    status.value = 'streaming'
    const reader = body.getReader()
    activeReader = reader
    const decoder = new TextDecoder()
    let buffer = ''
    let finished = false
    try {
      for (;;) {
        const { value, done } = await reader.read()
        if (signal.aborted) return
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const parsed = parseSseChunk(buffer)
        buffer = parsed.rest
        for (const event of parsed.events) {
          if (signal.aborted) return
          if (event.event === 'run') runId.value = event.data.run_id
          else if (event.event === 'limit_reached') setLimit(event.data.limit)
          // The event text is never shown: only the code picks one of the fixed messages.
          else if (event.event === 'error' && event.data.code === 'ai_unavailable') markUnavailable()
          else if (event.event === 'error') {
            error.value = t(ERROR_MESSAGES[event.data.code] ?? 'errors.generic')
            status.value = 'failed'
          }
          else if (event.event === 'done') {
            finished = true
            // The `done` that follows an unavailable error must not turn the unavailable state into a failure.
            if (!unavailable.value) status.value = event.data.status === 'waiting_user' ? 'waiting_user' : event.data.status === 'waiting_tool' || event.data.status === 'running' ? 'streaming' : event.data.status
          }
          items.value = applyEvent(items.value, event)
        }
      }
      // A stream that closes without `done` never finishes the run: do not leave the UI streaming.
      if (!signal.aborted && !finished && status.value === 'streaming') fail(t('errors.generic'))
    } finally {
      if (activeReader === reader) activeReader = null
    }
  }

  /** Reports whether the server accepted the request and whether the caller aborted it. */
  async function post(url: string, body: unknown): Promise<{ accepted: boolean; aborted: boolean }> {
    busy = true
    refusedCode = undefined
    const controller = new AbortController()
    streamController = controller
    const onLifecycleAbort = () => controller.abort()
    lifecycle.signal.addEventListener('abort', onLifecycleAbort, { once: true })
    const { signal } = controller
    let accepted = false
    try {
      const response = await fetch(url, { method: 'POST', headers: { 'content-type': 'application/json', ...(forwardsApiIdentity(url) && loadedMe.value ? { [EXPECTED_COMPANY_HEADER]: String(loadedMe.value.company.id) } : {}) }, body: JSON.stringify(body), signal })
      if (signal.aborted) return { accepted: true, aborted: true }
      if (!response.ok || !response.body) {
        await refuse(response, signal)
        return { accepted: false, aborted: signal.aborted }
      }
      accepted = true
      await consume(response.body, signal)
      return { accepted: true, aborted: signal.aborted }
    } catch {
      if (signal.aborted) return { accepted: true, aborted: true }
      fail(t('errors.generic'))
      return { accepted, aborted: false }
    } finally {
      lifecycle.signal.removeEventListener('abort', onLifecycleAbort)
      if (streamController === controller) streamController = null
      if (!signal.aborted) busy = false
    }
  }

  /** Stops an in-flight response without discarding the open conversation or its history. */
  function stop() {
    if (!busy && status.value !== 'streaming') return
    streamController?.abort()
    streamController = null
    void activeReader?.cancel().catch(() => {})
    activeReader = null
    busy = false
    const last = items.value.at(-1)
    if (last?.kind === 'assistant' && last.streaming) {
      items.value = [...items.value.slice(0, -1), { ...last, streaming: false }]
    }
    status.value = 'idle'
    clearPublishedStream()
  }

  /** `setup` (opened from the AI settings, spec 2026-11-04 §6.5) or `help` (opened from the help entries, §6.13): a conversation with that free agent only. */
  async function send(message: string, context?: { page: string; id?: number | null } | null, newMode?: AiConversationMode): Promise<boolean> {
    if (busy) return false
    error.value = null
    failedPrompt.value = null
    setLimit(null)
    // A new conversation takes the mode it is started with; a continued one keeps its own.
    if (!runId.value) mode.value = newMode ?? 'assistant'
    const userItem: AiThreadItem = { kind: 'user', text: message }
    items.value = [...items.value, userItem]
    const { accepted, aborted } = await post('/api/ai/runs', { message, context: context ?? null, run_id: runId.value ?? undefined, ...(newMode ? { mode: newMode } : {}) })
    if (aborted) return true
    if (!accepted) {
      // The server never took the prompt: drop the unsent bubble so retrying never duplicates it or traps an empty thread.
      if (toRaw(items.value.at(-1)) === userItem) items.value = items.value.slice(0, -1)
      if (status.value === 'failed') failedPrompt.value = message
      return false
    }
    return status.value !== 'failed'
  }

  /**
   * `data` is only sent for a submitted draft (`{id}` of the created record); write_light results come from the server.
   * Also retries a stalled read ("approved"). Returns whether the server took the decision: only then is a card final, and only
   * a request that never reached the server puts it back to pending (an accepted decision whose stream failed stays decided).
   */
  async function decide(callId: string, decision: 'approved' | 'rejected', data?: Record<string, unknown>): Promise<boolean> {
    if (!runId.value || busy || deciding.has(callId)) return false
    deciding.add(callId)
    error.value = null
    items.value = applyEvent(items.value, { event: 'decided', data: { call_id: callId, decision } })
    try {
      const { accepted: reached, aborted } = await post(`/api/ai/runs/${encodeURIComponent(runId.value)}/resume`, { call_id: callId, decision, data })
      if (aborted) return true
      if (!reached) {
        // The server never recorded the decision: the card is answerable again; no automatic retry.
        items.value = applyEvent(items.value, { event: 'decided', data: { call_id: callId, decision: 'pending' } })
        unavailable.value = false
        setLimit(null)
        // A run refused for a state only the user can change (another company, another billing mode) is not retried: say what to do.
        const refusal = refusedCode === undefined ? undefined : RUN_REFUSALS[refusedCode]
        error.value = t(refusal ?? 'ai.errors.decide')
        status.value = 'waiting_user'
      }
      return reached
    } finally {
      deciding.delete(callId)
    }
  }

  /**
   * A run reopened by link: nothing streams to this page, so no state may wait for a stream. `waiting_tool` with a pending call
   * and `executing` ask the user (retry, or wait for the earlier request); `running` is streaming only while this page's own request is.
   */
  function loadedStatus(value: AiRunStatusValue, pending: AiRunDetail['pending']): AiRunState {
    if (value === 'executing') return 'waiting_user'
    if (value === 'waiting_tool') return pending ? 'waiting_user' : 'idle'
    if (value === 'running') return busy ? 'streaming' : 'idle'
    return value
  }

  async function load(id: string) {
    const { signal } = lifecycle
    // The newest load owns the thread: a snapshot answered after a newer one (the settle refresh) must not overwrite it.
    const generation = ++loadGeneration
    loadingRunId.value = id
    try {
      const url = `/api/ai/runs/${encodeURIComponent(id)}`
      const response = await fetch(url, { signal, headers: forwardsApiIdentity(url) && loadedMe.value ? { [EXPECTED_COMPANY_HEADER]: String(loadedMe.value.company.id) } : {} })
      if (!response.ok) return await refuse(response, signal)
      const run = AiRunDetailSchema.parse(await response.json())
      if (signal.aborted || generation !== loadGeneration) return
      runId.value = run.run_id
      mode.value = run.mode
      let rebuilt: AiThreadItem[] = []
      for (const { role, content } of run.messages) {
        if (role !== 'user') rebuilt.push({ kind: 'assistant', text: content, records: [], streaming: false })
        else {
          rebuilt.push({ kind: 'user', text: content })
          if (carriesWithheld(content)) rebuilt = applyEvent(rebuilt, { event: 'withheld', data: { source: 'message' } })
        }
      }
      // The run detail carries the call's two sentences, null when Odoo could not build them: the card then cannot be approved.
      if (run.pending) rebuilt = applyEvent(rebuilt, { event: 'tool_request', data: run.pending })
      status.value = loadedStatus(run.status, run.pending)
      // A pending read nobody is running is offered again; a claimed write belongs to an earlier request and cannot be answered.
      if (run.pending?.kind === 'read' && run.status === 'waiting_tool') rebuilt = rebuilt.map(item => item.kind === 'tool' && item.callId === run.pending!.call_id ? { ...item, state: 'stalled' } : item)
      if (run.pending?.kind === 'write_light' && run.status === 'executing') rebuilt = rebuilt.map(item => item.kind === 'confirm' && item.callId === run.pending!.call_id ? { ...item, busy: true } : item)
      items.value = rebuilt
    } catch {
      if (!signal.aborted && generation === loadGeneration) fail(t('errors.generic'))
    } finally {
      if (generation === loadGeneration) loadingRunId.value = null
    }
  }

  /** A fresh conversation: cancels whatever the open one still has in flight and forgets its thread. */
  function reset() {
    lifecycle.abort()
    lifecycle = new AbortController()
    streamController = null
    void activeReader?.cancel().catch(() => {})
    activeReader = null
    busy = false
    deciding.clear()
    // An abandoned load is stale from here on: it must not clear the run a new conversation is opening.
    loadGeneration++
    loadingRunId.value = null
    runId.value = null
    mode.value = null
    status.value = 'idle'
    items.value = []
    setLimit(null)
    error.value = null
    failedPrompt.value = null
    unavailable.value = false
  }

  return { runId, mode, status, items, limit, limitResetsAt, error, failedPrompt, unavailable, send, decide, load, stop, reset }
}
