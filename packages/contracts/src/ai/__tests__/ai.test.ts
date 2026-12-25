import { AI_USAGE_BATCH_MAX, AiPolicySchema, AiCompanyNoteListSchema, AiNoteListSchema, AiNoteSchema, AiAgentPatchSchema, AiAgentSettingsSchema, AiAuditRequestSchema, AiKeyPutSchema, AiKnowledgeRebuildSchema, AiMonitoringSchema, AiRetentionPutSchema, AiSettingsPatchSchema, AiSettingsSchema, AiTenantConfigSchema, AiDraftPayloadSchema, AiEventSchema, AiModelCallEventSchema, AiModelUsageEventSchema, AiRunListQuerySchema, AiRunListSchema, AiRunPatchSchema, AiRunDetailSchema, AiRunStatusSchema, AiStartRequestSchema, AiToolPreviewResponseSchema, AiToolsResponseSchema, AiUsageBatchResponseSchema, AiUsageProbeSchema, AiUsageRecordSchema, AiUsageRowSchema, AiUsageServiceBatchSchema, AiUsageServiceRequestSchema } from '../index'

const READ = {
  name: 'pmo.list_my_tasks', kind: 'read', description: { ar: 'مهامي', en: 'My tasks' },
  input_schema: { type: 'object', properties: {} }, route: { method: 'GET', path: '/api/v1/tasks' },
  input_map: { query: { filter: 'mine' } }, result_summary: ['items[].id'], draft_target: null, draft_model: null, requires_approval: false, platform: false,
}
const PMO_AGENT = { key: 'pmo', name: { ar: 'وكيل المشاريع', en: 'Projects agent' }, description: { ar: 'المشاريع', en: 'Projects' }, instructions: { ar: 'أنت وكيل المشاريع', en: 'You are the projects agent' }, pages: ['pmo', 'project'], memory: true }

