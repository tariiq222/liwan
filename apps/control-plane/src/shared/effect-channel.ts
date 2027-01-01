import { spawn, type ChildProcess, type SpawnOptions } from 'node:child_process'
import { connect, type Socket } from 'node:net'
import type { Config } from '../config.js'
import { signalGroup, terminateGroup } from '../process-group.js'

/**
 * The one way the control plane runs a tenant lifecycle effect. The worker never starts an effect module itself: it talks to
 * `tools/shared_saas_lifecycle/effect_gate.py` over one byte stream and the gate runs the effect.
 *
 * Wire protocol (identical on both transports, one JSON object per line):
 *   worker -> gate  line 1 `{"effect": <name>}`, line 2 the request (no `config`: the gate injects it), then any answers such as `{"proceed": true}`
 *   gate -> worker  the effect's own lines (`permit`, `result`, `error_code`), ending with `{"exit": <code>}` because a socket carries no exit status
 * The worker never half-closes before the `exit` line; ending the stream early is the signal to stop the effect. A stopped backup is half-closed
 * and waited for (`BACKUP_STOP_WAIT_MS`), every other effect's socket is destroyed at once.
 *
 * Transport: `LIWAN_EFFECT_SOCKET` set connects to that unix socket (systemd starts the gate as its own account there, and no worker
 * environment crosses); unset spawns the same gate as a child (local stack and tests) with an explicit `--scope local|network`. Spawn mode delivers the request and its scope to the gate only: `effectEnv()` passes none of the purges' settings or secrets (the bucket, the prune key, the drill store root, the telephony agent's address and token), by design, so in this mode the two purges cannot succeed (`offsite_purge_failed`, `not_configured`) and a tenant deletion stops at the preflight. The two purges that need the network (`scope: 'network'`)
 * use `LIWAN_EFFECT_NETWORK_SOCKET` instead, a second instance of the gate without docker; with the main socket set and that one missing they fail
 * with `effect_network_socket_missing` and never reach the docker-capable instance.
 * A workspace's on-demand backup (`scope: 'backup'`) runs in a third instance, reached only through `LIWAN_BACKUP_SOCKET` whatever the main
 * socket is: that instance needs the host's own backup settings and locks, so it is never spawned (`effect_backup_socket_missing`).
 */
export const EFFECT_NAMES = ['odoo_effect', 'odoo_backup', 'subscription_effect', 'admin_password_effect', 'tenant_status_effect', 'tenant_drop_effect', 'tenant_storage_effect', 'tenant_telephony_effect', 'tenant_offsite_purge_effect', 'tenant_deletion_arm_effect', 'demo_effect', 'tenant_backup_effect', 'provision_cleanup_effect'] as const
export type EffectName = typeof EFFECT_NAMES[number]
export const EFFECT_GATE_MODULE = 'tools.shared_saas_lifecycle.effect_gate'
/** The gate itself waits `KILL_GRACE` (60 s) for an effect's cleanup — its `cancel` (25 s) plus the detached odoo restart (30 s) that only a restore may need — so SIGKILL comes only after that. */
export const EFFECT_KILL_GRACE_MS = 75_000
/** How long a stopped on-demand backup may take to end on the host before its socket is given up: above the 90 seconds its unit has for it
 * (`TimeoutStopSec` of `liwan-tenant-backup-now@.service`), below what is left of the job's lease and of the worker's own stop. */
export const BACKUP_STOP_WAIT_MS = 100_000
/** The longest line accepted from the gate. The gate limits the request itself, per effect: the provision request may be longer (`LARGE_REQUESTS`). */
export const EFFECT_MAX_LINE = 65_536

export type Spawner = typeof spawn
/** Replaced only by tests. */
export type ChannelDeps = { spawnChild?: Spawner; connect?: (path: string) => Socket }

/** Exact names only, no prefixes: a spawned gate sees the settings it needs to find Python and Docker and none of the worker's secrets.
 * `LIWAN_BACKUP_KEYRING_DIR` is the backup keyring's path (a 0700 directory the effect account reads) and `LIWAN_BACKUP_KEY_ID`
 * the current key's id, never a key itself, so the local gate gets the same values the systemd `effect.env` gives the production one. */
