import { beforeEach, describe, expect, it, vi } from 'vitest'

const serviceFetch = vi.fn()
const assertUsageRecordable = vi.fn()
const retryUsage = vi.fn()
vi.mock('../upstream', () => ({ serviceFetch }))
vi.mock('../recorder', () => ({ assertUsageRecordable }))
vi.mock('../usage', () => ({ retryUsage }))

const OWNER = { tenant: 't1', user: '42' }
const PROVIDERS = [{ name: 'ollama', needs_api_key: false, needs_base_url: false }, { name: 'anthropic', needs_api_key: true, needs_base_url: false }]
const NO_KEY = { configured: false, provider: null, model: null, last4: null, updated_at: null, base_url: null }
const KEY = { configured: true, provider: 'anthropic', model: 'claude-test', last4: 'abcd', updated_at: '2026-11-05T10:00:00Z', base_url: null }

function session(policy: Record<string, unknown>, mode: 'assistant' | 'setup' | 'help' = 'assistant') {
  return { owner: OWNER, mode, tenantActive: true, tools: [{ name: 'ai_help.search_guide' }], policy: { provider_mode: 'platform', consent_signed: true, read_only: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null, output_tokens_per_run: 8000, input_tokens_per_run: 100000, ...policy } } as any
}
function serviceConfig(key: object) {
  // A body is read once: each call gets its own response.
  serviceFetch.mockImplementation(async () => new Response(JSON.stringify({ retention_days: 30, leaver_retention_days: 30, key, platform: { provider: 'ollama', model: 'm' }, providers: PROVIDERS })))
}

beforeEach(() => {
  serviceFetch.mockReset()
  assertUsageRecordable.mockReset().mockResolvedValue(false)
  retryUsage.mockReset()
  vi.stubGlobal('createError', (e: any) => Object.assign(new Error(e.data?.code ?? 'err'), e))
})

describe('the run policy sent to the AI service', () => {
  it('carries the acknowledgement and caps the output of platform runs only', async () => {
    const { runPolicy } = await import('../policy')
    // The input ceiling is the tenant's own policy and holds in both provider modes (issue #554).
    expect(runPolicy(session({}))).toEqual({ provider_mode: 'platform', consent_signed: true, max_output_tokens: 8000, max_input_tokens: 100000 })
    expect(runPolicy(session({ provider_mode: 'tenant_key' }))).toEqual({ provider_mode: 'tenant_key', consent_signed: true, max_output_tokens: null, max_input_tokens: 100000 })
    // The free agents run on the platform provider whatever the tenant's own key.
    for (const mode of ['setup', 'help'] as const) expect(runPolicy(session({ provider_mode: 'tenant_key' }, mode))).toEqual({ provider_mode: 'setup', consent_signed: true, max_output_tokens: 8000, max_input_tokens: 100000 })
  })
})

describe('assertRunnable', () => {
  it('asks nothing of the service for a signed platform or setup run', async () => {
    const { assertRunnable } = await import('../policy')
    await assertRunnable({} as any, session({}))
    await assertRunnable({} as any, session({ provider_mode: 'tenant_key' }, 'setup'))
    await assertRunnable({} as any, session({ provider_mode: 'tenant_key' }, 'help'))
    expect(serviceFetch).not.toHaveBeenCalled()
  })

  it('refuses a paid or setup run in every read-only state Odoo names, and keeps the free help agent', async () => {
    const { assertRunnable } = await import('../policy')
    for (const code of ['tenant_read_only', 'user_read_only', 'branch_read_only'] as const) {
      const readOnly = { read_only: code }
      await expect(assertRunnable({} as any, session(readOnly))).rejects.toMatchObject({ statusCode: 403, data: { code } })
      // A resume is refused the same way: the balance is not what decides it.
      await expect(assertRunnable({} as any, session(readOnly), { resuming: true })).rejects.toMatchObject({ statusCode: 403, data: { code } })
      await expect(assertRunnable({} as any, session(readOnly, 'setup'))).rejects.toMatchObject({ statusCode: 403, data: { code } })
      await assertRunnable({} as any, session(readOnly, 'help'))
      // No help tool for this caller (the agent is off or kept from their roles): the service would answer from the general
      // coordinator, so the run is refused like a paid one.
      await expect(assertRunnable({} as any, { ...session(readOnly, 'help'), tools: [] })).rejects.toMatchObject({ statusCode: 403, data: { code } })
    }
    expect(serviceFetch).not.toHaveBeenCalled()
  })

  it('refuses every mode without the signed acknowledgement, before anything is counted', async () => {
    const { assertRunnable } = await import('../policy')
    for (const [policy, mode] of [[{}, 'assistant'], [{ provider_mode: 'tenant_key' }, 'assistant'], [{}, 'setup'], [{}, 'help']] as const) {
      await expect(assertRunnable({} as any, session({ ...policy, consent_signed: false }, mode))).rejects.toMatchObject({ statusCode: 403, data: { code: 'ai_consent_required' } })
    }
    expect(serviceFetch).not.toHaveBeenCalled()
  })

  it('refuses a tenant-key policy without a key and lets a stored key run', async () => {
    const { assertRunnable } = await import('../policy')
    serviceConfig(NO_KEY)
    await expect(assertRunnable({} as any, session({ provider_mode: 'tenant_key' }))).rejects.toMatchObject({ statusCode: 409, data: { code: 'ai_tenant_key_missing' } })
    serviceConfig(KEY)
    await expect(assertRunnable({} as any, session({ provider_mode: 'tenant_key' }))).resolves.toBeUndefined()
  })
})

