import { computed } from 'vue'
import type { Me } from '@liwan/contracts'

type TenantSections = { owner: string; switches: Record<string, boolean> }

/** Whose switches a map holds: one user in one company. */
export function sectionsOwner(userId: number, companyId: number): string {
  return `${userId}:${companyId}`
}

/** One entry per request: the switches of the identity that was read last, with that identity, so the server render and the client agree. */
function useTenantSectionsEntry() {
  return useState<TenantSections | null>('tenant-sections', () => null)
}

/**
 * The tenant's own switches for the optional sections of its applications (`<app>.<section>` to on/off), published by
 * the application that owns the settings and read through the identity (`useMe`). They are the current identity's
 * only: switches read for another user or company are never visible, whoever forgot to clear them. A section nobody
 * published for this identity is open: the server enforces every switch.
 */
export function useTenantSections() {
  const entry = useTenantSectionsEntry()
  const identity = useNuxtData<Me | null>('me').data
  return computed<Readonly<Record<string, boolean>>>(() => {
    const me = identity.value
    return me && entry.value?.owner === sectionsOwner(me.id, me.company.id) ? entry.value.switches : {}
  })
}

/**
 * The publishing side of `useTenantSections`. `record` stores the switches read for an owner (an empty map for a read
 * that failed, so it is not asked again); switches of the same owner accumulate, another owner's are dropped.
 */
export function useTenantSectionsRecord() {
  const entry = useTenantSectionsEntry()
  return {
    isRecorded: (owner: string) => entry.value?.owner === owner,
    record: (owner: string, switches: Record<string, boolean>) => {
      entry.value = { owner, switches: { ...(entry.value?.owner === owner ? entry.value.switches : {}), ...switches } }
    },
  }
}
