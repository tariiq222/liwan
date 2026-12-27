import { z } from 'zod'
import type { Config } from '../config.js'
import { EFFECT_KILL_GRACE_MS, openEffectChannel, type ChannelDeps } from '../shared/effect-channel.js'
import type { EntryCredentials } from './crypto.js'
import { EFFECT_TIMEOUT_MS } from './settings.js'

// The four actions of tools/shared_saas_lifecycle/demo_effect.py over the effect gate.

const PROGRESS_LINE = '{"progress":true}'
/** The closed list of demo_effect.py; any other code, and an answer that is not the request's, is `script_failed`. */
const EFFECT_CODES: ReadonlySet<string> = new Set([
  'input_invalid', 'runtime_invalid', 'runtime_busy', 'operation_unavailable', 'demo_database_invalid', 'demo_host_invalid', 'demo_expires_at_invalid',
  'demo_database_exists', 'demo_database_missing', 'demo_expired', 'demo_not_a_demo', 'demo_drop_refused_not_demo', 'demo_template_failed',
  'demo_identity_failed', 'demo_command_failed', 'demo_command_timeout', 'demo_script_failed', 'authority_lost',
])

export type CloneInput = { database: string; host: string; expiresAt: string; login: string; adminName: string; companyName: string }
export type DemoEffects = {
  clone(input: CloneInput): Promise<EntryCredentials>
  rotate(database: string): Promise<EntryCredentials>
  extend(database: string, expiresAt: string): Promise<void>
  drop(database: string): Promise<void>
}

/** Carries a code and nothing of the answer. `ended`: the gate reported an exit, so nothing of the effect can still be running. */
export class DemoEffectFailure extends Error {
  constructor(readonly code: string, readonly ended: boolean) { super(code) }
}

type Action = keyof typeof EFFECT_TIMEOUT_MS
export type DemoEffectOptions = { config: Config; signal: AbortSignal; timeoutMs?: number; killGraceMs?: number; deps?: ChannelDeps }

/** What the effect's one answer line says. */
function readAnswer(line: string): { result: unknown } | { code: string } {
  let message: unknown
  try { message = JSON.parse(line) } catch { return { code: 'script_failed' } }
  if (!message || typeof message !== 'object' || Object.keys(message).length !== 1) return { code: 'script_failed' }
  if ('result' in message) return { result: message.result }
  return { code: 'error_code' in message && typeof message.error_code === 'string' && EFFECT_CODES.has(message.error_code) ? message.error_code : 'script_failed' }
}

function runDemoEffect<T>(options: DemoEffectOptions, request: { action: Action; database: string } & Record<string, string>, answerSchema: z.ZodType<T>): Promise<T> {
  const { signal } = options
  if (signal.aborted) return Promise.reject(new DemoEffectFailure('authority_lost', true))
  const graceMs = options.killGraceMs ?? EFFECT_KILL_GRACE_MS
  return new Promise<T>((resolve, reject) => {
    let answer: ReturnType<typeof readAnswer> | undefined, stoppedBy: string | undefined, killTimer: NodeJS.Timeout | undefined
    const finish = (settle: () => void) => {
      clearTimeout(timer); clearTimeout(killTimer); signal.removeEventListener('abort', abort)
      settle()
    }
    const stop = (code: string) => {
      if (stoppedBy) return
      stoppedBy = code
      channel.stop()
      killTimer = setTimeout(() => finish(() => reject(new DemoEffectFailure(code, false))), graceMs)
    }
    const channel = openEffectChannel({
      config: options.config, effect: 'demo_effect', request, killGraceMs: options.killGraceMs, deps: options.deps,
      onFault: () => stop('effect_interrupted'),
      onLine: line => {
        if (line === PROGRESS_LINE) return
        answer = answer ? { code: 'script_failed' } : readAnswer(line)
      },
      onClose: exitCode => finish(() => {
        if (stoppedBy) return reject(new DemoEffectFailure(stoppedBy, false))
        if (exitCode === null) return reject(new DemoEffectFailure('effect_interrupted', false))
        if (answer && 'code' in answer) return reject(new DemoEffectFailure(answer.code, true))
        const parsed = answerSchema.safeParse(answer?.result)
        if (exitCode !== 0 || !parsed.success) return reject(new DemoEffectFailure('script_failed', true))
        resolve(parsed.data)
      }),
    })
    const abort = () => stop('authority_lost')
    const timer = setTimeout(() => stop('effect_timeout'), options.timeoutMs ?? EFFECT_TIMEOUT_MS[request.action])
    signal.addEventListener('abort', abort, { once: true })
  })
}

const secretText = z.string().min(1)
const credentialFields = { password: secretText, device_token: secretText }
const credentials = (answer: { login: string; password: string; device_token: string }): EntryCredentials =>
  ({ login: answer.login, password: answer.password, deviceToken: answer.device_token })

export function createDemoEffects(options: DemoEffectOptions): DemoEffects {
  return {
    clone: async ({ database, host, expiresAt, login, adminName, companyName }) => credentials(await runDemoEffect(options,
      { action: 'clone', database, host, expires_at: expiresAt, login, admin_name: adminName, company_name: companyName },
      z.strictObject({ database: z.literal(database), host: z.literal(host), expires_at: z.literal(expiresAt), login: z.literal(login), ...credentialFields }))),
    rotate: async database => credentials(await runDemoEffect(options, { action: 'rotate_credentials', database },
      z.strictObject({ database: z.literal(database), login: z.string().min(1), ...credentialFields }))),
    extend: async (database, expiresAt) => {
      await runDemoEffect(options, { action: 'extend', database, expires_at: expiresAt }, z.strictObject({ database: z.literal(database), expires_at: z.literal(expiresAt) }))
    },
    drop: async database => {
      await runDemoEffect(options, { action: 'drop', database },
        z.strictObject({ database: z.literal(database), dropped: z.literal(true), database_state: z.enum(['absent', 'dropped']) }))
    },
  }
}