describe('assertRunnable and the prepaid balance', () => {
  const EMPTY = { blocked: 'ai_balance_empty', blocked_resets_at: '2026-11-15T21:00:00Z', allowance_resets_at: '2026-11-15T21:00:00Z' }
  const CEILING = { blocked: 'ai_spend_ceiling', blocked_resets_at: '2026-12-01T00:00:00Z' }

  it('lets a new run start when the policy says nothing blocks it, with or without the figures', async () => {
    const { assertRunnable } = await import('../policy')
    await assertRunnable({} as any, session({}))
    // An ordinary user's policy carries no figures at all, only the verdict.
    await assertRunnable({} as any, session({ balance_granted: null, balance_left: null, spend_this_month: null, blocked: null }))
    await assertRunnable({} as any, session({ balance_granted: 5_000_000, balance_left: 10, allowance_left: 0, blocked: null }))
  })

  it('refuses a new run from `blocked` alone, in the shape Odoo refuses with', async () => {
    const { assertRunnable } = await import('../policy')
    await expect(assertRunnable({} as any, session(EMPTY))).rejects.toMatchObject({ statusCode: 403, data: { code: 'ai_balance_empty', details: { resets_at: '2026-11-15T21:00:00Z' } } })
    await expect(assertRunnable({} as any, session({ ...EMPTY, blocked_resets_at: null }))).rejects.toMatchObject({ statusCode: 403, data: { code: 'ai_balance_empty', details: { resets_at: null } } })
    await expect(assertRunnable({} as any, session(CEILING))).rejects.toMatchObject({ statusCode: 403, data: { code: 'ai_spend_ceiling', details: { resets_at: '2026-12-01T00:00:00Z' } } })
  })

  it('never stops a resumed run, a free agent run or a tenant-key run, and consent is asked first', async () => {
    const { assertRunnable } = await import('../policy')
    await assertRunnable({} as any, session(EMPTY), { resuming: true })
    for (const mode of ['setup', 'help'] as const) await assertRunnable({} as any, session(EMPTY, mode))
    serviceConfig(KEY)
    await assertRunnable({} as any, session({ ...EMPTY, provider_mode: 'tenant_key' }))
    await expect(assertRunnable({} as any, session({ ...EMPTY, consent_signed: false }))).rejects.toMatchObject({ data: { code: 'ai_consent_required' } })
  })
})

describe('assertRunnable and the usage recorder', () => {
  const refusal = Object.assign(new Error('ai_unavailable'), { statusCode: 503, data: { code: 'ai_unavailable' } })

  it('needs a working recorder for every run and every resume, in every provider mode and agent mode', async () => {
    const { assertRunnable } = await import('../policy')
    serviceConfig(KEY)
    assertUsageRecordable.mockRejectedValue(refusal)
    for (const [policy, mode] of [[{}, 'assistant'], [{ provider_mode: 'tenant_key' }, 'assistant'], [{}, 'setup'], [{}, 'help']] as const) {
      await expect(assertRunnable({} as any, session(policy, mode))).rejects.toMatchObject({ statusCode: 503, data: { code: 'ai_unavailable' } })
    }
    await expect(assertRunnable({} as any, session({}), { resuming: true })).rejects.toMatchObject({ statusCode: 503, data: { code: 'ai_unavailable' } })
    expect(serviceFetch).not.toHaveBeenCalled()
  })

  it('asks the recorder after the user-fixable refusals, so an unsigned acknowledgement still answers 403', async () => {
    const { assertRunnable } = await import('../policy')
    assertUsageRecordable.mockRejectedValue(refusal)
    await expect(assertRunnable({} as any, session({ consent_signed: false }))).rejects.toMatchObject({ statusCode: 403, data: { code: 'ai_consent_required' } })
  })

  it('retries the rows that waited when the recorder just came back, and only then', async () => {
    const { assertRunnable } = await import('../policy')
    await assertRunnable({} as any, session({}))
    expect(retryUsage).not.toHaveBeenCalled()
    assertUsageRecordable.mockResolvedValue(true)
    await assertRunnable({} as any, session({}))
    expect(retryUsage).toHaveBeenCalledTimes(1)
  })
})
