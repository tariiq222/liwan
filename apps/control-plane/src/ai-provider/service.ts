import type { Pool, PoolClient } from 'pg'
import type { z } from 'zod'
import {
  AI_PROVIDER_REDELIVER_REFUSALS, aiProviderCurrentSchema, aiProviderModelsSchema, aiProviderPresetListSchema, aiProviderRedeliveredSchema,
  aiProviderSettingSchema, aiProviderTestResultSchema, type aiProviderModelsRequestSchema, type aiProviderRedeliverRequestSchema, type aiProviderSaveSchema,
  type aiProviderTestRequestSchema,
} from '@liwan/commercial-contracts'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import type { Keyring } from '../shared/keyring.js'
import { listModels, ProviderCallError, testCompletion, type Fetcher, type ProbeTarget } from './client.js'
import { checkEndpoint, EndpointError, type Resolver } from './endpoint.js'
import { guardedFetcher } from './guarded-fetch.js'
import { DeliveryError, deliverProviderFile, type Delivered, type DeliveryTarget } from './sync.js'
import { logText } from '../log-text.js'
import { findPreset, PRESETS, publicPreset, type Preset } from './presets.js'
import {
  AI_PROVIDER_SAVE_LOCK, isComplete, openKey, providerFileContent, ProviderFileLockError, readConfig, recordUsageReported, replaceProviderFile, routeRows, sealKey, settingOf, withProviderFileLock, writeConfig,
  type NewConfig, type StoredConfig, type StoredProvider,
} from './store.js'

/** Tests inject a fetcher (no network) or a resolver (the real guarded fetcher, names resolved by the test). */
export type AiProviderDeps = { fetch?: Fetcher; resolve?: Resolver }
/** Who acts and with what: `actor` is the label the audit rows and `updated_by` carry. */
export type AiProviderContext = AiProviderDeps & DeliveryTarget & { pool: Pool; actor: string }

const SUBJECT = 'platform-ai-provider'
const LAST_CHARS = 4

/** A refusal with the status and the stable code both APIs answer with. */
const fail = (status: number, code: string) => new CommercialHttpError(code, status)

/**
 * The preset and its endpoint for a request. A fixed preset refuses a different endpoint; a free one (Ollama, custom) requires
 * its own, which must be a public https endpoint (a private or plain-http one only for Ollama) and, if it names a host, must
 * not resolve to a forbidden address now (the connection checks again, so a later change of answer cannot pass).
 */
async function endpointFor(preset: Preset | undefined, given: string | undefined, resolve?: Resolver): Promise<{ preset: Preset; baseUrl: string }> {
  if (!preset) throw fail(422, 'invalid_preset')
  const policy = { allowPrivate: preset.allowsPrivate }
  try {
    if (preset.base_url) {
      if (given !== undefined && (await checkEndpoint(given, policy, resolve)) !== preset.base_url) throw fail(422, 'invalid_base_url')
      return { preset, baseUrl: preset.base_url }
    }
    if (given === undefined) throw fail(422, 'invalid_base_url')
    return { preset, baseUrl: await checkEndpoint(given, policy, resolve) }
  } catch (error) {
    if (error instanceof EndpointError) throw fail(422, error.code === 'base_url_port' ? 'invalid_base_url_port' : 'invalid_base_url')
    throw error
  }
}

/** The key a provider may use: the one the request carries, or the stored one of the same provider id when the same preset and endpoint are still chosen. */
function keyFor(preset: Preset, baseUrl: string, given: string | undefined, stored: StoredProvider | undefined, ring: Keyring | undefined): string | null {
  if (!preset.needs_api_key) {
    if (given !== undefined) throw fail(422, 'api_key_not_allowed')
    return null
  }
  if (given !== undefined) return given
  if (stored?.sealed && stored.preset === preset.id && (stored.baseUrl ?? preset.base_url) === baseUrl) {
    if (!ring) throw fail(503, 'secret_key_unavailable')
    try { return openKey(ring, stored.sealed) } catch { throw fail(503, 'secret_key_unavailable') }
  }
  return null
}

