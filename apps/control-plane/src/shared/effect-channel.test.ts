import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { spawn } from 'node:child_process'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { connect as netConnect, createServer, type Server, type Socket } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { BACKUP_STOP_WAIT_MS, EFFECT_GATE_MODULE, effectEnv, openEffectChannel, spawnGrouped, type EffectName } from './effect-channel.js'

// A fake gate that speaks the documented protocol: line 1 the effect name, line 2 the request, the effect's lines, then {"exit": n}.
const FAKE_GATE = `
import json, os, signal, subprocess, sys, time
header = json.loads(sys.stdin.readline())
request = json.loads(sys.stdin.readline())
def out(message):
    sys.stdout.write(json.dumps(message) + "\\n")
    sys.stdout.flush()
mode = request["mode"]
if mode == "permit":
    out({"permit": "stage"})
    ack = json.loads(sys.stdin.readline())
    out({"result": {"effect": header["effect"], "request": request, "ack": ack}})
    out({"exit": 0})
elif mode == "refuse":
    out({"error_code": "profile_invalid"})
    out({"exit": 1})
elif mode == "noexit":
    out({"result": {}})
elif mode == "env":
    out({"result": {"env": sorted(os.environ)}})
    out({"exit": 0})
elif mode == "big":
    sys.stdout.write("x" * 70000 + "\\n")
    sys.stdout.flush()
    time.sleep(30)
elif mode == "hang":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    grandchild = subprocess.Popen(["sleep", "60"])
    with open(request["pidfile"], "w") as f:
        f.write("%d %d" % (os.getpid(), grandchild.pid))
    out({"ready": True})
    while True:
        time.sleep(1)
`

let root: string, socketPath: string, server: Server
const config = (socket?: string, networkSocket?: string) => ({ python: 'python3', repositoryRoot: root, ...(socket ? { effectSocket: socket } : {}), ...(networkSocket ? { effectNetworkSocket: networkSocket } : {}) })

beforeAll(async () => {
  root = await mkdtemp(join(tmpdir(), 'liwan-eff-'))
  await mkdir(join(root, 'tools/shared_saas_lifecycle'), { recursive: true })
  await writeFile(join(root, 'tools/shared_saas_lifecycle/effect_gate.py'), FAKE_GATE)
  socketPath = join(root, 'gate.sock')
  // The socket side runs the very same fake gate: one process per connection, its stdio is the connection.
  server = createServer(socket => {
    const gate = spawn('python3', ['-E', '-s', '-B', '-m', EFFECT_GATE_MODULE], { cwd: root, stdio: ['pipe', 'pipe', 'ignore'], detached: true })
    socket.pipe(gate.stdin!); gate.stdout!.pipe(socket)
    gate.stdin!.on('error', () => {}); socket.on('error', () => {})
    gate.on('close', () => socket.end())
    socket.on('close', () => { try { process.kill(-gate.pid!, 'SIGKILL') } catch { /* already gone */ } })
  })
  await new Promise<void>(resolve => server.listen(socketPath, resolve))
})
afterAll(async () => { await new Promise(resolve => server.close(resolve)); await rm(root, { recursive: true, force: true }) })

/** Opens a channel, answers every permit with proceed, and reports what came back. */
function drive(cfg: ReturnType<typeof config>, request: Record<string, unknown>, effect: EffectName = 'tenant_status_effect') {
  return new Promise<{ lines: unknown[]; exit: number | null; faulted: boolean }>(resolve => {
    const lines: unknown[] = []; let faulted = false
    const channel = openEffectChannel({ config: cfg, effect, request, killGraceMs: 200,
      onLine: line => { const message = JSON.parse(line); lines.push(message); if (message.permit) channel.send({ proceed: true }) },
      onFault: () => { faulted = true },
      onClose: exit => resolve({ lines, exit, faulted }) })
  })
}

