import { afterEach, describe, expect, it, vi } from 'vitest'
import { EventEmitter } from 'node:events'
import { readFileSync } from 'node:fs'
import { PassThrough } from 'node:stream'
import { fileURLToPath } from 'node:url'
import { EFFECT_NAMES } from '../shared/effect-channel.js'
import { createDeletionEffects } from '../shared/tenant-deletion-effects-runner.js'

const config = { installationId: 'del-gate', python: 'python3', repositoryRoot: '/repo' } as any
const runtime = { stateDir: '/tmp/liwan-del-gate-test' } as any
const root = (path: string) => fileURLToPath(new URL(`../../../../${path}`, import.meta.url))
const refused = (p: Promise<unknown>) => p.then(() => null, (e: any) => ({ code: e.code ?? e.message }))
const REQUEST_ID = '6f1c2a54-0b3e-4d0a-9c53-1f7a0e8b2d41'
const COUNTS = { cell_rows_deleted: 6, queue_rows_deleted: 3, sessions_deleted: 2, recordings_deleted: 1 }

type Script = (request: any, write: (line: unknown) => void, nextLine: () => Promise<string>) => Promise<void>

/** The effect gate as the runner sees it: the first line names the effect, the second is the request, and the script answers like the Python effect. */
function fakeGate(script: Script) {
  const seen: { command?: string; args?: string[]; env?: Record<string, string | undefined>; effect?: string; request?: any; killed: number } = { killed: 0 }
  const spawnChild = ((command: string, args: string[], options: { env?: Record<string, string | undefined> }) => {
    seen.command = command; seen.args = args; seen.env = options.env
    const stdin = new PassThrough(), stdout = new PassThrough(), emitter = new EventEmitter()
    const proc: any = Object.assign(emitter, { stdin, stdout, kill: () => { seen.killed++; setImmediate(() => emitter.emit('close', 143)); return true } })
    const lines: string[] = []; let waiting: ((l: string) => void) | undefined; let buffer = ''
    stdin.on('data', chunk => { buffer += String(chunk); let i; while ((i = buffer.indexOf('\n')) >= 0) { const l = buffer.slice(0, i); buffer = buffer.slice(i + 1); if (waiting) { const w = waiting; waiting = undefined; w(l) } else lines.push(l) } })
    const nextLine = () => new Promise<string>(resolve => { const l = lines.shift(); if (l !== undefined) resolve(l); else waiting = resolve })
    void (async () => {
      seen.effect = JSON.parse(await nextLine()).effect
      seen.request = JSON.parse(await nextLine())
      await script(seen.request, line => stdout.write(JSON.stringify(line) + '\n'), nextLine)
      stdout.write(JSON.stringify({ exit: 0 }) + '\n'); emitter.emit('close', 0)
    })()
    return proc
  }) as any
  return { seen, spawnChild }
}

/** An effect that asks for its permit, gets `proceed`, and answers. */
const permitted = (permit: string, answer: unknown): Script => async (_request, write, nextLine) => {
  write({ permit })
  if (JSON.parse(await nextLine()).proceed !== true) throw new Error('no proceed')
  write(typeof answer === 'object' && answer !== null && 'error_code' in answer ? answer : { result: answer })
}

const effectsOf = (gate: ReturnType<typeof fakeGate>, extra: { heartbeatMs?: number; env?: NodeJS.ProcessEnv } = {}) =>
  createDeletionEffects(config, runtime, new AbortController().signal, { spawnChild: gate.spawnChild, ...extra })

afterEach(() => { vi.unstubAllEnvs() })

