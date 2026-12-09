import { lstat, realpath, rm } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'
import type { Config } from '../config.js'
import type { AssertOwned, DeletionEffects, DropStage } from '../commercial/tenant-deletion-effects.js'
import { planDigestOf, type EffectPlan } from '../commercial/tenant-deletion-plan.js'
import { effectEnv, openEffectChannel, spawnGrouped, type ChannelDeps, type Spawner } from './effect-channel.js'
import { createTenantStorageDropRunner } from './tenant-storage-runner.js'
import { storageDropResponseSchema } from './tenant-storage.js'
import type { SharedRuntimeConfig } from './runtime-config.js'

/** Refusal codes of the drop effect that may reach the ledger by name; anything else is `script_failed`. They name a check, never a value. */
const CODE = /^[a-z][a-z0-9_]{2,63}$/
const DROP_TIMEOUT_MS = 30 * 60 * 1000
const HEARTBEAT_MS = 15_000
const OFFSITE_TIMEOUT_MS = 60 * 60 * 1000
const RELAY_TIMEOUT_MS = 15_000
const RELAY_TOKEN_MIN_BYTES = 32
const TELEPHONY_TIMEOUT_MS = 30_000
const TELEPHONY_TOKEN_MIN_BYTES = 32


/**
 * One Python effect with the permit protocol: a `{"permit": name}` line asks the control plane to re-check that it still owns the request
 * (`assertOwned`) before the effect's first change, and `{"proceed": true}` answers. The same check runs on a heartbeat; losing it stops the child.
 */
function runPermitted(input: { deps: ChannelDeps; config: Config; request: unknown; assertOwned: AssertOwned; signal: AbortSignal; timeoutMs?: number }): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    let result: Record<string, unknown> | undefined, errorCode: string | undefined, failed = false, checking = false, chain: Promise<void> = Promise.resolve()
    const fail = (code = 'script_failed') => {
      errorCode ??= code
      if (failed) return
      failed = true
      channel.stop()
    }
    const channel = openEffectChannel({ config: input.config, effect: 'tenant_drop_effect', request: input.request, deps: input.deps,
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
      input.assertOwned().catch(() => fail('deletion_authority_lost')).finally(() => { checking = false })
    }, HEARTBEAT_MS)
  })
}

/** The off-site purge needs the bucket and its keys from the operator's environment, and nothing else of it. */
function offsiteEnv(env: NodeJS.ProcessEnv): Record<string, string> {
  const out = effectEnv(env)
  for (const [name, value] of Object.entries(env)) if (value !== undefined && /^LIWAN_BACKUP_S3_/.test(name)) out[name] = value
  return out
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

/** The telephony cell agent's internal purge route needs its address and admin token (`LIWAN_TELEPHONY_AGENT_URL`, `LIWAN_TELEPHONY_ADMIN_TOKEN`).
 * Without both the step is recorded as skipped; a value that is set but malformed is a misconfiguration and fails the step. */
function telephonySettings(env: NodeJS.ProcessEnv): { url: string; token: string } | null {
  const raw = env.LIWAN_TELEPHONY_AGENT_URL, token = env.LIWAN_TELEPHONY_ADMIN_TOKEN
  if (!raw && !token) return null
  let url: URL
  try { url = new URL(raw ?? '') } catch { throw Error('telephony_settings_invalid') }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash
    || !token || /\s/.test(token) || Buffer.byteLength(token) < TELEPHONY_TOKEN_MIN_BYTES) throw Error('telephony_settings_invalid')
  return { url: url.origin + url.pathname.replace(/\/+$/, ''), token }
}

export function createDeletionEffects(config: Config, runtime: SharedRuntimeConfig, signal: AbortSignal, options: { spawnChild?: Spawner; env?: NodeJS.ProcessEnv; backupRoot?: string; heartbeatMs?: number } = {}): DeletionEffects {
  const deps: ChannelDeps = { spawnChild: options.spawnChild }
  const env = options.env ?? process.env
  const backupRoot = options.backupRoot ?? join(runtime.stateDir, 'backups')
  const storageDrop = createTenantStorageDropRunner(config, { deps })
  return {
    stage: ({ stage, plan, planDigest, dryRun, assertOwned }) => {
      if (planDigestOf(plan) !== planDigest) throw Error('plan_digest_mismatch')
      return runPermitted({ deps, config, assertOwned, signal,
        request: { action: stage satisfies DropStage, dryRun, plan: plan satisfies EffectPlan, planDigest } })
    },
    async purgeOffsite({ tenantId, settleSeconds, assertOwned }) {
      await assertOwned()
      const args = ['-B', '-m', 'deploy.backup', 'purge', '--tenant', tenantId, '--settle-seconds', String(settleSeconds)]
      if (env.LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT) args.push('--store-root', env.LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT)
      return new Promise((resolve, reject) => {
        const { child, stop } = spawnGrouped(options.spawnChild, config.python, args, { cwd: config.repositoryRoot, stdio: ['ignore', 'pipe', 'ignore'], env: offsiteEnv(env) })
        let out = '', settled = false, lost = false, checking = false
        const done = (fn: () => void) => { if (settled) return; settled = true; clearTimeout(timer); clearInterval(heartbeat); signal.removeEventListener('abort', abort); fn() }
        const abort = () => stop()
        // The purge can run long: the ownership is re-checked on a heartbeat, and the child is stopped the moment it is lost (the lease is two minutes).
        const heartbeat = setInterval(() => {
          if (checking || settled) return
          checking = true
          assertOwned().catch(() => { lost = true; stop() }).finally(() => { checking = false })
        }, options.heartbeatMs ?? HEARTBEAT_MS)
        signal.addEventListener('abort', abort, { once: true })
        const timer = setTimeout(() => stop(), OFFSITE_TIMEOUT_MS)
        child.stdout?.on('data', chunk => { if (out.length < 65536) out += String(chunk) })
        child.on('error', () => done(() => reject(Error('offsite_purge_failed'))))
        child.on('close', code => done(() => {
          if (lost) return reject(Error('deletion_lease_lost'))
          if (code === 3) return reject(Error('offsite_not_empty'))
          if (code !== 0) return reject(Error('offsite_purge_failed'))
          try { resolve({ state: 'empty', ...countsOnly(JSON.parse(out)) }) } catch { reject(Error('offsite_purge_failed')) }
        }))
      })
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
    async cleanTelephony({ tenantId, database, assertOwned }) {
      const telephony = telephonySettings(env)
      if (!telephony) return { state: 'not_configured' }
      await assertOwned()
      let reply: Response
      try {
        reply = await fetch(`${telephony.url}/internal/tenants/${encodeURIComponent(tenantId)}?database=${encodeURIComponent(database)}`, {
          method: 'DELETE',
          headers: { 'x-liwan-pbx-admin-token': telephony.token },
          redirect: 'manual',
          signal: AbortSignal.any([signal, AbortSignal.timeout(TELEPHONY_TIMEOUT_MS)]),
        })
      } catch { throw Error('telephony_purge_unreachable') }
      if (reply.status !== 200) throw Error('telephony_purge_failed')
      const body = await reply.json().catch(() => null) as Record<string, unknown> | null
      const nonNegInt = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 0
      if (!body || (body.state !== 'purged' && body.state !== 'absent')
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
      }, options.heartbeatMs ?? HEARTBEAT_MS)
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