describe('effect channel transports', () => {
  it.each([['permit'], ['refuse'], ['noexit']])('gives the same result over the socket and a spawned gate (%s)', async mode => {
    const request = { mode, n: 1 }
    const spawned = await drive(config(), request)
    const socketed = await drive(config(socketPath), request)
    expect(socketed).toEqual(spawned)
    if (mode === 'permit') {
      expect(spawned).toEqual({ lines: [{ permit: 'stage' }, { result: { effect: 'tenant_status_effect', request, ack: { proceed: true } } }], exit: 0, faulted: false })
    }
    if (mode === 'refuse') expect(spawned.exit).toBe(1)
    if (mode === 'noexit') expect(spawned.exit).toBeNull()
  })

  it('faults on a line longer than the limit over both transports', async () => {
    for (const cfg of [config(), config(socketPath)]) {
      const result = await drive(cfg, { mode: 'big' })
      expect(result).toMatchObject({ faulted: true, exit: null })
    }
  })

  it('sends a network-scope effect to the network socket and never to the main one', async () => {
    const connected: string[] = []
    const connect = (path: string): Socket => { connected.push(path); return netConnect(path) }
    const run = (cfg: ReturnType<typeof config>, scope?: 'network') => new Promise<number | null>(resolve => {
      const channel = openEffectChannel({ config: cfg, effect: 'tenant_status_effect', ...(scope ? { scope } : {}), request: { mode: 'permit' }, killGraceMs: 200, deps: { connect },
        onLine: line => { if (JSON.parse(line).permit) channel.send({ proceed: true }) }, onFault: () => {}, onClose: resolve })
    })
    // Two different gates behind the two paths: the one that answers proves which path was used.
    const network = join(root, 'network.sock')
    const second = createServer(socket => { socket.on('error', () => {}); socket.on('data', () => socket.end(JSON.stringify({ exit: 7 }) + '\n')) })
    await new Promise<void>(resolve => second.listen(network, resolve))
    try {
      expect(await run(config(socketPath, network), 'network')).toBe(7)
      expect(await run(config(socketPath, network))).toBe(0)
      expect(connected).toEqual([network, socketPath])
    } finally { await new Promise(resolve => second.close(resolve)) }
  })

  it('always gives a spawned gate its scope on the command line: local by default, network for a network-scoped call', async () => {
    // A spawned child's stdin is a socketpair on Unix, so the gate cannot tell a spawn from systemd activation by its stdin: the scope is explicit.
    const argsOf: string[][] = []
    const spawnChild = ((command: string, args: string[], options: object) => { argsOf.push(args); return spawn(command, args, options) }) as typeof spawn
    const run = (scope?: 'network') => new Promise<number | null>(resolve => {
      const channel = openEffectChannel({ config: config(), effect: 'tenant_status_effect', ...(scope ? { scope } : {}), request: { mode: 'permit' }, killGraceMs: 200, deps: { spawnChild },
        onLine: line => { if (JSON.parse(line).permit) channel.send({ proceed: true }) }, onFault: () => {}, onClose: resolve })
    })
    expect(await run()).toBe(0); expect(await run('network')).toBe(0)
    const base = ['-E', '-s', '-B', '-m', EFFECT_GATE_MODULE]
    expect(argsOf).toEqual([[...base, '--scope', 'local'], [...base, '--scope', 'network']])
  })

  it('serves a network-scoped dry-run purge from a spawned real gate: the scope is not what refuses it', async () => {
    const repositoryRoot = fileURLToPath(new URL('../../../../', import.meta.url))
    const purge = { action: 'purge', tenantId: 'acme', requestId: '6f1c2a54-0b3e-4d0a-9c53-1f7a0e8b2d41', settleSeconds: 0, dryRun: true }
    vi.stubEnv('LIWAN_SHARED_RUNTIME_CONFIG', '')  // no runtime config: a request that passes the scope stops at `runtime_unconfigured`
    try {
      const codes = async (scope?: 'network') => {
        const lines: { error_code?: string }[] = []
        await new Promise<void>(resolve => {
          openEffectChannel({ config: { python: 'python3', repositoryRoot }, effect: 'tenant_offsite_purge_effect', ...(scope ? { scope } : {}), request: purge, killGraceMs: 200,
            onLine: line => lines.push(JSON.parse(line)), onFault: () => {}, onClose: () => resolve() })
        })
        return lines.map(line => line.error_code)
      }
      expect(await codes('network')).toEqual(['runtime_unconfigured'])
      expect(await codes()).toEqual(['effect_scope_refused'])
    } finally { vi.unstubAllEnvs() }
  })

  it('refuses a network-scope effect when only the main socket is configured and does not fall back to it', () => {
    const connect = vi.fn()
    expect(() => openEffectChannel({ config: config(socketPath), effect: 'tenant_status_effect', scope: 'network', request: {}, killGraceMs: 200, deps: { connect: connect as never },
      onLine: () => {}, onFault: () => {}, onClose: () => {} })).toThrow('effect_network_socket_missing')
    expect(connect).not.toHaveBeenCalled()
  })

  it('sends a backup-scope effect to the backup socket alone, whatever the main socket is, and never spawns it', async () => {
    const connected: string[] = [], spawnChild = vi.fn()
    const connect = (path: string): Socket => { connected.push(path); return netConnect(path) }
    const open = (cfg: ReturnType<typeof config> & { backupSocket?: string }) => new Promise<number | null>(resolve => {
      openEffectChannel({ config: cfg, effect: 'tenant_backup_effect', scope: 'backup', request: { mode: 'refuse' }, killGraceMs: 200, deps: { connect, spawnChild: spawnChild as never },
        onLine: () => {}, onFault: () => {}, onClose: resolve })
    })
    expect(await open({ ...config('/nonexistent/main.sock', '/nonexistent/network.sock'), backupSocket: socketPath })).toBe(1)
    expect(await open({ ...config(), backupSocket: socketPath })).toBe(1)
    expect(connected).toEqual([socketPath, socketPath])
    for (const cfg of [config(), config(socketPath, socketPath)]) await expect(open(cfg)).rejects.toThrow('effect_backup_socket_missing')
    expect(connected).toHaveLength(2)
    expect(spawnChild).not.toHaveBeenCalled()
  })

  it('hands a spawned gate none of the worker secrets', async () => {
    vi.stubEnv('CONTROL_DATABASE_URL', 'postgres://secret'); vi.stubEnv('MOYASAR_SECRET_KEY', 'sk_live_x'); vi.stubEnv('LIWAN_SHARED_RUNTIME_CONFIG', '/c.json'); vi.stubEnv('PYTHONPATH', '/evil')
    vi.stubEnv('LIWAN_BACKUP_S3_KEY', 's3cr3t'); vi.stubEnv('LIWAN_BACKUP_KEYRING_DIR', '/run/liwan-backup-keys'); vi.stubEnv('LIWAN_BACKUP_KEY_ID', 'k2')
    try {
      const { lines } = await drive(config(), { mode: 'env' })
      const names = ((lines[0] as { result: { env: string[] } }).result.env)
      expect(names).not.toContain('CONTROL_DATABASE_URL'); expect(names).not.toContain('MOYASAR_SECRET_KEY'); expect(names).not.toContain('PYTHONPATH')
      expect(names).toContain('LIWAN_SHARED_RUNTIME_CONFIG'); expect(names).toContain('PYTHONUNBUFFERED')
      // The backup keyring's path and the current key id reach a locally spawned gate; a key itself and the store secret never do.
      expect(names).toContain('LIWAN_BACKUP_KEYRING_DIR'); expect(names).toContain('LIWAN_BACKUP_KEY_ID'); expect(names).not.toContain('LIWAN_BACKUP_S3_KEY')
    } finally { vi.unstubAllEnvs() }
  })
})

