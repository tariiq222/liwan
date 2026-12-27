import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import type { Config } from '../../config.js'
import type { ReleaseAdmission } from '../../shared/release-admission.js'
import type { BillingSourceMapping } from '../mapping.js'
import { createBillingSourceRunner, createJobScheduler, pullBackoffMs, type ScheduledJob } from '../runner.js'

const MINUTE = 60_000
const never = new AbortController().signal

/** A job whose run the test finishes by hand. */
function manualJob(name: string, periodMs: number) {
  const releases: Array<(result?: { nextInMs: number }) => void> = []
  const run = vi.fn(() => new Promise<void | { nextInMs: number }>(resolve => { releases.push(resolve) }))
  return { job: { name, periodMs, run } satisfies ScheduledJob, run, finish: (result?: { nextInMs: number }) => releases.shift()!(result) }
}

describe('job scheduler', () => {
  let clock = 0
  const now = () => clock
  const log = vi.fn()
  beforeEach(() => { clock = 1_000; log.mockReset() })
  afterEach(() => { vi.restoreAllMocks() })

  it('starts a due job on the first tick without awaiting it, and never twice at once', async () => {
    const { job, run, finish } = manualJob('writebacks', 15_000)
    const scheduler = createJobScheduler([job], { signal: never, log, now })
    scheduler.tick()
    scheduler.tick()
    expect(run).toHaveBeenCalledTimes(1)
    finish()
    await scheduler.idle()
  })

  it('runs the job again only after its period, counted from the end of the run', async () => {
    const { job, run, finish } = manualJob('evaluate-pass', 30_000)
    const scheduler = createJobScheduler([job], { signal: never, log, now })
    scheduler.tick()
    clock += 10_000
    finish()
    await scheduler.idle()
    clock += 29_999
    scheduler.tick()
    expect(run).toHaveBeenCalledTimes(1)
    clock += 1
    scheduler.tick()
    expect(run).toHaveBeenCalledTimes(2)
    finish()
    await scheduler.idle()
  })

  it('takes the next delay from the run when it answers one (the pull backs off)', async () => {
    const { job, run, finish } = manualJob('pull', 5 * MINUTE)
    const scheduler = createJobScheduler([job], { signal: never, log, now })
    scheduler.tick()
    finish({ nextInMs: 20 * MINUTE })
    await scheduler.idle()
    clock += 19 * MINUTE
    scheduler.tick()
    expect(run).toHaveBeenCalledTimes(1)
    clock += MINUTE
    scheduler.tick()
    expect(run).toHaveBeenCalledTimes(2)
    finish()
    await scheduler.idle()
  })

  it('logs a failing job, runs it again on its period and rate limits the log line', async () => {
    const run = vi.fn(async () => { throw new Error('boom') })
    const scheduler = createJobScheduler([{ name: 'pull', periodMs: 15_000, run }], { signal: never, log, now })
    for (let index = 0; index < 5; index++) { scheduler.tick(); await scheduler.idle(); clock += 15_000 }
    expect(run).toHaveBeenCalledTimes(5)
    expect(log).toHaveBeenCalledTimes(2)
    expect(log.mock.calls[0]).toEqual(['billing source job pull failed', expect.any(Error)])
  })

  it('runs the other jobs while one is still running', async () => {
    const slow = manualJob('pull', MINUTE)
    const fast = manualJob('writebacks', MINUTE)
    const scheduler = createJobScheduler([slow.job, fast.job], { signal: never, log, now })
    scheduler.tick()
    expect([slow.run.mock.calls.length, fast.run.mock.calls.length]).toEqual([1, 1])
    slow.finish()
    fast.finish()
    await scheduler.idle()
  })

  it('starts nothing once the worker is stopping', async () => {
    const stop = new AbortController()
    const { job, run, finish } = manualJob('pull', MINUTE)
    const scheduler = createJobScheduler([job], { signal: stop.signal, log, now })
    scheduler.tick()
    finish()
    await scheduler.idle()
    stop.abort()
    clock += 2 * MINUTE
    scheduler.tick()
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('lets idle wait for the run in flight', async () => {
    const { job, finish } = manualJob('pull', MINUTE)
    const scheduler = createJobScheduler([job], { signal: never, log, now })
    scheduler.tick()
    let idle = false
    const waiting = scheduler.idle().then(() => { idle = true })
    await new Promise(resolve => setTimeout(resolve, 5))
    expect(idle).toBe(false)
    finish()
    await waiting
    expect(idle).toBe(true)
  })

  it('starts nothing while the release admission is fenced, and runs a job through the admission when it is open', async () => {
    const run = vi.fn(async () => {})
    const fenced = { dispatch: vi.fn(() => undefined) } as unknown as ReleaseAdmission
    createJobScheduler([{ name: 'pull', periodMs: MINUTE, run }], { signal: never, admission: fenced, log, now }).tick()
    expect(run).not.toHaveBeenCalled()
    const open = { dispatch: vi.fn((work: () => Promise<unknown>) => work()) } as unknown as ReleaseAdmission
    const scheduler = createJobScheduler([{ name: 'pull', periodMs: MINUTE, run }], { signal: never, admission: open, log, now })
    scheduler.tick()
    await scheduler.idle()
    expect(run).toHaveBeenCalledTimes(1)
  })
})

describe('pull backoff', () => {
  it('repeats at the interval after the first failure, doubles after each one and stops at an hour', () => {
    expect([1, 2, 3, 4, 5, 6, 7, 20].map(failures => pullBackoffMs(5 * MINUTE, failures) / MINUTE)).toEqual([5, 10, 20, 40, 60, 60, 60, 60])
    expect(pullBackoffMs(MINUTE, 0)).toBe(MINUTE)
  })
  it('never waits less than the interval, even when it is longer than an hour', () => {
    expect(pullBackoffMs(3_600_000, 1)).toBe(3_600_000)
    expect(pullBackoffMs(3_600_000, 4)).toBe(3_600_000)
  })
})

describe('createBillingSourceRunner', () => {
  const mapping = {} as BillingSourceMapping
  const options = (billingSource: Config['billingSource']) => ({ pool: {} as Pool, config: { billingSource } as Config, signal: never, log: vi.fn() })
  const key = `liwan_sk_${'k'.repeat(43)}`
  it('refuses to be created without the paid-invoices cutoff, naming its variable', () => {
    expect(() => createBillingSourceRunner(options({ sourceUrl: 'https://liwan.example.com', mapping, key, pullIntervalMs: 300_000, alertAfterMs: 1_800_000 }))).toThrow(/^LIWAN_BILLING_SOURCE_INVOICES_FROM is required/)
  })
  it('refuses to be created without the billing source configured, or without the key', () => {
    expect(() => createBillingSourceRunner(options(undefined))).toThrow('billing_source_not_configured')
    expect(() => createBillingSourceRunner(options({ sourceUrl: 'https://liwan.example.com', mapping, pullIntervalMs: 300_000, alertAfterMs: 1_800_000 }))).toThrow(/^LIWAN_BILLING_SOURCE_KEY is required/)
  })
  it('is created with the key and does nothing until it is ticked', () => {
    const runner = createBillingSourceRunner(options({ sourceUrl: 'https://liwan.example.com', mapping, key, pullIntervalMs: 300_000, alertAfterMs: 1_800_000, invoicesFrom: new Date('2026-12-24T00:00:00Z') }))
    expect(typeof runner.tick).toBe('function')
    return expect(runner.idle()).resolves.toBeUndefined()
  })
})