/**
 * Whether the stream is asked for token counts: the catalog's answer, unless the preset lets the vendor tick it (then the
 * request's, else the saved choice for the same preset, else the default). A request that contradicts a fixed preset is refused.
 */
function usageFor(preset: Preset, requested: boolean | undefined, stored: StoredProvider | undefined): boolean {
  if (!preset.stream_usage_editable) {
    if (requested !== undefined && requested !== preset.stream_usage) throw fail(422, 'invalid_stream_usage')
    return preset.stream_usage
  }
  return requested ?? (stored?.preset === preset.id ? stored.streamUsage : preset.stream_usage)
}

const needKeyring = (keyring: Keyring | undefined): Keyring => {
  if (!keyring) throw fail(503, 'secret_key_unavailable')
  return keyring
}

/** One audit entry of a call that sends a key to a provider or lists its models: which provider, preset and host, the model tested, and the outcome. Never the key. */
async function auditProbe(pool: Pool, actor: string, action: string, reason: string, meta: { provider: string; preset: string; baseUrl: string | undefined; model?: string }, outcome: string): Promise<void> {
  let host: string | null = null
  try { host = meta.baseUrl ? new URL(meta.baseUrl).host : null } catch { /* a malformed endpoint has no host to record */ }
  await pool.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)', [
    actor, action, SUBJECT, reason, { provider: meta.provider, preset: meta.preset, host, ...(meta.model ? { model: meta.model } : {}), outcome },
  ])
}

export const listPresets = () => aiProviderPresetListSchema.parse({ items: PRESETS.map(publicPreset), total: PRESETS.length })

export async function readSetting(pool: Pool, providerFilePath: string | undefined): Promise<unknown> {
  const stored = await readConfig(pool)
  return aiProviderCurrentSchema.parse({ setting: stored ? await settingOf(stored, providerFilePath) : null })
}

/**
 * A model list or a connection test of a saved provider, with its stored key. Each call is audited with the provider, the preset,
 * the host and the outcome.
 */
export async function probeProvider(context: AiProviderContext, route: 'models' | 'test', request: z.infer<typeof aiProviderModelsRequestSchema> | z.infer<typeof aiProviderTestRequestSchema>): Promise<unknown> {
  const { pool, actor } = context
  const action = route === 'models' ? 'ai.platform_provider.models_listed' : 'ai.platform_provider.tested'
  const reason = route === 'models' ? 'Models listed' : 'Connection tested'
  const stored = (await readConfig(pool))?.providers.find(provider => provider.id === request.provider)
  if (!stored) throw fail(422, 'unknown_provider')
  const model = (request as z.infer<typeof aiProviderTestRequestSchema>).model
  const meta = { provider: stored.id, preset: stored.preset, baseUrl: stored.baseUrl ?? findPreset(stored.preset)?.base_url ?? undefined, ...(route === 'test' ? { model } : {}) }
  let endpoint: { preset: Preset; baseUrl: string }
  try { endpoint = await endpointFor(findPreset(stored.preset), stored.baseUrl ?? undefined, context.resolve) }
  catch (error) {
    await auditProbe(pool, actor, action, reason, meta, (error as { code?: string }).code ?? 'invalid')
    throw error
  }
  const { preset, baseUrl } = endpoint
  const audited = <T>(outcome: string, result: T): Promise<T> => auditProbe(pool, actor, action, reason, { ...meta, baseUrl }, outcome).then(() => result)
  let apiKey: string | null
  try { apiKey = keyFor(preset, baseUrl, undefined, stored, context.keyring) }
  catch (error) {
    await audited((error as CommercialHttpError).code, null)
    throw error
  }
  const target: ProbeTarget = { preset, baseUrl, apiKey, streamUsage: stored.streamUsage }
  if (preset.needs_api_key && !apiKey) {
    if (route === 'models') { await audited('api_key_required', null); throw fail(422, 'api_key_required') }
    return audited('key_missing', aiProviderTestResultSchema.parse({ ok: false, code: 'key_missing' }))
  }
  const fetcher: Fetcher = context.fetch ?? guardedFetcher({ allowPrivate: preset.allowsPrivate }, { resolve: context.resolve })
  try {
    if (route === 'models') {
      const ids = await listModels(fetcher, target)
      return audited('ok', aiProviderModelsSchema.parse({ items: ids.map(id => ({ id })), total: ids.length }))
    }
    const outcome = await testCompletion(fetcher, target, model)
    await recordUsageReported(pool, { providerId: stored.id, preset: stored.preset, baseUrl: stored.baseUrl, streamUsage: stored.streamUsage, model }, outcome.usageReported)
    return audited(outcome.usageReported ? 'ok' : 'ok_without_usage', aiProviderTestResultSchema.parse({ ok: true, latency_ms: outcome.latencyMs, usage_reported: outcome.usageReported }))
  } catch (error) {
    if (!(error instanceof ProviderCallError)) throw error
    await audited(error.code, null)
    // The code is the whole answer: neither the provider's message nor the key leaves the control plane.
    if (route === 'test') return aiProviderTestResultSchema.parse({ ok: false, code: error.code })
    throw fail(error.code === 'unauthorized' || error.code === 'endpoint_refused' ? 422 : 502, error.code === 'provider_error' ? error.code : `provider_${error.code}`)
  }
}

