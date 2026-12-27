import type { Pool } from 'pg'
import type { z } from 'zod'
import {
  aiProviderModelsRequestSchema, aiProviderRedeliverRequestSchema, aiProviderSaveSchema, aiProviderTestRequestSchema, type VendorCapability,
} from '@liwan/commercial-contracts'
import { actorName } from '../admin-auth/accounts.js'
import type { Config } from '../config.js'
import { listPresets, probeProvider, readSetting, redeliverSetting, saveSetting, type AiProviderContext, type AiProviderDeps } from './service.js'

type Auth = { actor: number; capabilities: VendorCapability[]; stepUpFresh: boolean; method: string }
type Input = { method: string; pathname: string; raw: string; auth: Auth; requireCapability: (auth: Auth, capability: VendorCapability) => void; fail: (status: number, code: string) => Error }
type Result = { status: number; data: unknown }

export const AI_PROVIDER_ROOT = '/v1/platform/ai-provider'

function body<T extends z.ZodType>(schema: T, raw: string, fail: Input['fail']): z.infer<T> {
  let json: unknown
  try { json = JSON.parse(raw) } catch { throw fail(422, 'invalid') }
  const parsed = schema.safeParse(json)
  if (!parsed.success) throw fail(422, 'invalid')
  return parsed.data
}

/**
 * The vendor API of the platform AI configuration (specs 2026-11-04 §6.13, 2026-11-10 §5.5): presets, the whole configuration
 * (providers, priced models, margin, routes), a model list and a connection test per saved provider, the save that writes the
 * file the shared AI service reads, and the call that writes that file again from what is stored. Returns null when the route is outside this resource. Every route needs `vendor.ai.manage`
 * (owner only by default; a passkey-confirmed capability, so a write or a call that sends a key out needs a fresh confirmation).
 */
export async function aiProviderHttp(pool: Pool, config: Config, input: Input, deps: AiProviderDeps = {}): Promise<Result | null> {
  const { method, pathname, auth, fail } = input
  const route = pathname === AI_PROVIDER_ROOT ? '' : pathname.startsWith(`${AI_PROVIDER_ROOT}/`) ? pathname.slice(AI_PROVIDER_ROOT.length + 1) : null
  if (route === null) return null
  const known: Record<string, string> = { '': 'GET,PATCH', presets: 'GET', models: 'POST', test: 'POST', redeliver: 'POST' }
  if (!(route in known) || !known[route]!.split(',').includes(method)) throw fail(404, 'not_found')
  input.requireCapability(auth, 'vendor.ai.manage')

  if (route === 'presets') return { status: 200, data: listPresets() }
  if (route === '' && method === 'GET') return { status: 200, data: await readSetting(pool, config.aiPlatformProviderPath) }

  const context: AiProviderContext = { ...deps, pool, actor: actorName({ id: auth.actor }), keyring: config.admin?.keyring, providerFilePath: config.aiPlatformProviderPath }
  if (route === '') return { status: 200, data: await saveSetting(context, body(aiProviderSaveSchema, input.raw, fail)) }
  if (route === 'redeliver') return { status: 200, data: await redeliverSetting(context, body(aiProviderRedeliverRequestSchema, input.raw, fail)) }
  if (route === 'models') return { status: 200, data: await probeProvider(context, route, body(aiProviderModelsRequestSchema, input.raw, fail)) }
  return { status: 200, data: await probeProvider(context, 'test', body(aiProviderTestRequestSchema, input.raw, fail)) }
}
