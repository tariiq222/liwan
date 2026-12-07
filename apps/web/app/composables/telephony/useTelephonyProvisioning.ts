import { computed, watch } from 'vue'
import type { TelephonyLineProvisioning } from '@liwan/contracts'

export interface TelephonyProvisioningNotice {
  userId: number
  companyId: number
  lineId: number
  lineName: string
  provisioning: TelephonyLineProvisioning
}

/**
 * Session- and company-scoped in-memory holder for one-time mode `b` gateway credentials returned on line creation
 * or rotation. Uses Nuxt's per-request `useState` (never persisted to localStorage, sessionStorage, or the URL) and
 * clears itself immediately on any user switch, company switch, or sign-out.
 */
export function useTelephonyProvisioning() {
  const state = useState<TelephonyProvisioningNotice | null>('telephony-provisioning', () => null)
  const { me } = useMe()

  function matchesCurrentSession(notice: TelephonyProvisioningNotice | null): notice is TelephonyProvisioningNotice {
    const current = me.value
    return Boolean(notice && current && current.id === notice.userId && current.company.id === notice.companyId)
  }

  watch(
    () => [me.value?.id ?? null, me.value?.company.id ?? null] as const,
    () => {
      if (state.value && !matchesCurrentSession(state.value)) {
        state.value = null
      }
    },
    { immediate: true, flush: 'sync' },
  )

  const provisioning = computed<TelephonyProvisioningNotice | null>(() => {
    const notice = state.value
    if (!notice) return null
    if (!matchesCurrentSession(notice)) {
      state.value = null
      return null
    }
    return notice
  })

  function setProvisioning(notice: TelephonyProvisioningNotice) {
    if (!matchesCurrentSession(notice)) {
      state.value = null
      return
    }
    state.value = notice
  }

  function clearProvisioning() {
    state.value = null
  }

  return {
    provisioning,
    setProvisioning,
    clearProvisioning,
  }
}