describe('the off-site purge runs only as an effect of the gate', () => {
  const input = (assertOwned: () => Promise<void>) => ({ tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 60, dryRun: false, assertOwned })
  const report = { state: 'empty', first_pass_deleted: 2, second_pass_deleted: 0, delete_errors: 0, remaining: 0 }

  it('asks the gate for its effect, not the backup command, and keeps the evidence shape', async () => {
    const gate = fakeGate(permitted('purge-offsite', { ...report, tenant: 'tenant_a', status: 'purged' }))
    let owned = 0
    expect(await effectsOf(gate).purgeOffsite(input(async () => { owned++ }))).toEqual(report)
    expect(gate.seen.effect).toBe('tenant_offsite_purge_effect')
    expect(gate.seen.request).toEqual({ action: 'purge', dryRun: false, tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 60 })
    expect(gate.seen.args).toEqual(['-E', '-s', '-B', '-m', 'tools.shared_saas_lifecycle.effect_gate', '--scope', 'network'])
    expect(owned).toBe(1)
  })

  it('passes the gate and effect refusals through by code, and anything else is script_failed', async () => {
    for (const code of ['deletion_disabled', 'deletion_unarmed', 'deletion_arm_maturing', 'deletion_binding_mismatch', 'offsite_not_empty', 'offsite_purge_failed', 'authority_lost']) {
      const gate = fakeGate(async (_r, write) => { write({ error_code: code }) })
      expect(await refused(effectsOf(gate).purgeOffsite(input(async () => {})))).toEqual({ code })
    }
    const odd = fakeGate(async (_r, write) => { write({ error_code: 'Has A Space' }) })
    expect(await refused(effectsOf(odd).purgeOffsite(input(async () => {})))).toEqual({ code: 'script_failed' })
    const wrong = fakeGate(permitted('purge-offsite', { state: 'would_purge' }))
    expect(await refused(effectsOf(wrong).purgeOffsite(input(async () => {})))).toEqual({ code: 'offsite_purge_failed' })
  })

  it('is stopped when the ownership is lost while the purge runs', async () => {
    const gate = fakeGate(async (_r, write, nextLine) => { write({ permit: 'purge-offsite' }); await nextLine(); await new Promise(() => {}) })
    let checks = 0
    const lost = await refused(effectsOf(gate, { heartbeatMs: 20 }).purgeOffsite(input(async () => { checks++; if (checks > 2) throw new Error('lease') })))
    expect(lost).toEqual({ code: 'deletion_lease_lost' })
    expect(checks).toBeGreaterThan(2)
    expect(gate.seen.killed).toBeGreaterThan(0)
  })

  it('never reaches the gate when the permit is refused', async () => {
    let proceeded = false
    const gate = fakeGate(async (_r, write, nextLine) => { write({ permit: 'purge-offsite' }); proceeded = JSON.parse(await nextLine()).proceed === true })
    const denied = await refused(effectsOf(gate).purgeOffsite(input(async () => { throw new Error('deletion_lease_lost') })))
    expect(denied).toEqual({ code: 'deletion_lease_lost' })
    expect(proceeded).toBe(false)
  })
})