describe('LiwanOS AI contracts', () => {
  it('parses the tools response with limits', () => {
    const parsed = AiToolsResponseSchema.parse({ items: [READ], total: 1, agents: [PMO_AGENT], limits: { tool_calls_per_run: 8, messages_monthly: null, messages_used: 2, assist_monthly: null, assist_used: 0, policy: { provider_mode: 'platform', consent_signed: false, read_only: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null, output_tokens_per_run: null, input_tokens_per_run: null } }, blocked_fields: ['wage'] })
    expect(parsed.items[0]!.route?.method).toBe('GET')
    expect(parsed.limits.messages_monthly).toBeNull()
  })

  it('carries the balance figures for a manager and only the refusal for anyone else', () => {
    const base = { provider_mode: 'platform', consent_signed: true, read_only: null, output_tokens_per_run: 8000, input_tokens_per_run: 100000 }
    const manager = { ...base, balance_granted: 5_000_000, balance_left: 1_200_000, allowance: 500_000, allowance_left: 0, allowance_resets_at: '2026-11-15T21:00:00Z', spend_ceiling: 2_000_000, spend_this_month: 300_000, blocked: null, blocked_resets_at: null }
    const other = { ...base, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: '2026-11-15T21:00:00Z', spend_ceiling: null, spend_this_month: null, blocked: 'ai_balance_empty', blocked_resets_at: '2026-11-15T21:00:00Z' }
    expect(AiPolicySchema.parse(manager).balance_left).toBe(1_200_000)
    expect(AiPolicySchema.parse(other).blocked).toBe('ai_balance_empty')
    expect(AiPolicySchema.parse({ ...other, blocked: 'ai_spend_ceiling', blocked_resets_at: '2026-12-01T00:00:00Z' }).blocked).toBe('ai_spend_ceiling')
    for (const retired of [{ tokens_monthly: null }, { tokens_used: 0 }]) expect(() => AiPolicySchema.parse({ ...manager, ...retired })).toThrow()
    for (const bad of [{ balance_left: -1 }, { blocked: 'ai_consent_required' }, { blocked: undefined }, { allowance_resets_at: 'tomorrow' }, { balance_granted: undefined }]) expect(() => AiPolicySchema.parse({ ...manager, ...bad })).toThrow()
  })

  it('names the read-only state a paid or setup run meets, and nothing else', () => {
    const policy = { provider_mode: 'platform', consent_signed: true, read_only: null, output_tokens_per_run: 8000, input_tokens_per_run: 100000, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, spend_ceiling: null, spend_this_month: null, blocked: null, blocked_resets_at: null }
    for (const code of ['tenant_read_only', 'user_read_only', 'branch_read_only'] as const) expect(AiPolicySchema.parse({ ...policy, read_only: code }).read_only).toBe(code)
    for (const bad of [{ read_only: 'forbidden' }, { read_only: false }, { read_only: undefined }]) expect(() => AiPolicySchema.parse({ ...policy, ...bad })).toThrow()
  })

  it('rejects a draft tool with a route and an unknown kind', () => {
    expect(() => AiToolsResponseSchema.parse({ items: [{ ...READ, kind: 'draft' }], total: 1, agents: [], limits: { tool_calls_per_run: null, messages_monthly: null, messages_used: 0, assist_monthly: null, assist_used: 0, policy: { provider_mode: 'platform', consent_signed: false, read_only: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null, output_tokens_per_run: null, input_tokens_per_run: null } }, blocked_fields: ['wage'] })).toThrow()
    expect(() => AiToolsResponseSchema.parse({ items: [{ ...READ, kind: 'delete' }], total: 1, agents: [], limits: { tool_calls_per_run: null, messages_monthly: null, messages_used: 0, assist_monthly: null, assist_used: 0, policy: { provider_mode: 'platform', consent_signed: false, read_only: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null, output_tokens_per_run: null, input_tokens_per_run: null } }, blocked_fields: ['wage'] })).toThrow()
  })

  it('types every SSE event by name', () => {
    expect(AiEventSchema.parse({ event: 'token', data: { text: 'م' } }).event).toBe('token')
    const request = AiEventSchema.parse({ event: 'tool_request', data: { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', agent: 'pmo', requires_approval: false, input: {}, summary_ar: 'سأقرأ', summary_en: 'I will read' } })
    expect(request.event === 'tool_request' && request.data.kind).toBe('read')
    expect(AiEventSchema.parse({ event: 'agent', data: { agent: 'hr', name: { ar: 'وكيل الموارد البشرية', en: 'HR agent' } } }).event).toBe('agent')
    expect(() => AiEventSchema.parse({ event: 'agent', data: { agent: 'Not A Key', name: { ar: 'س', en: 'x' } } })).toThrow()
    expect(() => AiEventSchema.parse({ event: 'explode', data: {} })).toThrow()
  })

  it('leaves the acknowledgement to the server and strips nothing silently (issue #556)', () => {
    // The row's own result decides the acknowledgement; the wire says neither `attested` nor `attested_at`.
    const row = { conversation_id: 'r_1', kind: 'draft', tool_name: 'pmo.draft_project', input: {}, result: 'approved', http_status: null, draft: {}, approved: {} }
    expect(AiAuditRequestSchema.parse(row).result).toBe('approved')
    expect(() => AiAuditRequestSchema.parse({ ...row, attested: true })).toThrow()
    expect(() => AiAuditRequestSchema.parse({ ...row, attested_at: '2026-11-01T00:00:00Z' })).toThrow()
    expect(() => AiAuditRequestSchema.parse({ ...row, surprise: 1 })).toThrow()
    expect(AiAuditRequestSchema.parse({ conversation_id: 'r_1', kind: 'message', tool_name: null, input: null, result: 'ok', http_status: null, draft: null, approved: null, expected_billing: 'platform' }).kind).toBe('message')
  })

  it('keeps only known draft keys and needs a name', () => {
    expect(() => AiDraftPayloadSchema.parse({ name: '' })).toThrow()
    const parsed = AiDraftPayloadSchema.parse({ name: 'بوابة', objectives: [{ goal: 'أ', metric: 'طلبات', target: '20' }], success_criteria: '20 طلبًا', charter: { rationale: 'حاجة', bogus: 1 }, bogus: 2 })
    expect(parsed).toEqual({ name: 'بوابة', objectives: [{ goal: 'أ', metric: 'طلبات', target: '20' }], success_criteria: '20 طلبًا', charter: { rationale: 'حاجة' } })
  })
  it('uses the core structured objective validation for AI drafts', () => {
    expect(AiDraftPayloadSchema.safeParse({ name: 'Portal', objectives: [{ goal: '   ' }] }).success).toBe(false)
    expect(AiDraftPayloadSchema.safeParse({ name: 'Portal', objectives: ['Ship'] }).success).toBe(false)
    expect(AiDraftPayloadSchema.parse({ name: 'Portal', objectives: [{ goal: 'Ship' }] }).objectives).toEqual([{ goal: 'Ship' }])
    expect(AiDraftPayloadSchema.parse({ name: 'Portal', charter: { objectives: ['Old'], success: 'Old', scope: 'Portal' } }).charter).toEqual({ scope: 'Portal' })
  })

  it('says where something was withheld from the assistant, and nothing of it', () => {
    for (const source of ['message', 'tool']) expect(AiEventSchema.parse({ event: 'withheld', data: { source } })).toEqual({ event: 'withheld', data: { source } })
    for (const data of [{}, { source: 'answer' }, { source: 'message', text: 'مريض' }]) expect(() => AiEventSchema.parse({ event: 'withheld', data })).toThrow()
  })

  it('accepts the executing run status but keeps the done event statuses unchanged', () => {
    expect(AiRunStatusSchema.parse({ run_id: 'r_1', status: 'executing', messages: [], pending: null, company: '1', billing: 'tenant_key' }).status).toBe('executing')
    expect(() => AiEventSchema.parse({ event: 'done', data: { status: 'executing' } })).toThrow()
    expect(AiEventSchema.parse({ event: 'done', data: { status: 'waiting_user' } }).event).toBe('done')
  })

  it('carries the two sentences of a pending call on the run detail only, null when Odoo could not build them', () => {
    const pending = { call_id: 'c_1', tool: 'pmo.update_task_state', kind: 'write_light', input: { task_id: 7, state: 'done' }, agent: 'pmo', requires_approval: true }
    const detail = { run_id: 'r_1', status: 'waiting_user', messages: [], mode: 'assistant' }
    expect(AiRunDetailSchema.parse({ ...detail, pending: { ...pending, summary_ar: 'س', summary_en: 's' } }).pending?.summary_en).toBe('s')
    expect(AiRunDetailSchema.parse({ ...detail, pending: { ...pending, summary_ar: null, summary_en: null } }).pending?.summary_ar).toBeNull()
    for (const bad of [pending, { ...pending, summary_ar: 'س' }, { ...pending, summary_ar: undefined, summary_en: undefined }]) expect(AiRunDetailSchema.safeParse({ ...detail, pending: bad }).success).toBe(false)
    // The service's own status never names a sentence.
    expect(AiRunStatusSchema.safeParse({ ...detail, mode: undefined, company: '1', billing: 'platform', pending: { ...pending, summary_ar: 'س', summary_en: 's' } }).success).toBe(false)
  })

  it('parses a tool preview as one sentence in both languages and nothing else', () => {
    expect(AiToolPreviewResponseSchema.parse({ summary: { ar: 'سأغيّر', en: 'I will change' } }).summary.en).toBe('I will change')
    for (const bad of [{}, { summary: { ar: 'س' } }, { summary: { ar: '', en: 'x' } }, { summary: { ar: 'س', en: 'x' }, extra: 1 }]) expect(AiToolPreviewResponseSchema.safeParse(bad).success).toBe(false)
  })

  it('keeps the sentences off a tool result', () => {
    expect(AiEventSchema.parse({ event: 'tool_result', data: { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: true } }).event).toBe('tool_result')
    expect(() => AiEventSchema.parse({ event: 'tool_result', data: { call_id: 'c_1', tool: 'pmo.list_my_tasks', kind: 'read', ok: true, summary_ar: 'س', summary_en: 's' } })).toThrow()
  })

  it('parses the run history list and rejects a row that breaks the contract', () => {
    const row = { run_id: 'r_1', title: 'وش مهامي؟', status: 'waiting_user', updated_at: '2026-10-16T10:00:00.123456Z', archived: false }
    expect(AiRunListSchema.parse({ items: [row, { ...row, run_id: 'r_2', title: null }], total: 2 }).items[1]!.title).toBeNull()
    for (const bad of [{ ...row, status: 'paused' }, { ...row, updated_at: 'yesterday' }, { ...row, extra: 1 }, { ...row, title: undefined }, { ...row, archived: undefined }, { ...row, archived: 'no' }]) {
      expect(() => AiRunListSchema.parse({ items: [bad], total: 1 })).toThrow()
    }
  })

  it('validates a run patch: a clean 1 to 80 character title and/or an archive flag, nothing else', () => {
    expect(AiRunPatchSchema.parse({ title: '  مشروع البوابة  ' })).toEqual({ title: 'مشروع البوابة' })
    expect(AiRunPatchSchema.parse({ archived: false })).toEqual({ archived: false })
    expect(AiRunPatchSchema.parse({ title: 'x'.repeat(80), archived: true }).archived).toBe(true)
    for (const bad of [{}, { title: '' }, { title: '   ' }, { title: 'x'.repeat(81) }, { title: 'a\nb' }, { title: 'a\u0000b' }, { title: 5 }, { archived: 'yes' }, { title: 'ok', extra: 1 }]) {
      expect(AiRunPatchSchema.safeParse(bad).success, JSON.stringify(bad)).toBe(false)
    }
  })

  it('reads the archived filter of the list query', () => {
    expect(AiRunListQuerySchema.parse({}).archived).toBeUndefined()
    expect(AiRunListQuerySchema.parse({ archived: 'true', other: '1' }).archived).toBe('true')
    expect(AiRunListQuerySchema.safeParse({ archived: 'maybe' }).success).toBe(false)
  })

  it('validates the start request shape', () => {
    expect(AiStartRequestSchema.parse({ message: ' هلا ' }).message).toBe('هلا')
    expect(AiStartRequestSchema.parse({ message: 'x', run_id: 'r_1', context: { page: 'project', id: 12 } }).context).toEqual({ page: 'project', id: 12 })
    expect(AiStartRequestSchema.parse({ message: 'x', context: { page: 'home' } }).context).toEqual({ page: 'home' })
    expect(AiStartRequestSchema.parse({ message: 'x', context: null, run_id: null }).context).toBeNull()
    for (const mode of ['setup', 'help']) expect(AiStartRequestSchema.parse({ message: 'x', mode }).mode).toBe(mode)
    expect(AiAuditRequestSchema.parse({ conversation_id: 'r_1', kind: 'help', tool_name: null, input: null, result: 'ok', http_status: null, draft: null, approved: null, expected_billing: 'setup' }).kind).toBe('help')
    for (const bad of [
      { message: 'x', mode: 'chat' }, { message: 5 }, { message: '  ' }, { message: 'x'.repeat(8001) }, { message: 'x', run_id: 7 }, { message: 'x', run_id: '' },
      { message: 'x', context: 'project' }, { message: 'x', context: { page: 3 } }, { message: 'x', context: { page: 'a/b' } },
      { message: 'x', context: { page: 'project', id: '12' } }, { message: 'x', context: { page: 'project', id: 1.5 } }, { message: 'x', context: { page: 'p', extra: 1 } },
      'text', null, [],
    ]) expect(AiStartRequestSchema.safeParse(bad).success, JSON.stringify(bad)).toBe(false)
  })
})

describe('LiwanOS AI usage contracts', () => {
  const call = { call_id: 'ab12cd34ef56ab78', turn_id: 7, kind: 'plan', capability: 'standard', billing: 'platform', provider: 'openrouter', model: 'anthropic/claude-sonnet-4.5', called_at: '2026-10-27T10:00:00Z' }
  const usage = { call_id: 'ab12cd34ef56ab78', outcome: 'ok', input_tokens: 120, output_tokens: 7, cost: 4, charge: 5 }
  // What Odoo records of a call (`recorded`), and the receipt that reports it, which also names its turn (`record`).
  const recorded = { conversation_id: 'r_1', call_id: 'ab12cd34ef56ab78', kind: 'plan', capability: 'standard', billing: 'platform', provider: 'openrouter', model: 'm', outcome: 'ok', input_tokens: 1, output_tokens: 2, cost: 3, charge: 4, called_at: '2026-10-27T10:00:00+03:00' }
  const record = { ...recorded, turn_id: 7 }

  it('parses a model_call and rejects loose ids, providers, models and offsets', () => {
    expect(AiModelCallEventSchema.parse(call).kind).toBe('plan')
    expect(['title', 'route', 'summary'].map(kind => AiModelCallEventSchema.parse({ ...call, kind }).kind)).toEqual(['title', 'route', 'summary'])
    expect(AiUsageRecordSchema.parse({ ...record, kind: 'summary' }).kind).toBe('summary')
    for (const bad of [{ call_id: 'AB12' }, { kind: 'other' }, { capability: 'fast' }, { capability: null }, { capability: undefined }, { provider: 'Open AI' }, { model: '' }, { model: 'a'.repeat(129) }, { model: 'a\nb' }, { model: 'a\u0085b' }, { model: 'a\u009fb' }, { model: 'a\u007fb' }, { called_at: '2026-10-27T10:00:00' }, { extra: 1 }]) {
      expect(() => AiModelCallEventSchema.parse({ ...call, ...bad })).toThrow()
    }
  })

  it('names the turn of every call and receipt, and keeps it out of the recorded row', () => {
    for (const turn_id of [1, 2_147_483_647]) {
      expect(AiModelCallEventSchema.parse({ ...call, turn_id }).turn_id).toBe(turn_id)
      expect(AiUsageRecordSchema.parse({ ...record, turn_id }).turn_id).toBe(turn_id)
    }
    for (const turn_id of [0, -1, 1.5, 2_147_483_648, '7', null, undefined]) {
      expect(AiModelCallEventSchema.safeParse({ ...call, turn_id }).success, String(turn_id)).toBe(false)
      expect(AiUsageRecordSchema.safeParse({ ...record, turn_id }).success, String(turn_id)).toBe(false)
    }
    expect(AiUsageRowSchema.safeParse({ ...record, id: 5, charge_paid: 0 }).success).toBe(false)
  })

  it('pairs the token counts and bounds them', () => {
    expect(AiModelUsageEventSchema.parse(usage).output_tokens).toBe(7)
    expect(AiModelUsageEventSchema.parse({ ...usage, outcome: 'aborted', input_tokens: null, output_tokens: null, cost: null, charge: null }).input_tokens).toBeNull()
    for (const bad of [{ output_tokens: null }, { input_tokens: null }, { input_tokens: -1 }, { input_tokens: 1.5 }, { output_tokens: 100_000_001 }, { outcome: 'lost' }]) {
      expect(() => AiModelUsageEventSchema.parse({ ...usage, ...bad })).toThrow()
    }
    expect(() => AiUsageRecordSchema.parse({ ...record, input_tokens: null })).toThrow()
  })

  it('requires the expected billing on a row that starts a run and refuses it on a tool row', () => {
    const start = { conversation_id: 'r_1', kind: 'message', tool_name: null, input: null, result: 'ok', http_status: null, draft: null, approved: null }
    for (const billing of ['platform', 'tenant_key', 'setup']) expect(AiAuditRequestSchema.parse({ ...start, expected_billing: billing }).expected_billing).toBe(billing)
    for (const kind of ['message', 'setup', 'help']) expect(() => AiAuditRequestSchema.parse({ ...start, kind })).toThrow()
    for (const bad of ['free', null, 1]) expect(() => AiAuditRequestSchema.parse({ ...start, expected_billing: bad })).toThrow()
    const tool = { ...start, kind: 'read', agent: 'pmo', tool_name: 'pmo.list_my_tasks', http_status: 200 }
    expect(AiAuditRequestSchema.parse(tool).expected_billing).toBeUndefined()
    expect(() => AiAuditRequestSchema.parse({ ...tool, expected_billing: 'platform' })).toThrow()
  })

  it('ties cost and charge to the token counts', () => {
    for (const good of [{ cost: 0, charge: 0 }, { cost: 7, charge: null }, { cost: null, charge: null }, { cost: 2_147_483_647, charge: 2_147_483_647 }]) {
      expect(AiModelUsageEventSchema.parse({ ...usage, ...good }).cost).toBe(good.cost)
      expect(AiUsageRecordSchema.parse({ ...record, ...good }).charge).toBe(good.charge)
    }
    for (const bad of [{ charge: 1, cost: null }, { cost: -1 }, { cost: 1.5 }, { charge: 2_147_483_648 }, { cost: undefined }, { charge: undefined }]) {
      expect(() => AiModelUsageEventSchema.parse({ ...usage, ...bad })).toThrow()
      expect(() => AiUsageRecordSchema.parse({ ...record, ...bad })).toThrow()
    }
    expect(() => AiModelUsageEventSchema.parse({ ...usage, input_tokens: null, output_tokens: null })).toThrow()
    // A usage record also knows its billing: the tenant's own key has no cost or charge, and a setup call has no charge.
    for (const bad of [{ billing: 'tenant_key', cost: 1, charge: null }, { billing: 'tenant_key', cost: null, charge: 1 }, { billing: 'setup', cost: 1, charge: 1 }]) {
      expect(() => AiUsageRecordSchema.parse({ ...record, ...bad })).toThrow()
    }
    expect(AiUsageRecordSchema.parse({ ...record, billing: 'setup', cost: 1, charge: null }).cost).toBe(1)
    expect(AiUsageRecordSchema.parse({ ...record, billing: 'tenant_key', cost: null, charge: null }).cost).toBeNull()
    expect(() => AiUsageRecordSchema.parse({ ...record, input_tokens: null, output_tokens: null })).toThrow()
    expect(AiUsageRowSchema.parse({ ...recorded, id: 5, cost: null, charge: null, charge_paid: 0 }).cost).toBeNull()
  })

  it('keeps the model events out of the browser stream', () => {
    expect(() => AiEventSchema.parse({ event: 'model_call', data: call })).toThrow()
    expect(() => AiEventSchema.parse({ event: 'model_usage', data: usage })).toThrow()
  })

  it('names the user and company of a service-reported batch once, never per row', () => {
    const batch = { user_id: 7, user_company_id: 1, items: [record] }
    expect(AiUsageServiceBatchSchema.parse(batch).user_id).toBe(7)
    for (const bad of [{ ...batch, user_id: 0 }, { ...batch, user_company_id: 1.5 }, { ...batch, items: [] }, { ...batch, extra: 1 }, { items: [record] }, { user_id: 7, items: [record] }]) {
      expect(() => AiUsageServiceBatchSchema.parse(bad)).toThrow()
    }
    expect(() => AiUsageServiceBatchSchema.parse({ ...batch, items: [{ ...record, user_id: 7 }] })).toThrow()
  })

  it('batches 1 to 64 records', () => {
    expect(AI_USAGE_BATCH_MAX).toBe(64)
    expect(AiUsageServiceBatchSchema.parse({ user_id: 7, user_company_id: 3, items: Array.from({ length: 64 }, () => record) }).items).toHaveLength(64)
    expect(() => AiUsageServiceBatchSchema.parse({ user_id: 7, user_company_id: 3, items: Array.from({ length: 65 }, () => record) })).toThrow()
    expect(() => AiUsageRecordSchema.parse({ ...record, conversation_id: '' })).toThrow()
    expect(() => AiUsageRecordSchema.parse({ ...record, conversation_id: 'x'.repeat(65) })).toThrow()
    // The provider attempt's own id is what Odoo deduplicates a re-sent batch on (issue #557).
    expect(AiUsageRecordSchema.parse(record).call_id).toBe('ab12cd34ef56ab78')
    for (const call_id of ['', 'XYZ', 'AB12CD34EF56AB78', 'ab12cd34ef56ab7', 'ab12cd34ef56ab789']) {
      expect(() => AiUsageRecordSchema.parse({ ...record, call_id }), call_id).toThrow()
    }
    expect(AiUsageRecordSchema.safeParse({ ...record, call_id: undefined }).success).toBe(false)
    // The part taken from the balance is the server's: a report never carries it.
    expect(() => AiUsageRecordSchema.parse({ ...record, charge_paid: 1 })).toThrow()
    expect(AiUsageRowSchema.parse({ ...recorded, id: 5, charge_paid: 3 }).charge_paid).toBe(3)
    expect(AiUsageBatchResponseSchema.parse({ items: [{ ...recorded, id: 5, charge_paid: 0 }], total: 1 }).total).toBe(1)
    expect(() => AiUsageRowSchema.parse({ ...recorded, id: 5 })).toThrow()
    expect(() => AiUsageRowSchema.parse({ ...recorded, id: 5, charge_paid: -1 })).toThrow()
  })

  it('accepts the recorder probe as its own request shape: empty items and nothing else', () => {
    expect(AiUsageProbeSchema.parse({ items: [] })).toEqual({ items: [] })
    expect(AiUsageServiceRequestSchema.parse({ items: [] })).toEqual({ items: [] })
    expect(AiUsageServiceRequestSchema.parse({ user_id: 7, user_company_id: 1, items: [record] }).items).toHaveLength(1)
    expect(AiUsageBatchResponseSchema.parse({ items: [], total: 0 }).total).toBe(0)
    for (const bad of [{ items: [record] }, { user_id: 7, user_company_id: 1, items: [] }, { items: [], extra: 1 }, {}]) {
      expect(() => AiUsageProbeSchema.parse(bad)).toThrow()
    }
    expect(() => AiUsageServiceRequestSchema.parse({ user_id: 7, user_company_id: 1, items: [] })).toThrow()
  })

  it('parses the AI settings with the consent text and the month usage', () => {
    const settings = {
      provider_mode: 'platform', messages_per_user_monthly: 0, input_tokens_per_run: 100000, monthly_spend_ceiling: 0, external_send: 'draft_only', knowledge_enabled: false, revision: 1,
      consent: { required_version: '2026-11-05-draft', text_ar: 'نص', text_en: 'text', text_hash: 'a'.repeat(64), signed: null },
      usage: { month: '2026-11', messages_used: 3, messages_limit: null, assist_used: 4, assist_limit: 300, output_tokens_per_run: 8000 },
    }
    expect(AiSettingsSchema.parse(settings).usage.assist_limit).toBe(300)
    // The retired token limit is gone from the usage block, not carried as a limit nobody enforces.
    expect(() => AiSettingsSchema.parse({ ...settings, usage: { ...settings.usage, tokens_limit: 2000000 } })).toThrow()
    expect(() => AiSettingsSchema.parse({ ...settings, provider_mode: 'free' })).toThrow()
    expect(() => AiSettingsPatchSchema.parse({ provider_mode: 'tenant_key', revision: 0 })).toThrow()
    expect(() => AiSettingsSchema.parse({ ...settings, knowledge_enabled: undefined })).toThrow()
    expect(AiSettingsPatchSchema.parse({ knowledge_enabled: true, revision: 1 }).knowledge_enabled).toBe(true)
    expect(AiSettingsPatchSchema.parse({ input_tokens_per_run: 0, revision: 1 }).input_tokens_per_run).toBe(0)
    expect(() => AiSettingsPatchSchema.parse({ input_tokens_per_run: -1, revision: 1 })).toThrow()
    expect(() => AiSettingsPatchSchema.parse({ input_tokens_per_run: 2_000_001, revision: 1 })).toThrow()
    expect(() => AiSettingsPatchSchema.parse({ knowledge_enabled: 'yes', revision: 1 })).toThrow()
    expect(AiSettingsPatchSchema.parse({ monthly_spend_ceiling: 500000, revision: 1 }).monthly_spend_ceiling).toBe(500000)
    for (const monthly_spend_ceiling of [-1, 1.5, 2_147_483_648, null]) expect(() => AiSettingsPatchSchema.parse({ monthly_spend_ceiling, revision: 1 })).toThrow()
    expect(() => AiSettingsSchema.parse({ ...settings, monthly_spend_ceiling: undefined })).toThrow()
    expect(AiKnowledgeRebuildSchema.parse({ queued: true }).queued).toBe(true)
    expect(() => AiKnowledgeRebuildSchema.parse({ queued: false })).toThrow()
  })

  it('keeps the tenant key write-only and the retention bounded', () => {
    const config = {
      retention_days: 30, leaver_retention_days: 30, key: { configured: true, provider: 'anthropic', model: 'claude-test', last4: 'abcd', updated_at: '2026-11-05T10:00:00Z', base_url: null },
      platform: { provider: 'ollama', model: 'm' }, providers: [{ name: 'anthropic', needs_api_key: true, needs_base_url: false }, { name: 'openai_compatible', needs_api_key: true, needs_base_url: true }],
    }
    expect(AiTenantConfigSchema.parse(config).key.last4).toBe('abcd')
    expect(AiTenantConfigSchema.parse({ ...config, platform: null }).platform).toBeNull()
    expect(() => AiTenantConfigSchema.parse({ ...config, platform: undefined })).toThrow()
    expect(() => AiTenantConfigSchema.parse({ ...config, key: { ...config.key, api_key: 'sk' } })).toThrow()
    expect(() => AiRetentionPutSchema.parse({ retention_days: 366 })).toThrow()
    expect(() => AiKeyPutSchema.parse({ provider: 'anthropic', model: 'm', api_key: '' })).toThrow()
    expect(() => AiTenantConfigSchema.parse({ ...config, providers: [{ name: 'anthropic', needs_api_key: true }] })).toThrow()
    expect(AiTenantConfigSchema.parse({ ...config, key: { ...config.key, provider: 'openai_compatible', base_url: 'https://llm.example.com/v1' } }).key.base_url).toBe('https://llm.example.com/v1')
  })

  it('takes a tenant base URL over https only, and only as an optional field', () => {
    const key = { provider: 'openai_compatible', model: 'llama-3', api_key: 'sk-x' }
    expect(AiKeyPutSchema.parse(key).base_url).toBeUndefined()
    expect(AiKeyPutSchema.parse({ ...key, base_url: 'https://llm.example.com/v1' }).base_url).toBe('https://llm.example.com/v1')
    for (const base_url of ['http://llm.example.com/v1', 'llm.example.com', '', `https://${'a'.repeat(600)}.example.com`]) {
      expect(() => AiKeyPutSchema.parse({ ...key, base_url })).toThrow()
    }
  })

  it('counts monitoring actions without any message text', () => {
    const body = {
      month: '2026-11', totals: { messages: 2, input_tokens: 30, output_tokens: 0, tool_calls: 0 },
      users: { items: [{ user: { id: 7, name: 'هدى' }, messages: 2, tokens: 30, tool_calls: 0 }], total: 1 }, tools: { items: [], total: 0 }, agents: { items: [{ agent: 'pmo', calls: 3 }], total: 1 },
    }
    expect(AiMonitoringSchema.parse(body).users.total).toBe(1)
    expect(() => AiMonitoringSchema.parse({ ...body, users: { ...body.users, items: [{ ...body.users.items[0], text: 'سؤال' }] } })).toThrow()
  })

  it('parses the agent settings and refuses an empty or widening patch', () => {
    const tool = { name: 'pmo.list_my_tasks', kind: 'read', description: { ar: 'مهامي', en: 'My tasks' }, external: false, mode: 'approval' }
    const parsed = AiAgentSettingsSchema.parse({ items: [{ key: 'pmo', name: PMO_AGENT.name, description: PMO_AGENT.description, enabled: true, read_only: false, memory: true, memory_fixed: false, role_ids: [], revision: 0, tools: [tool] }], total: 1 })
    expect(parsed.items[0]!.tools[0]!.mode).toBe('approval')
    expect(() => AiAgentPatchSchema.parse({ revision: 0 })).toThrow()
    expect(() => AiAgentPatchSchema.parse({ revision: 0, tools: { 'pmo.list_my_tasks': 'always' } })).toThrow()
    expect(() => AiAgentPatchSchema.parse({ read_only: true })).toThrow()
    expect(AiAgentPatchSchema.parse({ revision: 2, read_only: true }).read_only).toBe(true)
  })

  it('parses notes and refuses a note longer than the limit', () => {
    expect(AiNoteListSchema.parse({ items: [{ id: 1, content: 'نقاط مختصرة', created_at: '2026-11-05T10:00:00Z' }], total: 1 }).total).toBe(1)
    expect(() => AiNoteSchema.parse({ id: 1, content: 'x'.repeat(301), created_at: '2026-11-05T10:00:00Z' })).toThrow()
    expect(AiCompanyNoteListSchema.parse({ items: [{ id: 2, content: 'أسلوب رسمي', status: 'proposed', proposed_by: '42', created_at: '2026-11-05T10:00:00Z' }], total: 1 }).items[0]!.status).toBe('proposed')
  })
})