describe('effectEnv', () => {
  it('keeps exact allowlisted names only, no prefixes', () => {
    const env = effectEnv({ PATH: '/bin', HOME: '/h', LANG: 'C', LC_ALL: 'C', LC_CTYPE: 'C', TMPDIR: '/t', PYTHONPATH: '/p', DOCKER_HOST: 'unix:///d.sock', DOCKER_CONFIG: '/dc', DOCKER_CERT_PATH: '/c',
      LIWAN_SHARED_RUNTIME_CONFIG: '/r.json', LIWAN_BACKUP_S3_KEY: 'k', LIWAN_BACKUP_KEYRING_DIR: '/run/liwan-backup-keys', LIWAN_BACKUP_KEY_ID: 'k2',
      CONTROL_DATABASE_URL: 'c', MOYASAR_SECRET_KEY: 'm', NODE_OPTIONS: 'x' })
    expect(Object.keys(env).sort()).toEqual(['DOCKER_CONFIG', 'DOCKER_HOST', 'HOME', 'LANG', 'LC_ALL', 'LIWAN_BACKUP_KEYRING_DIR', 'LIWAN_BACKUP_KEY_ID', 'LIWAN_SHARED_RUNTIME_CONFIG', 'PATH', 'PYTHONUNBUFFERED', 'TMPDIR'])
    expect(env.LIWAN_BACKUP_KEYRING_DIR).toBe('/run/liwan-backup-keys'); expect(env.LIWAN_BACKUP_KEY_ID).toBe('k2')
    expect(env.LIWAN_BACKUP_S3_KEY).toBeUndefined()
  })
})

const alive = (pid: number) => { try { process.kill(pid, 0); return true } catch { return false } }

