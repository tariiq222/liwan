import { platformActorLabel } from './actors.js'
import { isAbsolute } from 'node:path'
import { z, type ZodType } from 'zod'
import { aiProviderModelsRequestSchema, aiProviderRedeliverRequestSchema, aiProviderSaveSchema, aiProviderTestRequestSchema } from '@liwan/commercial-contracts'
import { listPresets, probeProvider, readSetting, redeliverSetting, saveSetting, type AiProviderContext, type AiProviderDeps } from '../ai-provider/service.js'
import type { DeliveryTarget } from '../ai-provider/sync.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { parseKeyring } from '../shared/keyring.js'
import type { PlatformRoute } from './routes.js'

/** What the routes need beyond the database: the sealing ring and the provider file; tests add a fetcher or a resolver. */
export type AiProviderSources = AiProviderDeps & DeliveryTarget

/** The same variables and the same refusal of a relative path as `loadConfig`: a platform handler receives only its pool and input. */
export function aiProviderSourcesFromEnv(env: NodeJS.ProcessEnv = process.env): DeliveryTarget {
  const providerFilePath = env.LIWAN_AI_PLATFORM_PROVIDER_PATH || undefined
  if (providerFilePath && !isAbsolute(providerFilePath)) throw new Error('operator paths must be absolute')
  return { keyring: parseKeyring(env, { keys: 'ADMIN_SECRET_KEYS', currentId: 'ADMIN_SECRET_KEY_ID' }), providerFilePath }
}

/**
 * 409, not 502 or 503: the platform gate hides the code of every 5xx answer behind `service_unavailable`, and these refusals (a provider,
 * a secret or a file that is not available) are facts the caller must be able to read (the vendor API keeps its own statuses).
 */
async function answered(work: Promise<unknown>): Promise<{ status: 200; data: unknown }> {
  try {
    return { status: 200, data: await work }
  } catch (error) {
    if (error instanceof CommercialHttpError && error.status >= 500) throw new CommercialHttpError(error.code, 409)
    throw error
  }
}

const noInput = z.strictObject({})

export function createAiProviderRoutes(sources: () => AiProviderSources): readonly PlatformRoute[] {
  function route<I>(name: string, path: string, input: ZodType<I>, work: (context: AiProviderContext, input: I) => Promise<unknown>): PlatformRoute<I> {
    return {
      name,
      method: 'POST',
      pattern: new RegExp(`^/v1/platform/ai/provider${path}$`),
      capability: 'ai_provider.manage',
      input,
      target: () => null,
      handler: ({ pool, actor, input }) => answered(work({ ...sources(), pool, actor: platformActorLabel(actor) }, input)),
    }
  }
  return [
    route('ai_provider.get', '', noInput, ({ pool, providerFilePath }) => readSetting(pool, providerFilePath)),
    route('ai_provider.presets', '/presets', noInput, async () => listPresets()),
    route('ai_provider.save', '/save', aiProviderSaveSchema, saveSetting),
    route('ai_provider.models', '/models', aiProviderModelsRequestSchema, (context, input) => probeProvider(context, 'models', input)),
    route('ai_provider.test', '/test', aiProviderTestRequestSchema, (context, input) => probeProvider(context, 'test', input)),
    route('ai_provider.redeliver', '/redeliver', aiProviderRedeliverRequestSchema, redeliverSetting),
  ]
}

export const AI_PROVIDER_ROUTES: readonly PlatformRoute[] = createAiProviderRoutes(() => aiProviderSourcesFromEnv())
