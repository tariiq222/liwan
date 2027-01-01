import { hasFeature } from '../../modules/registry'
import { hasCapability } from '../../utils/accessPolicy'
import type { InboxBoardGate } from './inboxBoardNodes'

/** What the tenant holds and what the user may do, asked apart: a read-only tenant still shows its managers what they manage. */
export function useInboxBoardGate(): InboxBoardGate {
  const { me } = useMe()
  return {
    features: (key, write = false) => hasFeature(me.value, key, write),
    can: capability => hasCapability(me.value, capability),
    ownCompany: companyId => companyId === me.value?.company.id,
  }
}
