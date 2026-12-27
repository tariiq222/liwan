import { lstat, realpath, rm } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'
import { z } from 'zod'
import type { Config } from '../config.js'
import type { AssertOwned, DeletionEffects, DropStage } from '../commercial/tenant-deletion-effects.js'
import { planDigestOf, type EffectPlan } from '../commercial/tenant-deletion-plan.js'
import { openEffectChannel, type ChannelDeps, type EffectName, type Spawner } from './effect-channel.js'
import { createTenantStorageDropRunner } from './tenant-storage-runner.js'
import { storageDropResponseSchema } from './tenant-storage.js'
import type { SharedRuntimeConfig } from './runtime-config.js'

/** Refusal codes of the drop effect that may reach the ledger by name; anything else is `script_failed`. They name a check, never a value. */
const CODE = /^[a-z][a-z0-9_]{2,63}$/
const DROP_TIMEOUT_MS = 30 * 60 * 1000
/** How often a running deletion effect proves that the request is still this worker's. */
export const DELETION_HEARTBEAT_MS = 15_000
const OFFSITE_TIMEOUT_MS = 60 * 60 * 1000
const RELAY_TIMEOUT_MS = 15_000
const RELAY_TOKEN_MIN_BYTES = 32
/** The agent call inside the gate effect has its own 30 s; this covers the permit round trip and the gate's start-up around it. */
const TELEPHONY_TIMEOUT_MS = 2 * 60 * 1000
/** The arm effect only reads and writes one small file in the gate's state directory. */
const ARM_TIMEOUT_MS = 60 * 1000

const armTimes = { armedAt: z.number().int().nonnegative(), matureAt: z.number().int().nonnegative(), expiresAt: z.number().int().nonnegative() }
/** The answers of `tenant_deletion_arm_effect`, exactly as the gate gives them: any other key or state is a protocol fault. */
const armAnswer = z.strictObject({ state: z.enum(['armed', 'already_armed']), ...armTimes })
const disarmAnswer = z.strictObject({ state: z.enum(['disarmed', 'absent']) })
const statusAnswer = z.union([z.strictObject({ state: z.literal('unarmed') }), z.strictObject({ state: z.enum(['mismatch', 'maturing', 'armed']), ...armTimes })])
/** The arm effect asks for no permit and runs with no lease: it deletes nothing. */
const noOwnership: AssertOwned = async () => {}

/**
 * One effect behind the gate, with the permit protocol: a `{"permit": name}` line asks the control plane to re-check that it still owns the request
 * (`assertOwned`) before the effect's first change, and `{"proceed": true}` answers. The same check runs on a heartbeat; losing it stops the effect
 * (the connection ends, and the gate stops the effect's process group). A deletion effect refuses with `deletion_disabled` unless the gate's own unit sets the flag.
 */
function runPermitted(input: { deps: ChannelDeps; config: Config; effect: EffectName; scope?: 'network'; request: unknown; assertOwned: AssertOwned; signal: AbortSignal; timeoutMs?: number; heartbeatMs?: number }): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    let result: Record<string, unknown> | undefined, errorCode: string | undefined, failed = false, checking = false, chain: Promise<void> = Promise.resolve()
    const fail = (code = 'script_failed') => {
      errorCode ??= code
      if (failed) return
      failed = true
      channel.stop()
    }
    const channel = openEffectChannel({ config: input.config, effect: input.effect, scope: input.scope, request: input.request, deps: input.deps,
      onFault: () => fail(),
      onLine: line => {
        chain = chain.then(async () => {
          if (failed) return
          const message = JSON.parse(line)
          if (typeof message.permit === 'string') {
            if (!/^[a-z][a-z-]{2,40}$/.test(message.permit)) throw Error('shared_protocol_invalid')
            await input.assertOwned()
            if (failed || input.signal.aborted) throw Error('deletion_authority_lost')
            channel.send({ proceed: true })
          } else if (Object.keys(message).length === 1 && Object.hasOwn(message, 'result') && result === undefined) result = message.result
          else if (Object.keys(message).length === 1 && typeof message.error_code === 'string') fail(CODE.test(message.error_code) ? message.error_code : 'script_failed')
          else throw Error('shared_protocol_invalid')
        }).catch(error => fail(error instanceof Error && CODE.test(error.message) ? error.message : 'script_failed'))
      },
      onClose: code => {
        clearTimeout(timer); clearInterval(heartbeat); input.signal.removeEventListener('abort', abort)
        void chain.then(() => {
          if (errorCode) reject(Error(errorCode))
          else if (code !== 0 || result === undefined) reject(Error('script_failed'))
          else resolve(result)
        })
      } })
    const abort = () => fail('deletion_worker_stopping')
    input.signal.addEventListener('abort', abort, { once: true })
    const timer = setTimeout(() => fail('effect_timeout'), input.timeoutMs ?? DROP_TIMEOUT_MS)
    const heartbeat = setInterval(() => {
      if (checking || failed) return
      checking = true
      input.assertOwned().catch(() => fail('deletion_lease_lost')).finally(() => { checking = false })
    }, input.heartbeatMs ?? DELETION_HEARTBEAT_MS)
  })
}