describe('stopping an effect', () => {
  async function stopHanging(cfg: ReturnType<typeof config>, pidfile: string) {
    const closed = new Promise<number | null>(resolve => {
      const channel = openEffectChannel({ config: cfg, effect: 'odoo_backup', request: { mode: 'hang', pidfile }, killGraceMs: 150,
        onLine: () => channel.stop(), onFault: () => {}, onClose: resolve })
    })
    return closed
  }

  it('kills a gate that ignores SIGTERM together with its process group after the grace period', async () => {
    const pidfile = join(root, 'spawn.pids')
    expect(await stopHanging(config(), pidfile)).toBeNull()
    const [gate, grandchild] = (await readFile(pidfile, 'utf8')).split(' ').map(Number)
    await vi.waitFor(() => { expect(alive(gate!)).toBe(false); expect(alive(grandchild!)).toBe(false) }, { timeout: 3000 })
  })

  it('destroys the socket, which ends the gate on the other side', async () => {
    const pidfile = join(root, 'socket.pids')
    expect(await stopHanging(config(socketPath), pidfile)).toBeNull()
    const [gate, grandchild] = (await readFile(pidfile, 'utf8')).split(' ').map(Number)
    await vi.waitFor(() => { expect(alive(gate!)).toBe(false); expect(alive(grandchild!)).toBe(false) }, { timeout: 3000 })
  })

  /** A stopped backup against a host that takes `cleanup` ms to end it (null: never does); what each side saw, in order. */
  async function stopBackup(cleanup: number | null, killGraceMs?: number) {
    const path = join(root, `backup-${cleanup}.sock`), seen: string[] = [], sockets: Socket[] = []
    const host = createServer({ allowHalfOpen: true }, socket => {
      sockets.push(socket)
      socket.on('error', () => {}); socket.once('data', () => socket.write('{"progress":true}\n'))
      socket.on('end', () => { seen.push('stopped'); if (cleanup !== null) setTimeout(() => { seen.push('ended'); socket.end() }, cleanup) })
    })
    await new Promise<void>(resolve => host.listen(path, resolve))
    try {
      const exit = await new Promise<number | null>(resolve => {
        const channel = openEffectChannel({ config: { ...config(), backupSocket: path }, effect: 'tenant_backup_effect', scope: 'backup', request: {}, ...(killGraceMs ? { killGraceMs } : {}),
          onLine: () => { channel.stop(); channel.stop() }, onFault: () => { seen.push('fault') }, onClose: resolve })
      })
      return { exit, seen: [...seen, 'closed'] }
    } finally { sockets.forEach(socket => socket.destroy()); await new Promise(resolve => host.close(resolve)) }
  }

  it('waits for the host to end a stopped backup, so the next one finds its one connection free', async () => {
    expect(await stopBackup(200)).toEqual({ exit: null, seen: ['stopped', 'ended', 'closed'] })
  })

  it('gives up on a host that never ends a stopped backup', async () => {
    expect(await stopBackup(null, 150)).toEqual({ exit: null, seen: ['stopped', 'closed'] })
  })

  it('waits longer than the backup unit may take to stop and less than the worker unit and the release allow', async () => {
    const seconds = async (unit: string) => Number(/^TimeoutStopSec=(\d+)$/m.exec(await readFile(fileURLToPath(new URL(`../../../../deploy/control-plane/${unit}`, import.meta.url)), 'utf8'))![1])
    expect(BACKUP_STOP_WAIT_MS).toBeGreaterThan(await seconds('liwan-tenant-backup-now@.service') * 1000)
    expect(BACKUP_STOP_WAIT_MS).toBeLessThan(await seconds('liwan-shared-worker.service') * 1000 / 2)
  })

  it('spawnGrouped sends SIGTERM then SIGKILL to a child with no pid, and nothing after it closes', async () => {
    const { EventEmitter } = await import('node:events')
    const child = Object.assign(new EventEmitter(), { kill: vi.fn() })
    const grouped = spawnGrouped((() => child) as never, 'x', [], {}, 20)
    grouped.stop(); grouped.stop()
    await vi.waitFor(() => expect(child.kill.mock.calls.map(c => c[0])).toEqual(['SIGTERM', 'SIGKILL']))
    const quiet = Object.assign(new EventEmitter(), { kill: vi.fn() })
    const closing = spawnGrouped((() => quiet) as never, 'x', [], {}, 30)
    closing.stop(); quiet.emit('close', 0)
    await new Promise(resolve => setTimeout(resolve, 60))
    expect(quiet.kill.mock.calls.map(c => c[0])).toEqual(['SIGTERM'])
  })
})