describe('the telephony purge runs only as an effect of the gate', () => {
  const input = (assertOwned: () => Promise<void> = async () => {}) => ({ tenantId: 'acme', requestId: REQUEST_ID, database: 'liwan_acme', dryRun: false, assertOwned })
  const purged = { state: 'purged', ...COUNTS }

  it('always names the tenant database and the deletion request in the request and maps the evidence', async () => {
    const gate = fakeGate(permitted('purge-telephony', purged))
    let owned = 0
    expect(await effectsOf(gate).cleanTelephony(input(async () => { owned++ }))).toEqual(purged)
    expect(gate.seen.effect).toBe('tenant_telephony_effect')
    expect(gate.seen.request).toEqual({ schemaVersion: 1, operation: 'purge', tenantId: 'acme', database: 'liwan_acme', dryRun: false, requestId: REQUEST_ID })
    expect(owned).toBe(1)
    const absent = fakeGate(permitted('purge-telephony', { state: 'absent', cell_rows_deleted: 0, queue_rows_deleted: 0, sessions_deleted: 0, recordings_deleted: 0 }))
    expect(await effectsOf(absent).cleanTelephony(input())).toMatchObject({ state: 'absent' })
  })

  it('reports not_configured when the gate has no agent settings, without asking for a permit', async () => {
    const gate = fakeGate(async (_r, write) => { write({ result: { state: 'not_configured' } }) })
    let owned = 0
    expect(await effectsOf(gate).cleanTelephony(input(async () => { owned++ }))).toEqual({ state: 'not_configured' })
    expect(owned).toBe(0)
  })

  it('fails closed on a malformed answer', async () => {
    for (const answer of [{ state: 'gone', ...COUNTS }, { state: 'purged', ...COUNTS, cell_rows_deleted: 'bad' }, { state: 'purged', ...COUNTS, sessions_deleted: -1 },
      { state: 'purged', cell_rows_deleted: 1 }, { state: 'would_purge' }]) {
      expect(await refused(effectsOf(fakeGate(permitted('purge-telephony', answer))).cleanTelephony(input())), JSON.stringify(answer)).toEqual({ code: 'telephony_purge_failed' })
    }
  })

  it('passes the gate and effect refusals through by code', async () => {
    for (const code of ['deletion_disabled', 'deletion_unarmed', 'deletion_arm_maturing', 'deletion_binding_mismatch', 'telephony_settings_invalid', 'telephony_purge_unreachable', 'telephony_purge_failed']) {
      const gate = fakeGate(async (_r, write) => { write({ error_code: code }) })
      expect(await refused(effectsOf(gate).cleanTelephony(input()))).toEqual({ code })
    }
  })

  it('is stopped when the ownership is lost, and sends nothing when it is lost at the permit', async () => {
    const hanging = fakeGate(async (_r, write, nextLine) => { write({ permit: 'purge-telephony' }); await nextLine(); await new Promise(() => {}) })
    let checks = 0
    expect(await refused(effectsOf(hanging, { heartbeatMs: 20 }).cleanTelephony(input(async () => { checks++; if (checks > 2) throw new Error('lease') })))).toEqual({ code: 'deletion_lease_lost' })
    expect(hanging.seen.killed).toBeGreaterThan(0)
    let proceeded = false
    const gate = fakeGate(async (_r, write, nextLine) => { write({ permit: 'purge-telephony' }); proceeded = JSON.parse(await nextLine()).proceed === true })
    expect(await refused(effectsOf(gate).cleanTelephony(input(async () => { throw new Error('deletion_lease_lost') })))).toEqual({ code: 'deletion_lease_lost' })
    expect(proceeded).toBe(false)
  })
})