/**
 * Deliver the stored configuration to the file again, for a file that is missing, unreadable, in an older shape or at another revision.
 * Nothing is saved: the revision, the routes and the test results stay, only the audit entry is written, for every outcome and refusal
 * (never a key). It takes the reason and the save lock (inside the delivery).
 */
export async function redeliverSetting(context: AiProviderContext, { reason }: z.infer<typeof aiProviderRedeliverRequestSchema>): Promise<unknown> {
  const { pool } = context
  const audit = (revision: number | null, outcome: string, before: string | null) => pool.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)', [
    context.actor, 'ai.platform_provider.redelivered', SUBJECT, reason, { revision, outcome, delivery_before: before },
  ])
  let delivered: Delivered
  try { delivered = await deliverProviderFile(pool, context) }
  catch (error) {
    if (error instanceof DeliveryError) {
      await audit(error.revision, error.code, error.before)
      throw fail((AI_PROVIDER_REDELIVER_REFUSALS as readonly string[]).includes(error.code) ? 409 : 503, error.code)
    }
    // Any other failure is still an outcome: the entry is written, and the failure itself is answered as it is.
    await audit(null, 'failed', null).catch(() => undefined)
    throw error
  }
  const { outcome, stored, before } = delivered
  // The file is already replaced when the entry is written: if the entry cannot be, say so, and let the next call record it (it answers `unchanged`).
  try { await audit(stored.revision, outcome, before) }
  catch (error) {
    console.error('[control-plane] the AI platform provider file was delivered (%s) but its audit entry was not written: %s', outcome, logText(error))
    throw fail(503, 'audit_unavailable')
  }
  return aiProviderRedeliveredSchema.parse({ setting: await settingOf(stored, context.providerFilePath), outcome })
}

