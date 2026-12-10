import { computed, ref } from 'vue'
import {
  TelephonyAgentSchema,
  TelephonyAgentStatusWriteSchema,
  TelephonyBreakReasonListSchema,
  TelephonySettingsSchema,
  type TelephonyAgent,
  type TelephonyAgentStatus,
  type TelephonyAgentStatusWrite,
  type TelephonyBreakReason,
  type TelephonySettings,
} from '@liwan/contracts'
import type { CallChipAgentStatus } from '@liwan/ui/app/composables/useCallChip'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import type { AppCallChipHostContext } from '../../modules/types'
import { ApiError } from '../useApi'

type Translate = (key: string) => string

const OWN_STATUS_PATH = '/api/v1/telephony/agent-status'

export const AGENT_STATUS_TONE: Record<TelephonyAgentStatus, StatusTone> = {
  available: 'success',
  break: 'warning',
  offline: 'neutral',
}

/** The one select value of an agent's status: a break with a reason carries the reason's id (`break:3`). */
export function agentStatusValue(agent: Pick<TelephonyAgent, 'status' | 'breakReason'>): string {
  return agent.status === 'break' && agent.breakReason ? `break:${agent.breakReason.id}` : agent.status
}

/** The body a select value writes; null for a value that names no status. */
export function agentStatusWrite(value: string): TelephonyAgentStatusWrite | null {
  const [status, reason] = value.split(':')
  const parsed = TelephonyAgentStatusWriteSchema.safeParse({ status, ...(reason ? { breakReasonId: Number(reason) } : {}) })
  return parsed.success ? parsed.data : null
}

/**
 * Available, a break without a reason, a break for each active reason, then offline. An agent already on a break for an
 * archived reason keeps that choice listed, so their status still reads.
 */
export function agentStatusOptions(
  t: Translate,
  reasons: readonly TelephonyBreakReason[],
  current?: TelephonyAgent['breakReason'],
): { value: string; label: string }[] {
  const active = [...reasons].filter(reason => reason.active).sort((a, b) => a.sequence - b.sequence || a.id - b.id)
  const listed: { id: number; name: string }[] = current && !active.some(reason => reason.id === current.id) ? [...active, current] : active
  const onBreak = t('telephony.agent.status.break')
  return [
    { value: 'available', label: t('telephony.agent.status.available') },
    { value: 'break', label: onBreak },
    ...listed.map(reason => ({ value: `break:${reason.id}`, label: `${onBreak} · ${reason.name}` })),
    { value: 'offline', label: t('telephony.agent.status.offline') },
  ]
}

export interface AgentStatusOptions {
  $api: AppCallChipHostContext['$api']
  t: Translate
  /** Whether the tenant has the queues feature; without it nothing is asked and no control is shown. */
  enabled: () => boolean
}

/**
 * The signed-in agent's own status for the header call chip. It runs outside any component (the chip's detached scope),
 * so it reads through the host's `$api` rather than the query cache. A user without an extension gets no control. The
 * tenant's policy may leave the status to a supervisor: the control is then read-only, and a 403 on a write says so too.
 */
export function useAgentStatus({ $api, t, enabled }: AgentStatusOptions) {
  const agent = ref<TelephonyAgent | null>(null)
  const reasons = ref<TelephonyBreakReason[]>([])
  const policy = ref<TelephonySettings['agentStatusPolicy']>('both')
  const pending = ref(false)
  const refused = ref(false)
  const failure = ref<string | null>(null)
  let reading: AbortController | null = null
  let stopped = false

  async function refresh() {
    if (stopped || pending.value || !enabled()) return
    reading?.abort()
    const controller = new AbortController()
    reading = controller
    const { signal } = controller
    try {
      const own = await $api(OWN_STATUS_PATH, { schema: TelephonyAgentSchema.nullable(), signal })
      // Null: this user has no extension, so there is no status to show.
      if (!own) {
        if (signal.aborted) return
        agent.value = null
        failure.value = null
        return
      }
      const [list, settings] = await Promise.all([
        $api('/api/v1/telephony/break-reasons', { schema: TelephonyBreakReasonListSchema, signal }),
        $api('/api/v1/telephony/settings', { schema: TelephonySettingsSchema, signal }),
      ])
      if (signal.aborted) return
      agent.value = own
      reasons.value = list.items
      policy.value = settings.agentStatusPolicy
      refused.value = false
      failure.value = null
    } catch (error) {
      if (signal.aborted) return
      failure.value = t('telephony.agent.loadFailed')
    }
  }

  async function set(value: string) {
    const body = agentStatusWrite(value)
    if (!body || !agent.value || stopped || pending.value || policy.value === 'supervisor' || refused.value) return
    reading?.abort()
    pending.value = true
    failure.value = null
    try {
      const written = await $api(OWN_STATUS_PATH, { method: 'PUT', body, schema: TelephonyAgentSchema })
      if (!stopped) agent.value = written
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) refused.value = true
      else failure.value = error instanceof ApiError ? error.message : t('errors.generic')
    } finally {
      pending.value = false
    }
  }

  const control = computed<CallChipAgentStatus | null>(() => {
    const own = agent.value
    if (!own) return null
    const managed = policy.value === 'supervisor' || refused.value
    return {
      label: t('telephony.agent.myStatus'),
      value: agentStatusValue(own),
      options: agentStatusOptions(t, reasons.value, own.breakReason),
      pending: pending.value,
      disabled: managed,
      hint: managed
        ? t('telephony.agent.managedBySupervisor')
        : own.autoReason ? t('telephony.agent.autoMissedCalls') : null,
      error: failure.value,
    }
  })

  function stop() {
    stopped = true
    reading?.abort()
    agent.value = null
  }

  return { control, refresh, set, stop }
}
