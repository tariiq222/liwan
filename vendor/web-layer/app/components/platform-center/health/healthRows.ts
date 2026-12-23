import type { PlatformHealth, PlatformHealthComponent } from '@liwan/commercial-contracts/platform/read'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

/** A state the page shows: the recorded one, or `unknown` for what a stopped worker last recorded about its own adapters. */
export type HealthDisplayState = PlatformHealthComponent['state'] | 'unknown'
export type Elapsed = { unit: 'minutes' | 'hours' | 'days'; count: number }
export type HealthRow = {
  component: PlatformHealthComponent['component']
  state: HealthDisplayState
  tone: Extract<StatusTone, 'success' | 'destructive' | 'neutral'>
  icon: `i-lucide-${string}`
  /** The time since the last beat, for a process that beats; null for an adapter. */
  lastBeat: Elapsed | null
  /** The reason code of an unavailable adapter. */
  code: string | null
  /** The jobs that failed in the scheduler's last tick. */
  failedJobs: string[]
}

const MINUTE_MS = 60_000
const HOUR_MS = 60 * MINUTE_MS
const DAY_MS = 24 * HOUR_MS
/** The components that report a beat; the others report only whether they could be built. */
const BEATING: readonly HealthRow['component'][] = ['shared_worker', 'commercial_scheduler']
/** Built and recorded by the shared worker, so what they say is unknown while the worker is not running. */
const WORKER_ADAPTERS: readonly HealthRow['component'][] = ['payment_adapter', 'mail_adapter', 'alert_channel']

/** Whole minutes, hours or days since `since`; never negative. */
export function elapsedSince(since: string, now: Date): Elapsed {
  const ms = Math.max(0, now.getTime() - Date.parse(since))
  if (ms >= DAY_MS) return { unit: 'days', count: Math.floor(ms / DAY_MS) }
  if (ms >= HOUR_MS) return { unit: 'hours', count: Math.floor(ms / HOUR_MS) }
  return { unit: 'minutes', count: Math.floor(ms / MINUTE_MS) }
}

const STYLE: Record<HealthDisplayState, Pick<HealthRow, 'tone' | 'icon'>> = {
  ok: { tone: 'success', icon: 'i-lucide-circle-check' },
  stale: { tone: 'destructive', icon: 'i-lucide-server-off' },
  unavailable: { tone: 'destructive', icon: 'i-lucide-plug-zap' },
  never_seen: { tone: 'neutral', icon: 'i-lucide-circle-dashed' },
  unknown: { tone: 'neutral', icon: 'i-lucide-circle-help' },
}

export function healthRows(components: readonly PlatformHealthComponent[], now: Date): HealthRow[] {
  const workerStopped = components.find(item => item.component === 'shared_worker')?.state === 'stale'
  return components.map((item) => {
    const state: HealthDisplayState = workerStopped && WORKER_ADAPTERS.includes(item.component) && item.state !== 'never_seen' ? 'unknown' : item.state
    return {
      component: item.component, state, ...STYLE[state],
      lastBeat: BEATING.includes(item.component) && item.last_beat_at ? elapsedSince(item.last_beat_at, now) : null,
      code: item.detail?.code || null,
      failedJobs: item.detail?.failed_jobs ?? [],
    }
  })
}

export type HealthCounter = {
  id: 'workspaces' | 'activeWorkspaces' | 'pendingOperations' | 'failedOperations'
  value: number
  icon: `i-lucide-${string}`
  tone: 'neutral' | 'danger'
  /** The list the count is of; absent for a user who may not open the lists. */
  to?: string
}

export function healthCounters(counters: PlatformHealth['counters'], canOpenLists: boolean): HealthCounter[] {
  const counter = (id: HealthCounter['id'], value: number, icon: HealthCounter['icon'], path: string, tone: HealthCounter['tone'] = 'neutral'): HealthCounter =>
    ({ id, value, icon, tone, to: canOpenLists ? `/platform-center/${path}` : undefined })
  return [
    counter('workspaces', counters.workspaces, 'i-lucide-building-2', 'workspaces'),
    counter('activeWorkspaces', counters.active_workspaces, 'i-lucide-circle-check', 'workspaces'),
    counter('pendingOperations', counters.pending_operations, 'i-lucide-hourglass', 'operations?status=pending'),
    counter('failedOperations', counters.failed_operations, 'i-lucide-triangle-alert', 'operations?status=attention', counters.failed_operations ? 'danger' : 'neutral'),
  ]
}
