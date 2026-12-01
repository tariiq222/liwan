import type { H3Event } from 'h3'
import { createError } from 'h3'
import { AiTenantConfigSchema, type AiPolicy } from '@liwan/contracts'
import type { RunSession } from './session'
import { assertUsageRecordable } from './recorder'
import { retryUsage } from './usage'
import { serviceFetch } from './upstream'

/** What the AI service enforces on one request: whose provider runs it, whether the tenant signed the AI acknowledgement, the output cap, the input ceiling. */
export type ServicePolicy = {
  provider_mode: 'platform' | 'tenant_key' | 'setup'; consent_signed: boolean; max_output_tokens: number | null
  /** The tenant's own ceiling on the input tokens of the request (issue #554); null means no ceiling. */
  max_input_tokens: number | null
}

/** Whose provider runs the request: a setup or help conversation always runs on the platform provider, paid by the assistance budget. */
function providerMode(session: RunSession): ServicePolicy['provider_mode'] {
  return session.mode === 'assistant' ? session.policy.provider_mode : 'setup'
}

export function runPolicy(session: RunSession): ServicePolicy {
  const { consent_signed, output_tokens_per_run, input_tokens_per_run } = session.policy
  const provider_mode = providerMode(session)
  // The output cap protects the platform's provider account; a tenant on its own key pays its own provider. The input
  // ceiling is the tenant's own policy (issue #554) and holds in both provider modes: the prompt costs whoever pays.
  return { provider_mode, consent_signed, max_output_tokens: provider_mode === 'tenant_key' ? null : output_tokens_per_run, max_input_tokens: input_tokens_per_run }
}

/**
 * A new run on the vendor's provider is refused when Odoo says it is `blocked` in the policy (the free allowance and the balance
 * are used up, or the monthly spend ceiling is reached; Odoo decides the order, see `_liwan_ai_blocked`). The refusal is the one
 * Odoo's own pre-run check raises: 403, `{ code, message, details: { resets_at } }`. The figures behind it are not in the policy
 * of an ordinary user, so this reads only `blocked`.
 */
function assertBalance(policy: AiPolicy): void {
  if (policy.blocked === null) return
  const message = policy.blocked === 'ai_spend_ceiling' ? 'the monthly spend ceiling of the assistant is reached' : 'the assistant balance is used up'
  throw createError({ statusCode: 403, data: { code: policy.blocked, message, details: { resets_at: policy.blocked_resets_at } } })
}

/**
 * Refuses a change the caller would persist in the AI service (a conversation's title or archive flag, an own note's deletion) while Odoo says the
 * tenant may not act outward: 403 `tenant_read_only`, as Odoo answers a write of a read-only tenant.
 */
export function assertTenantWritable(session: Pick<RunSession, 'tenantActive'>): void {
  if (!session.tenantActive) throw createError({ statusCode: 403, data: { code: 'tenant_read_only', message: 'this tenant is read-only' } })
}

/**
 * Refuses a request the service would refuse, before the message is counted or a write is claimed: a paid assistant run or
 * a setup run, started or resumed, while Odoo's policy names a read-only state (403 with its code, `tenant_read_only`,
 * `user_read_only` or `branch_read_only`, as `liwan.ai.audit` refuses the row that starts either; the catalog stays readable
 * and the free help agent keeps running while it is available to the caller), any request of a tenant
 * that has not signed the current AI acknowledgement (403 `ai_consent_required`, whatever the provider, spec 2026-11-04 §6.8),
 * a new run of the paid assistant with no balance left (`assertBalance`), or a tenant-key policy without a key (409
 * `ai_tenant_key_missing`). Every run and resume also needs a working usage recorder (503 `ai_unavailable`, `assertUsageRecordable`),
 * in every mode and on every provider, so no run starts whose usage cannot be recorded. The service checks the first and last again; this only keeps a refused request from spending the
 * user's quota or running a tool. A run in progress (`resuming`) is never stopped by the balance: it may overdraw it.
 */
export async function assertRunnable(event: H3Event, session: RunSession, { resuming = false } = {}): Promise<void> {
  // The help run is free only while the help agent has a tool for this caller: with none (the agent is off, kept from
  // their roles, or its tool is off) the service would answer from the general coordinator, which is no free help run.
  const freeHelp = session.mode === 'help' && session.tools.length > 0
  const readOnly = session.policy.read_only
  if (!freeHelp && readOnly) throw createError({ statusCode: 403, data: { code: readOnly, message: 'this run is refused while you may only read' } })
  if (!session.policy.consent_signed) {
    throw createError({ statusCode: 403, data: { code: 'ai_consent_required', message: 'the organization has not signed the AI acknowledgement' } })
  }
  if (providerMode(session) === 'platform' && !resuming) assertBalance(session.policy)
  if (await assertUsageRecordable(event)) void retryUsage(event)
  if (providerMode(session) !== 'tenant_key') return
  const response = await serviceFetch(event, 'GET', '/v1/tenant/config', session.owner)
  if (!response.ok) throw createError({ statusCode: 502, data: { code: 'ai_upstream', message: `AI service status ${response.status}` } })
  const config = AiTenantConfigSchema.parse(await response.json())
  if (!config.key.configured) {
    throw createError({ statusCode: 409, data: { code: 'ai_tenant_key_missing', message: 'the organization has not set its AI provider key' } })
  }
}