describe('a dry run of the two purges, for the checks before the commit', () => {
  const noOwner = async () => { throw new Error('a dry run asks for no ownership') }

  it('asks the gate for a dry run of the off-site purge without a permit and answers would_purge', async () => {
    const gate = fakeGate(async (_r, write) => { write({ result: { state: 'would_purge' } }) })
    expect(await effectsOf(gate).purgeOffsite({ tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 60, dryRun: true, assertOwned: noOwner })).toEqual({ state: 'would_purge' })
    expect(gate.seen.effect).toBe('tenant_offsite_purge_effect')
    expect(gate.seen.request).toEqual({ action: 'purge', dryRun: true, tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 60 })
  })

  it('asks the gate for a dry run of the telephony purge and passes through would_purge and not_configured', async () => {
    for (const state of ['would_purge', 'not_configured']) {
      const gate = fakeGate(async (_r, write) => { write({ result: { state } }) })
      expect(await effectsOf(gate).cleanTelephony({ tenantId: 'acme', requestId: REQUEST_ID, database: 'liwan_acme', dryRun: true, assertOwned: noOwner })).toEqual({ state })
      expect(gate.seen.effect).toBe('tenant_telephony_effect')
      expect(gate.seen.request).toMatchObject({ schemaVersion: 1, operation: 'purge', tenantId: 'acme', requestId: REQUEST_ID, database: 'liwan_acme', dryRun: true })
    }
  })

  it('refuses an answer a dry run never gives, so a real purge result cannot pass for a check', async () => {
    const off = fakeGate(async (_r, write) => { write({ result: { state: 'empty' } }) })
    expect(await refused(effectsOf(off).purgeOffsite({ tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 60, dryRun: true, assertOwned: noOwner }))).toEqual({ code: 'offsite_purge_failed' })
    const tel = fakeGate(async (_r, write) => { write({ result: { state: 'purged', ...COUNTS } }) })
    expect(await refused(effectsOf(tel).cleanTelephony({ tenantId: 'acme', requestId: REQUEST_ID, database: 'liwan_acme', dryRun: true, assertOwned: noOwner }))).toEqual({ code: 'telephony_purge_failed' })
  })

  it('carries the gate refusals of a dry run as they are: a refused scope, a missing prune key, a gate holding the secrets', async () => {
    for (const code of ['effect_scope_refused', 'offsite_purge_failed', 'network_secrets_present']) {
      const gate = fakeGate(async (_r, write) => { write({ error_code: code }) })
      expect(await refused(effectsOf(gate).purgeOffsite({ tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 60, dryRun: true, assertOwned: noOwner })), code).toEqual({ code })
    }
  })
})

describe('the deletion ledger of the gate: arm, disarm and status', () => {
  const binding = { tenantId: 'acme', requestId: REQUEST_ID, controlTenantId: '0d9b5c7e-3a41-4f6e-8a52-7c1e9b3d6f08', database: 'liwan_acme', offsitePrefix: 'acme' }
  const times = { armedAt: 1_800_000_000, matureAt: 1_800_259_200, expiresAt: 1_801_468_800 }

  it('arms with exactly the contract keys, in the local scope, with no permit', async () => {
    const gate = fakeGate(async (_r, write) => { write({ result: { state: 'armed', ...times } }) })
    expect(await effectsOf(gate).arm(binding)).toEqual({ state: 'armed', ...times })
    expect(gate.seen.effect).toBe('tenant_deletion_arm_effect')
    expect(gate.seen.request).toEqual({ schemaVersion: 1, operation: 'arm', ...binding })
    expect(gate.seen.request).not.toHaveProperty('config')
    expect(gate.seen.args?.slice(-2)).toEqual(['--scope', 'local'])
    const again = fakeGate(async (_r, write) => { write({ result: { state: 'already_armed', ...times } }) })
    expect(await effectsOf(again).arm(binding)).toEqual({ state: 'already_armed', ...times })
  })

  it('asks for the status with the arm keys and maps every state, times only on a live entry', async () => {
    for (const answer of [{ state: 'unarmed' }, { state: 'mismatch', ...times }, { state: 'maturing', ...times }, { state: 'armed', ...times }]) {
      const gate = fakeGate(async (_r, write) => { write({ result: answer }) })
      expect(await effectsOf(gate).status(binding)).toEqual(answer)
      expect(gate.seen.request).toEqual({ schemaVersion: 1, operation: 'status', ...binding })
    }
  })

  it('disarms with the tenant and the request only', async () => {
    for (const state of ['disarmed', 'absent']) {
      const gate = fakeGate(async (_r, write) => { write({ result: { state } }) })
      expect(await effectsOf(gate).disarm({ tenantId: 'acme', requestId: REQUEST_ID })).toEqual({ state })
      expect(gate.seen.request).toEqual({ schemaVersion: 1, operation: 'disarm', tenantId: 'acme', requestId: REQUEST_ID })
    }
  })

  it('refuses an answer the contract does not give: an unknown state, a missing or extra key, a time that is not a number', async () => {
    const bad = [{ state: 'ready', ...times }, { state: 'armed', armedAt: times.armedAt }, { state: 'armed', ...times, extra: 1 }, { state: 'armed', ...times, matureAt: '1' }, { state: 'unarmed', ...times }, {}]
    for (const answer of bad) {
      expect(await refused(effectsOf(fakeGate(async (_r, write) => { write({ result: answer }) })).status(binding)), JSON.stringify(answer)).toEqual({ code: 'arm_answer_invalid' })
    }
    expect(await refused(effectsOf(fakeGate(async (_r, write) => { write({ result: { state: 'maybe' } }) })).arm(binding))).toEqual({ code: 'arm_answer_invalid' })
    expect(await refused(effectsOf(fakeGate(async (_r, write) => { write({ result: { state: 'gone' } }) })).disarm({ tenantId: 'acme', requestId: REQUEST_ID }))).toEqual({ code: 'arm_answer_invalid' })
  })

  it('passes the gate refusals through by code', async () => {
    for (const code of ['deletion_arm_limit', 'deletion_arm_settings_invalid', 'runtime_untrusted', 'request_invalid', 'effect_scope_refused']) {
      const gate = fakeGate(async (_r, write) => { write({ error_code: code }) })
      expect(await refused(effectsOf(gate).arm(binding)), code).toEqual({ code })
    }
  })

  it('goes to the main socket of the gate, never to the network instance that only reads the ledger', async () => {
    const socketConfig = { ...config, effectSocket: '/run/liwan-effect.sock', effectNetworkSocket: '/run/liwan-effect-network.sock' }
    for (const [answer, call] of [[{ state: 'armed', ...times }, (e: any) => e.arm(binding)], [{ state: 'unarmed' }, (e: any) => e.status(binding)], [{ state: 'absent' }, (e: any) => e.disarm({ tenantId: 'acme', requestId: REQUEST_ID })]] as const) {
      const gate = fakeSocketGate(answer, { permit: false })
      await call(createDeletionEffects(socketConfig as any, runtime, new AbortController().signal, { connect: gate.connect }))
      expect(gate.connected).toEqual(['/run/liwan-effect.sock'])
    }
  })
})