/** The rules a configuration must meet before any row is written; each failure is a stable 422 code. */
type ProviderEndpoints = ReadonlyMap<string, Awaited<ReturnType<typeof endpointFor>>>
function validated(request: z.infer<typeof aiProviderSaveSchema>, endpoints: ProviderEndpoints, stored: StoredConfig | null, ring: Keyring | undefined): {
  providers: StoredProvider[]; keys: Map<string, string | null>; models: NewConfig['models']; keyChanges: number
} {
  const storedProviders = new Map((stored?.providers ?? []).map(provider => [provider.id, provider]))
  const providers: StoredProvider[] = []
  const keys = new Map<string, string | null>()
  let keyChanges = 0
  for (const [id, entry] of Object.entries(request.providers)) {
    const { preset, baseUrl } = endpoints.get(id)!
    const previous = storedProviders.get(id)
    const apiKey = keyFor(preset, baseUrl, entry.api_key, previous, ring)
    if (preset.needs_api_key && !apiKey) throw fail(422, 'api_key_required')
    const streamUsage = usageFor(preset, entry.stream_usage, previous)
    let sealed: Buffer | null = null
    let last4: string | null = null
    if (apiKey) {
      if (entry.api_key !== undefined) { sealed = sealKey(ring!, apiKey); last4 = apiKey.slice(-LAST_CHARS); keyChanges += 1 } else { sealed = previous!.sealed; last4 = previous!.last4 }
    }
    keys.set(id, apiKey)
    providers.push({ id, preset: preset.id, provider: preset.provider, baseUrl: preset.named ? null : (preset.base_url ?? baseUrl), streamUsage, sealed, last4 })
  }
  const byId = new Map(providers.map(provider => [provider.id, provider]))
  const storedModels = new Map((stored?.models ?? []).map(model => [model.id, model]))
  const models: NewConfig['models'] = Object.entries(request.models).map(([id, entry]) => {
    const provider = byId.get(entry.provider)
    if (!provider) throw fail(422, 'unknown_provider')
    const previous = storedModels.get(id)
    const before = previous && storedProviders.get(previous.providerId)
    // A test result holds while the model and the provider's endpoint and token-count option are the ones it was made with.
    const keepUsageReported = Boolean(previous && before && previous.providerId === entry.provider && previous.model === entry.model
      && before.preset === provider.preset && before.baseUrl === provider.baseUrl && before.streamUsage === provider.streamUsage)
    return { id, providerId: entry.provider, model: entry.model, inputPrice: entry.input_price ?? null, cachedInputPrice: entry.cached_input_price ?? null, outputPrice: entry.output_price ?? null, keepUsageReported }
  })
  const modelsById = new Map(models.map(model => [model.id, model]))
  for (const [, , modelId] of routeRows(request.routes)) if (!modelsById.has(modelId)) throw fail(422, 'unknown_model')
  // Once a default model has been delivered, a save that drops it would leave the service silently on the old file.
  if (!request.routes.default && stored && isComplete(stored)) throw fail(422, 'default_required')
  // The rule guards changes, not existing state: a route that is new, or points at another model, or at a model whose name or provider
  // endpoint changed (which resets its test result), must reach a priced model whose last test saw token counts (spec 2026-11-10 §4).
  // A route unchanged from the stored configuration is accepted as it is: a configuration carried forward from the single-provider
  // table keeps its unpriced default (its calls are not charged) until the vendor switches the default to a model that passes.
  // The one exception is a routed model that is unpriced in the stored configuration and stays as stored. A routed model that had a complete
  // price pair keeps one (it may go up, down or to zero, but never away: its calls would become free without a word), and a partial pair is
  // never accepted. The cached-input price is optional on its own, so removing it is allowed.
  const storedRoutes = new Set(routeRows(stored?.routes ?? {}).map(row => row.join('|')))
  const pair = (model: { inputPrice: string | null; outputPrice: string | null } | undefined) => (model ? Number(model.inputPrice !== null) + Number(model.outputPrice !== null) : 0)
  for (const row of routeRows(request.routes)) {
    const model = modelsById.get(row[2])!
    const storedModel = storedModels.get(row[2])
    if (pair(model) === 1) throw fail(422, 'model_price_required')
    if (storedRoutes.has(row.join('|')) && model.keepUsageReported) {
      if (pair(storedModel) === 2 && pair(model) !== 2) throw fail(422, 'model_price_required')
      if (pair(storedModel) !== 2 && pair(model) === 2 && !storedModel?.usageReported) throw fail(422, 'model_not_tested')
      continue
    }
    if (pair(model) !== 2) throw fail(422, 'model_not_priced')
    if (!model.keepUsageReported || !storedModel?.usageReported) throw fail(422, 'model_not_tested')
  }
  return { providers, keys, models, keyChanges }
}