/** The TikTok relay's internal purge route needs its address and its own token (the relay's `LIWAN_TIKTOK_RELAY_TOKEN`, never the guard's token).
 * Without both the step is recorded as skipped; a value that is set but malformed is a misconfiguration and fails the step. */
function relaySettings(env: NodeJS.ProcessEnv): { url: string; token: string } | null {
  const raw = env.LIWAN_TIKTOK_RELAY_URL, token = env.LIWAN_TIKTOK_RELAY_TOKEN
  if (!raw && !token) return null
  let url: URL
  try { url = new URL(raw ?? '') } catch { throw Error('relay_settings_invalid') }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || Buffer.byteLength(token ?? '') < RELAY_TOKEN_MIN_BYTES) throw Error('relay_settings_invalid')
  return { url: url.origin + url.pathname.replace(/\/+$/, ''), token: token! }
}

export function createDeletionEffects(config: Config, runtime: SharedRuntimeConfig, signal: AbortSignal, options: { spawnChild?: Spawner; connect?: ChannelDeps['connect']; env?: NodeJS.ProcessEnv; backupRoot?: string; heartbeatMs?: number } = {}): DeletionEffects {
  const deps: ChannelDeps = { spawnChild: options.spawnChild, connect: options.connect }
  const env = options.env ?? process.env
  const backupRoot = options.backupRoot ?? join(runtime.stateDir, 'backups')
  const storageDrop = createTenantStorageDropRunner(config, { deps })
  /** One request to the gate's arm effect (local scope: the network instance only reads the ledger it writes), its answer checked against the contract. */
  const armEffect = async <T>(request: Record<string, unknown>, answer: z.ZodType<T>): Promise<T> => {
    const result = await runPermitted({ deps, config, effect: 'tenant_deletion_arm_effect', assertOwned: noOwnership, signal, heartbeatMs: options.heartbeatMs, timeoutMs: ARM_TIMEOUT_MS,
      request: { schemaVersion: 1, ...request } })
    const parsed = answer.safeParse(result)
    if (!parsed.success) throw Error('arm_answer_invalid')
    return parsed.data
  }
  return {
    stage: ({ stage, plan, planDigest, dryRun, assertOwned }) => {
      if (planDigestOf(plan) !== planDigest) throw Error('plan_digest_mismatch')
      return runPermitted({ deps, config, effect: 'tenant_drop_effect', assertOwned, signal, heartbeatMs: options.heartbeatMs,
        request: { action: stage satisfies DropStage, dryRun, plan: plan satisfies EffectPlan, planDigest } })
    },
    arm: binding => armEffect({ operation: 'arm', ...binding }, armAnswer),
    disarm: ({ tenantId, requestId }) => armEffect({ operation: 'disarm', tenantId, requestId }, disarmAnswer),
    status: binding => armEffect({ operation: 'status', ...binding }, statusAnswer),
    /** The prune key and the bucket live in the environment of the gate's network instance: this runs its effect and holds neither. */
    async purgeOffsite({ tenantId, requestId, settleSeconds, dryRun, assertOwned }) {
      const result = await runPermitted({ deps, config, effect: 'tenant_offsite_purge_effect', scope: 'network', assertOwned, signal, heartbeatMs: options.heartbeatMs, timeoutMs: OFFSITE_TIMEOUT_MS,
        request: { action: 'purge', dryRun, tenantId, requestId, settleSeconds } })
      if (dryRun) {
        if (result.state !== 'would_purge') throw Error('offsite_purge_failed')
        return { state: 'would_purge' }
      }
      if (result.state !== 'empty') throw Error('offsite_purge_failed')
      return { state: 'empty', ...countsOnly(result) }
    },
    async unbindRelay({ tenantId, assertOwned }) {
      const relay = relaySettings(env)
      if (!relay) return { state: 'not_configured' }
      await assertOwned()
      let reply: Response
      try {
        reply = await fetch(`${relay.url}/internal/tiktok/tenants/${encodeURIComponent(tenantId)}`, {
          method: 'DELETE', headers: { 'x-liwan-proxy-token': relay.token }, redirect: 'manual', signal: AbortSignal.any([signal, AbortSignal.timeout(RELAY_TIMEOUT_MS)]),
        })
      } catch { throw Error('relay_purge_unreachable') }
      if (reply.status !== 200) throw Error('relay_purge_failed')
      const { removed } = await reply.json().catch(() => ({})) as { removed?: unknown }
      if (typeof removed !== 'number' || !Number.isInteger(removed) || removed < 0) throw Error('relay_purge_failed')
      return { state: removed > 0 ? 'unbound' : 'absent' }
    },
    /** The agent address and its admin token live in the environment of the gate's network instance: this runs its effect and holds neither. The request always names the tenant's database and the deletion request, which the gate checks against its ledger entry. */
    async cleanTelephony({ tenantId, requestId, database, dryRun, assertOwned }) {
      const body = await runPermitted({ deps, config, effect: 'tenant_telephony_effect', scope: 'network', assertOwned, signal, heartbeatMs: options.heartbeatMs, timeoutMs: TELEPHONY_TIMEOUT_MS,
        request: { schemaVersion: 1, operation: 'purge', tenantId, database, requestId, dryRun } })
      if (body.state === 'not_configured') return { state: 'not_configured' }
      if (dryRun) {
        if (body.state !== 'would_purge') throw Error('telephony_purge_failed')
        return { state: 'would_purge' }
      }
      const nonNegInt = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 0
      if ((body.state !== 'purged' && body.state !== 'absent')
        || !nonNegInt(body.cell_rows_deleted) || !nonNegInt(body.queue_rows_deleted)
        || !nonNegInt(body.sessions_deleted) || !nonNegInt(body.recordings_deleted)) {
        throw Error('telephony_purge_failed')
      }
      return {
        state: body.state,
        cell_rows_deleted: body.cell_rows_deleted,
        queue_rows_deleted: body.queue_rows_deleted,
        sessions_deleted: body.sessions_deleted,
        recordings_deleted: body.recordings_deleted,
      }
    },
    async removeBackupArtifacts(items) {
      // Only `<root>/<id>` and `<root>/<id>.json` under the real backup root are removed; a link, another name or anything outside refuses the whole call.
      const root = await realpath(backupRoot).catch(() => { throw Error('artifact_root_unavailable') })
      let removed = 0
      for (const { id, path } of items) {
        if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id) || ![id, `${id}.json`].includes(basename(path)) || dirname(path) !== root) throw Error('artifact_path_invalid')
        const entry = await lstat(path).catch(() => null)
        if (!entry) continue
        if (entry.isSymbolicLink() || !(entry.isFile() || entry.isDirectory())) throw Error('artifact_path_invalid')
        await rm(path, { recursive: entry.isDirectory(), force: true }); removed++
      }
      return { removed }
    },
    async removeStorage({ tenantId, database, requestId, assertOwned }) {
      // The drain can run long: the ownership is re-checked on a heartbeat and the effect is stopped the moment it is lost, like the off-site purge.
      const owned = new AbortController()
      const abort = () => owned.abort()
      signal.addEventListener('abort', abort, { once: true })
      let lost = false, checking = false
      const heartbeat = setInterval(() => {
        if (checking) return
        checking = true
        assertOwned().catch(() => { lost = true; owned.abort() }).finally(() => { checking = false })
      }, options.heartbeatMs ?? DELETION_HEARTBEAT_MS)
      try {
        await assertOwned()
        return storageDropResponseSchema.parse(await storageDrop({ tenantId, database, requestId, signal: owned.signal }))
      } catch (error) {
        if (lost) throw Error('deletion_lease_lost')
        throw error
      } finally {
        clearInterval(heartbeat)
        signal.removeEventListener('abort', abort)
      }
    },
  }
}

/** Keeps only the numeric fields of the pipeline's report: counts, never a key name. */
function countsOnly(report: unknown): Record<string, number> {
  const out: Record<string, number> = {}
  if (report && typeof report === 'object') for (const [key, value] of Object.entries(report)) if (typeof value === 'number' && /^[a-z_]{1,40}$/.test(key)) out[key] = value
  return out
}