const EFFECT_ENV_NAMES = ['PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'DOCKER_HOST', 'DOCKER_CONFIG', 'LIWAN_SHARED_RUNTIME_CONFIG', 'LIWAN_BACKUP_KEYRING_DIR', 'LIWAN_BACKUP_KEY_ID'] as const

export function effectEnv(env: NodeJS.ProcessEnv = process.env): Record<string, string> {
  const out: Record<string, string> = {}
  for (const name of EFFECT_ENV_NAMES) { const value = env[name]; if (value !== undefined) out[name] = value }
  out.PYTHONUNBUFFERED = '1'
  return out
}

/** Starts a child in its own process group; `stop()` sends the group SIGTERM, then SIGKILL after `graceMs`, and a group left behind by a closed child is killed. */
export function spawnGrouped(spawnChild: Spawner | undefined, command: string, args: string[], options: SpawnOptions, graceMs = EFFECT_KILL_GRACE_MS): { child: ChildProcess; stop: () => void } {
  const child = (spawnChild ?? spawn)(command, args, { ...options, detached: true })
  // A child that never started has no pid and nothing to signal as a group.
  const send = (signal: NodeJS.Signals) => { if (child.pid === undefined) child.kill(signal); else signalGroup(child.pid, signal) }
  let cancelKill: (() => void) | undefined
  child.once('close', () => { cancelKill?.(); if (child.pid !== undefined) signalGroup(child.pid, 'SIGKILL') })
  return { child, stop: () => { cancelKill ??= terminateGroup(send, graceMs) } }
}

export type EffectChannel = {
  /** One JSON line to the gate; ignored once the channel is stopped or closed. */
  send: (message: unknown) => void
  /** Ends the effect: destroys the socket, or signals the gate's process group. A backup's socket is half-closed instead and `onClose` waits for the
   * host's side: its instance takes one connection at a time, so until then it would drop the next backup. Idempotent. */
  stop: () => void
}

type GateSockets = Pick<Config, 'effectSocket' | 'effectNetworkSocket' | 'backupSocket'>
/** The socket of the gate instance that serves the scope; undefined when the gate is to be spawned instead. */
function gateSocket(config: GateSockets, scope: 'network' | 'backup' | undefined): string | undefined {
  if (scope === 'backup') {
    if (!config.backupSocket) throw Error('effect_backup_socket_missing')
    return config.backupSocket
  }
  if (!config.effectSocket || scope !== 'network') return config.effectSocket
  if (!config.effectNetworkSocket) throw Error('effect_network_socket_missing')
  return config.effectNetworkSocket
}

/** The exit status the gate reports as its last line; any other line is the effect's. */
function exitStatus(line: string): number | undefined {
  if (!line.startsWith('{"exit"')) return undefined
  try {
    const message = JSON.parse(line)
    return message && typeof message === 'object' && Object.keys(message).length === 1 && Number.isInteger(message.exit) ? message.exit : undefined
  } catch { return undefined }
}

/**
 * Opens the effect's stream and writes the effect name and the request. `onLine` gets each of the effect's lines (never the `exit` line);
 * `onFault` fires once when the stream breaks or a line is too long (the channel is already stopping); `onClose` fires exactly once
 * with the gate's exit code, or null when the stream ended without one.
 */
export function openEffectChannel(input: {
  config: Pick<Config, 'python' | 'repositoryRoot'> & GateSockets
  effect: EffectName
  /** `network` is for the two purges that need the network: in socket mode they go to the network instance of the gate (no docker, its own secrets) and never to the main socket. `backup` is the on-demand workspace backup, always over its own socket. */
  scope?: 'network' | 'backup'
  request: unknown
  onLine: (line: string) => void
  onFault: () => void
  onClose: (exitCode: number | null) => void
  killGraceMs?: number
  deps?: ChannelDeps
}): EffectChannel {
  const { config, onLine, onFault, onClose } = input
  let buffer = '', exitCode: number | null = null, stopped = false, closed = false
  let write: (text: string) => void, halt: () => void
  const stop = () => { if (stopped || closed) return; stopped = true; halt() }
  const fault = () => { if (stopped || closed) return; stop(); onFault() }
  const close = () => { if (closed) return; closed = true; buffer = ''; onClose(exitCode) }
  const feed = (chunk: unknown) => {
    if (stopped || closed) return
    buffer += String(chunk)
    let newline: number
    while (!stopped && (newline = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, newline); buffer = buffer.slice(newline + 1)
      if (line.length > EFFECT_MAX_LINE) return fault()
      const status = exitStatus(line)
      if (status !== undefined) exitCode = status
      else if (exitCode === null) onLine(line)
    }
    if (buffer.length > EFFECT_MAX_LINE) fault()
  }
  const socketPath = gateSocket(config, input.scope)
  if (socketPath) {
    const socket = (input.deps?.connect ?? connect)(socketPath)
    socket.setEncoding('utf8')
    socket.on('data', feed); socket.on('error', fault); socket.on('close', close)
    write = text => { socket.write(text) }
    halt = () => {
      if (input.scope !== 'backup') return void socket.destroy()
      const giveUp = setTimeout(() => socket.destroy(), input.killGraceMs ?? BACKUP_STOP_WAIT_MS)
      socket.once('close', () => clearTimeout(giveUp))
      socket.end()
    }
  } else {
    // The scope is always explicit: a spawned child's stdin is a socketpair on Unix, so the gate cannot tell a spawn from systemd activation by its stdin.
    const { child, stop: stopGroup } = spawnGrouped(input.deps?.spawnChild, config.python, ['-E', '-s', '-B', '-m', EFFECT_GATE_MODULE, '--scope', input.scope ?? 'local'],
      { cwd: config.repositoryRoot, stdio: ['pipe', 'pipe', 'ignore'], env: effectEnv() }, input.killGraceMs)
    child.stdout?.setEncoding?.('utf8')
    child.on('error', fault); child.stdin?.on('error', fault)
    child.stdout?.on('data', feed); child.on('close', close)
    write = text => { child.stdin?.write(text) }
    halt = stopGroup
  }
  // The request goes in through the stream only; neither argv nor the environment carries it.
  write(JSON.stringify({ effect: input.effect }) + '\n' + JSON.stringify(input.request) + '\n')
  return { send: message => { if (!stopped && !closed) write(JSON.stringify(message) + '\n') }, stop }
}