/** A gate reached over a unix socket: records which path was connected and answers like the Python effect. */
function fakeSocketGate(answer: unknown, options: { permit?: boolean } = {}) {
  const permit = options.permit ?? true
  const connected: string[] = []
  const connect = ((path: string) => {
    connected.push(path)
    const handlers: Record<string, (...args: any[]) => void> = {}
    let buffer = ''; let lines = 0
    const send = (line: unknown) => handlers.data?.(JSON.stringify(line) + '\n')
    return {
      setEncoding: () => {}, destroy: () => {}, on: (event: string, handler: (...args: any[]) => void) => { handlers[event] = handler },
      write: (text: string) => {
        buffer += text
        let i: number
        while ((i = buffer.indexOf('\n')) >= 0) {
          const line = JSON.parse(buffer.slice(0, i)); buffer = buffer.slice(i + 1); lines++
          const finish = () => { send({ result: answer }); send({ exit: 0 }); handlers.close?.() }
          if (lines === 2) setImmediate(() => permit ? send({ permit: 'purge' }) : finish())
          else if (lines === 3 && line.proceed === true) setImmediate(finish)
        }
      } }
  }) as any
  return { connected, connect }
}

describe('the two purges go to the network instance of the gate', () => {
  const socketConfig = { ...config, effectSocket: '/run/liwan-effect.sock', effectNetworkSocket: '/run/liwan-effect-network.sock' }
  const effects = (cfg: unknown, connect: any) => createDeletionEffects(cfg as any, runtime, new AbortController().signal, { connect })
  const offsite = { tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 1, dryRun: false, assertOwned: async () => {} }
  const telephony = { tenantId: 'tenant_a', requestId: REQUEST_ID, database: 'db_a', dryRun: false, assertOwned: async () => {} }

  it('connects the off-site purge and the telephony purge to the network socket only', async () => {
    const off = fakeSocketGate({ state: 'empty', first_pass_deleted: 0, second_pass_deleted: 0, delete_errors: 0, remaining: 0 })
    await effects(socketConfig, off.connect).purgeOffsite(offsite)
    const tel = fakeSocketGate({ state: 'absent', ...Object.fromEntries(Object.keys(COUNTS).map(name => [name, 0])) })
    await effects(socketConfig, tel.connect).cleanTelephony(telephony)
    expect(off.connected).toEqual(['/run/liwan-effect-network.sock'])
    expect(tel.connected).toEqual(['/run/liwan-effect-network.sock'])
  })

  it('fails closed, without touching the main socket, when only the main socket is configured', async () => {
    for (const run of [(e: any) => e.purgeOffsite(offsite), (e: any) => e.cleanTelephony(telephony),
      (e: any) => e.purgeOffsite({ ...offsite, dryRun: true }), (e: any) => e.cleanTelephony({ ...telephony, dryRun: true })]) {
      const gate = fakeSocketGate({})
      expect(await refused(run(effects({ ...config, effectSocket: '/run/liwan-effect.sock' }, gate.connect)))).toEqual({ code: 'effect_network_socket_missing' })
      expect(gate.connected).toEqual([])
    }
  })
})