/**
 * The save: rows, audit entry and file change in one transaction under the session-level save lock. The audit entry is written before the
 * file, and the file is the last step before COMMIT; if the commit (or anything after the rename) fails, the previous file
 * content is put back, so a failed save leaves the rows, the audit trail and the file as they were. A file lock protects the
 * rename and rollback even when that DB connection dies. Without a default model the answer says `incomplete` and the service keeps its file.
 */
export async function saveSetting(context: AiProviderContext, request: z.infer<typeof aiProviderSaveSchema>): Promise<unknown> {
  const { pool, actor, providerFilePath } = context
  const hasKey = Object.values(request.providers).some(provider => provider.api_key !== undefined)
  const ring = hasKey ? needKeyring(context.keyring) : context.keyring
  // DNS checks depend only on the request. Do not hold a checkout or save lock during resolver waits.
  const endpoints = new Map<string, Awaited<ReturnType<typeof endpointFor>>>()
  for (const [id, entry] of Object.entries(request.providers)) {
    endpoints.set(id, await endpointFor(findPreset(entry.preset), entry.base_url, context.resolve))
  }
  const client: PoolClient = await pool.connect()
  let broken = false
  let locked = false
  const filePath = isComplete(request) ? providerFilePath : undefined
  const write = async (): Promise<StoredConfig> => {
    let restoreFile: (() => Promise<void>) | undefined
    try {
      await client.query('BEGIN')
      const stored = await readConfig(client, true)
      const checked = validated(request, endpoints, stored, ring)
      const next: NewConfig = {
        revision: (stored?.revision ?? 0) + 1, marginBps: request.margin_bps, updatedBy: actor,
        providers: checked.providers, models: checked.models, routes: request.routes,
      }
      await writeConfig(client, next)
      const complete = isComplete(next)
      await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)', [
        actor, 'ai.platform_provider.saved', SUBJECT, request.reason,
        {
          revision: next.revision, margin_bps: next.marginBps, providers: next.providers.length, models: next.models.length, routes: routeRows(next.routes).length,
          key_changed: checked.keyChanges > 0, keys_changed: checked.keyChanges, delivered: Boolean(providerFilePath) && complete, complete,
        },
      ])
      const nextStored = (await readConfig(client))!
      if (filePath) {
        try { restoreFile = await replaceProviderFile(filePath, providerFileContent(nextStored, checked.keys)) } catch { throw fail(503, 'provider_file_unavailable') }
      }
      await client.query('COMMIT')
      return nextStored
    } catch (error) {
      try { await client.query('ROLLBACK') } catch { broken = true /* The connection is gone and PostgreSQL rolls back. */ }
      if (restoreFile) await restoreFile().catch(() => console.error('[control-plane] AI provider file rollback failed'))
      throw error
    }
  }
  let saved: StoredConfig
  try {
    await client.query('SELECT pg_advisory_lock($1)', [AI_PROVIDER_SAVE_LOCK])
    locked = true
    saved = await (filePath ? withProviderFileLock(filePath, write) : write())
  } catch (error) {
    if (error instanceof ProviderFileLockError) throw fail(503, 'provider_file_unavailable')
    throw error
  } finally {
    if (locked) { try { await client.query('SELECT pg_advisory_unlock($1)', [AI_PROVIDER_SAVE_LOCK]) } catch { broken = true } }  // a connection that cannot unlock is discarded: ending the session frees the lock
    client.release(broken)
  }
  return aiProviderCurrentSchema.parse({ setting: aiProviderSettingSchema.parse(await settingOf(saved, providerFilePath)) })
}
