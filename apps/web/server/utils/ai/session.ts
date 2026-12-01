import type { H3Event } from 'h3'
import { createError } from 'h3'
import { AI_HELP_AGENT, AI_SETUP_AGENT, AiToolsResponseSchema, type AiAgent, type AiConversationMode, type AiPolicy, type AiTool } from '@liwan/contracts'
import { tenantRequest } from '../tenantRequest'
import { toolCallBudget } from './executor'
import { aiTokenKey, type TokenKey } from './outbound'
import { forwardUpstream, odooJson, pinCompany, type Owner } from './upstream'

export type RunLimits = { max_steps: number; max_tool_calls: number; timeout_seconds: number }
/** `assistant` is the ordinary conversation; `setup` and `help` are the free agents' own conversations. */
export type RunMode = 'assistant' | AiConversationMode
/**
 * `tenantActive` is Odoo's lifecycle answer for the tenant (`/api/v1/me` `platform.state`): a conversation's title or archive
 * flag is only changed while it is true (`assertTenantWritable`). Whether a paid or setup run may start or resume is the run
 * policy's `read_only` (`assertRunnable`), which also names a read-only seat or branch.
 */
export type RunSession = { mode: RunMode; owner: Owner; company: string; tenantActive: boolean; tools: AiTool[]; agents: AiAgent[]; byName: Map<string, AiTool>; blockedFields: ReadonlySet<string>; tokenKey: TokenKey; limits: RunLimits; policy: AiPolicy }

const MAX_STEPS = 12
const TIMEOUT_SECONDS = 120

/**
 * The owner's tenant is the one the shared edge resolved, else the dedicated lane's database. Only a dedicated deployment
 * without a database name falls back to the company id; a shared request without a resolved tenant is refused.
 */
function ownerTenant(event: H3Event, companyId: number): string {
  const resolved = tenantRequest(event)
  if (resolved) return resolved.tenantId
  const { odooDb } = useRuntimeConfig(event)
  if (odooDb) return odooDb
  if ((process.env.LIWAN_TENANCY_MODE ?? 'dedicated') !== 'dedicated') throw createError({ statusCode: 403, data: { code: 'forbidden', message: 'tenant boundary rejected' } })
  return `company:${companyId}`
}

/** The caller as the AI service knows them (the tenant and the user id), and their current company. Any upstream denial is forwarded as is. */
export async function callerFor(event: H3Event): Promise<{ owner: Owner; company: string; tenantActive: boolean }> {
  // Odoo checks the tab's stated company on this call, then the company it answers is pinned for every later call of the
  // request (`pinCompany`): a session switched while a run executes is refused by Odoo, whether or not the browser stated one.
  const me = await odooJson(event, 'GET', '/api/v1/me')
  if (me.status !== 200) forwardUpstream(me)
  const meBody = me.body as { id: number; company: { id: number }; platform?: { state?: string } }
  const company = String(meBody.company.id)
  pinCompany(event, company)
  return {
    owner: { tenant: ownerTenant(event, meBody.company.id), user: String(meBody.id) },
    company,
    // Fail closed: a body without the platform block is not proof of an active tenant.
    tenantActive: meBody.platform?.state === 'active',
  }
}

/** The caller as the AI service knows them: the tenant and the user id. */
export async function ownerFor(event: H3Event): Promise<Owner> {
  return (await callerFor(event)).owner
}

/**
 * The mode a pending call's agent names: only a setup or help conversation runs its free agent. A platform tool
 * (`ai.search_knowledge`) shares the `ai.` prefix but belongs to no agent, so the prefix cannot decide it.
 */
export function modeForAgent(agent: string): RunMode {
  if (agent === AI_SETUP_AGENT) return 'setup'
  return agent === AI_HELP_AGENT ? 'help' : 'assistant'
}

/** The mode a conversation of the caller started in (from its first message's audit row), or null for a new one. */
export async function conversationMode(event: H3Event, runId: string): Promise<RunMode | null> {
  const answer = await odooJson(event, 'GET', `/api/v1/ai/conversations/${encodeURIComponent(runId)}/mode`)
  if (answer.status !== 200) forwardUpstream(answer)
  return (answer.body as { mode: RunMode | null }).mode
}

/** The caller's identity, tool catalog, agents and AI policy for this request only. Any upstream denial is forwarded as is. */
export async function runSession(event: H3Event, mode: RunMode = 'assistant'): Promise<RunSession> {
  const { owner, company, tenantActive } = await callerFor(event)
  // A setup or help conversation gets that free agent's catalog only; an ordinary one never gets it (Odoo decides both).
  const tools = await odooJson(event, 'GET', '/api/v1/ai/tools', mode === 'assistant' ? undefined : { query: { mode } })
  if (tools.status !== 200) forwardUpstream(tools)
  const parsed = AiToolsResponseSchema.parse(tools.body)
  return {
    mode,
    owner,
    company,
    tenantActive,
    tools: parsed.items,
    agents: parsed.agents,
    byName: new Map(parsed.items.map(tool => [tool.name, tool])),
    blockedFields: new Set(parsed.blocked_fields),
    tokenKey: aiTokenKey(event, owner),
    limits: { max_steps: MAX_STEPS, max_tool_calls: toolCallBudget(parsed.limits.tool_calls_per_run), timeout_seconds: TIMEOUT_SECONDS },
    policy: parsed.limits.policy,
  }
}