describe('the two secrets and the deletion flag stay with the gate', () => {
  const secrets = ['LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY', 'LIWAN_TELEPHONY_ADMIN_TOKEN']

  it('does not hand the worker environment to the gate it starts', async () => {
    for (const name of [...secrets, 'LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_BACKUP_S3_BUCKET', 'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT']) vi.stubEnv(name, 'worker-held-value')
    const gate = fakeGate(permitted('purge-offsite', { state: 'empty', first_pass_deleted: 0, second_pass_deleted: 0, delete_errors: 0, remaining: 0 }))
    await effectsOf(gate, { env: { ...process.env } }).purgeOffsite({ tenantId: 'tenant_a', requestId: REQUEST_ID, settleSeconds: 1, dryRun: false, assertOwned: async () => {} })
    expect(Object.keys(gate.seen.env ?? {}).filter(name => name.startsWith('LIWAN_TELEPHONY') || name.startsWith('LIWAN_BACKUP_S3') || name.includes('DELETION'))).toEqual([])
  })

  it('has no code path of its own to the bucket or the telephony agent', () => {
    const source = readFileSync(root('apps/control-plane/src/shared/tenant-deletion-effects-runner.ts'), 'utf8')
    for (const forbidden of ['deploy.backup', 'LIWAN_BACKUP', 'LIWAN_TELEPHONY', 'x-liwan-pbx-admin-token', 'spawnGrouped', 'effectEnv', '/internal/tenants/'])
      expect(source, forbidden).not.toContain(forbidden)
    expect(EFFECT_NAMES).toEqual(expect.arrayContaining(['tenant_offsite_purge_effect', 'tenant_telephony_effect']))
  })

  it('is not named in the worker environment example', () => {
    const example = readFileSync(root('deploy/control-plane/shared-worker.env.example'), 'utf8')
    for (const name of [...secrets, 'LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT']) expect(example, name).not.toContain(name)
    expect(example).not.toMatch(/LIWAN_BACKUP_S3_/)
  })

  it('names exactly the effects the gate runs', () => {
    const gateSource = readFileSync(root('tools/shared_saas_lifecycle/effect_gate.py'), 'utf8')
    const listed = [...gateSource.slice(gateSource.indexOf('EFFECTS = {'), gateSource.indexOf('MAX_REQUEST = ')).matchAll(/'([a-z_]+)'/g)].map(m => m[1]).filter(name => name.endsWith('_effect') || name === 'odoo_backup')
    expect([...EFFECT_NAMES].sort()).toEqual(listed.sort())
  })
})
