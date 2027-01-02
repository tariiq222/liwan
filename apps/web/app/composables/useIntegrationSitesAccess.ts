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
  const { t } = useI18n()
  const included = computed(() => hasFeature(me.value, SITES_FEATURE))
  const writable = computed(() => hasFeature(me.value, SITES_FEATURE, true))
  /** The props of `SubscriptionLockedApplication` while the plan closes websites at this level, else null. */
  const closed = (write: boolean) => computed(() => {
    if (!me.value || hasFeature(me.value, SITES_FEATURE, write)) return null
    const managesPlan = sessionCustomerCapabilities(me.value).includes('subscription.manage')
    const { cause, audience, dataPath } = lockedApplicationView(me.value, SITES_HOME, 'feature_not_included', managesPlan)
    return { application: t('integrations.sites.featureName'), cause, audience, dataPath, vendorSupport: isVendorSupportSession(me.value), heading: false }
  })
  return {
    included,
    canRead: computed(() => included.value && can('integrations.read')),
    canManage: computed(() => writable.value && can('integrations.manage')),
    /** Websites are switched off and only kept for reading. A tenant that may write nothing is told so by the shell. */
    keptForReading: computed(() => included.value && !writable.value && !me.value?.platform?.read_only),
    closedToRead: closed(false),
    closedToWrite: closed(true),
  }
}
