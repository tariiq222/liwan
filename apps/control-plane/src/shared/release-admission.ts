import { closeSync, constants, fstatSync, lstatSync, openSync, readSync } from 'node:fs'
import { dirname, isAbsolute } from 'node:path'
import { z } from 'zod'

const HOST_PERMIT = '/var/lib/liwan-release/worker-permit'
const MAX_PERMIT_BYTES = 1024
const PERMIT_POLL_MS = 1000
const permitSchema = z.strictObject({
  commit: z.string().regex(/^[a-f0-9]{40}$/),
  state: z.enum(['committed', 'rolled_back']),
  at: z.iso.datetime({ offset: true }).refine(at => at.endsWith('Z') || at.endsWith('+00:00')),
})

function hasPermit(path: string, host: boolean): boolean {
  try {
    if (!isAbsolute(path)) return false
    if (host) {
      const directory = lstatSync(dirname(path))
      if (!directory.isDirectory() || directory.uid !== 0 || (directory.mode & 0o022)) return false
    }
    // Refuse links and special files without ever blocking on a FIFO.
    const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    try {
      const stat = fstatSync(fd)
      if (!stat.isFile() || !(stat.mode & 0o444) || stat.size > MAX_PERMIT_BYTES) return false
      if (host && (stat.uid !== 0 || (stat.mode & 0o022))) return false
      const buf = Buffer.alloc(MAX_PERMIT_BYTES + 1)
      const bytes = readSync(fd, buf)
      if (bytes > MAX_PERMIT_BYTES || bytes !== stat.size) return false
      const valid = permitSchema.safeParse(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(buf.subarray(0, bytes)))).success
      const current = lstatSync(path)
      return valid && stat.dev === current.dev && stat.ino === current.ino
    } finally { closeSync(fd) }
  } catch {
    return false // A missing, unreadable or malformed permit is the same fenced state.
  }
}

/** Each worker takes its own admission. Once fenced, it drains and exits even if a new permit appears. */
export function createReleaseAdmission(env: NodeJS.ProcessEnv) {
  // The systemd unit unsets this harness-only variable, even when an EnvironmentFile sets it.
  const local = env.LIWAN_LOCAL_WORKER_PERMIT
  const path = local ?? HOST_PERMIT
  const fence = new AbortController()
  const pending = new Set<Promise<unknown>>()
  const check = () => {
    if (fence.signal.aborted) return false
    if (hasPermit(path, local === undefined)) return true
    console.info('shared_worker_release_fenced')
    fence.abort()
    return false
  }

  return {
    signal: fence.signal,
    check,
    // Poll for idle/background shutdown; the check at each dispatch is not cached.
    watch(stop: AbortSignal) {
      const timer = setInterval(check, PERMIT_POLL_MS).unref()
      stop.addEventListener('abort', () => clearInterval(timer), { once: true })
    },
    // The check and invocation are synchronous at the boundary; admitted work keeps its own lifetime.
    dispatch<T>(work: () => Promise<T>): Promise<T> | undefined {
      if (!check()) return undefined
      const job = work()
      pending.add(job)
      const done = () => pending.delete(job)
      void job.then(done, done)
      return job
    },
    async drain() { await Promise.allSettled(pending) },
  }
}

export type ReleaseAdmission = ReturnType<typeof createReleaseAdmission>
