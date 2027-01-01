import { hasFeature } from '../modules/registry'
import { isVendorSupportSession, sessionCustomerCapabilities } from '../utils/customerCapabilities'
import { lockedApplicationView } from '../utils/lockedApplication'

const SITES_FEATURE = 'integrations.sites'
const SITES_HOME = '/settings/integrations'

/**
 * What this session may do with the company's websites. The route gate knows only the integrations capabilities, so the
 * website pages and cards read the plan's own `integrations.sites` here. Switched off, it can stay open for reading.
 */
export function useIntegrationSitesAccess() {
  const { me } = useMe()
  const { can } = useAccess()
  const included = computed(() => hasFeature(me.value, SITES_FEATURE))
  /** The props of `SubscriptionLockedApplication` while the plan closes websites at this level, else null. */
  const closed = (write: boolean) => computed(() => {
    if (!me.value || hasFeature(me.value, SITES_FEATURE, write)) return null
    const managesPlan = sessionCustomerCapabilities(me.value).includes('subscription.manage')
    const { cause, audience, dataPath } = lockedApplicationView(me.value, SITES_HOME, 'feature_not_included', managesPlan)
    return { application: null, cause, audience, dataPath, vendorSupport: isVendorSupportSession(me.value), heading: false }
  })
  return {
    included,
    canRead: computed(() => included.value && can('integrations.read')),
    canManage: computed(() => hasFeature(me.value, SITES_FEATURE, true) && can('integrations.manage')),
    closedToRead: closed(false),
    closedToWrite: closed(true),
  }
}
