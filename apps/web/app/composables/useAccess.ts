import { computed } from 'vue'
import { canReach, canView as canViewAs, mayDecide as identityMayDecide, personalIdentity } from '@/utils/accessPolicy'

export function useAccess() {
  const { me } = useMe()
  const capabilities = computed(() => (me.value as { capabilities?: string[] } | null)?.capabilities ?? [])
  const can = (capability: string) => canReach(me.value, capability)
  const canView = (capability: string) => canViewAs(me.value, capability)
  // The personal pages are served from the home company: their own checks follow the capabilities held there.
  const canPersonal = (capability: string, path?: string) => canReach(personalIdentity(me.value), capability, path)
  /** For a decision only a capability gates on the page; a record's own flags already say no to the support account. */
  const mayDecide = computed(() => identityMayDecide(me.value))
  return { can, canView, canPersonal, capabilities, mayDecide }
}
