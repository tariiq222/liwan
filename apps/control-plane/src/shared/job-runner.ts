import type { Pool } from 'pg'
import { isTransientDatabaseError } from '../db.js'
import { dispatchSharedOnce } from './job-dispatcher.js'
import { runSharedLoop } from './job-loop.js'
import { createCaptureSlot, type SharedFencedAdapter } from './job-worker.js'
import type { ReleaseAdmission } from './release-admission.js'

/** Explicit composition root for an operator-owned shared worker process.
 * Does not create pools, migrate, install signal handlers or choose an adapter.
 * No production caller is enabled until an effect-fenced adapter is available. */
export async function runSharedWorker(input: {
  pool: Pool
  adapter?: SharedFencedAdapter
  signal: AbortSignal
  admission?: ReleaseAdmission
  wait?: (ms: number) => Promise<void>
  afterDispatch?: () => Promise<void>
}): Promise<void> {
  const { pool, adapter, admission } = input
  if (!adapter) throw new Error('shared_adapter_unavailable')
  const signal = admission ? AbortSignal.any([input.signal, admission.signal]) : input.signal
  const isStopping = () => signal.aborted || admission?.check() === false
  const wait = input.wait ?? ((ms: number) => new Promise<void>(resolve => {
    if (signal.aborted) { resolve(); return }
    const done = () => { clearTimeout(timer); signal.removeEventListener('abort', done); resolve() }
    const timer = setTimeout(done, ms)
    signal.addEventListener('abort', done, { once: true })
  }))
  // The one job that is not awaited: an on-demand backup can take hours and must not hold back payments, suspensions or any other job. A
  // stop or a release fence ends it, and so does a loop that fails; the worker leaves only after it has ended.
  const captures = createCaptureSlot()
  input.signal.addEventListener('abort', () => captures.stop('shared_worker_stopping'), { once: true })
  admission?.signal.addEventListener('abort', () => captures.stop('release_in_progress'), { once: true })
  try {
    await runSharedLoop({
      dispatch: async () => {
        const result = await dispatchSharedOnce(pool, adapter, captures)
        if (!isStopping()) await input.afterDispatch?.()
        return result
      },
      isStopping,
      isTransient: isTransientDatabaseError,
      wait,
    })
  } finally {
    captures.stop('shared_worker_stopping')
    await captures.settled()
  }
}
