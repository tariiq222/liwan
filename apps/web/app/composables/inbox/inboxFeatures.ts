import type { InboxChannelKind } from '@liwan/contracts'
import { hasFeature, moduleOpen, type FeatureAccess } from '../../modules/registry'
import { ApiError } from '../useApi'
import { CHANNEL_KIND_FEATURE } from './inboxChannelKind'

/**
 * Whether the tenant holds one Customer Messages sub-feature, so the screens that show it are offered at all. A module
 * switched off stays readable: every control that changes something asks for `write`, as the server does.
 */
export function useInboxFeature(feature: string, write = false) {
  const { me } = useMe()
  return computed(() => hasFeature(me.value, feature, write))
}

/** Whether the tenant may change anything in Customer Messages; without it the screens show and offer no write. */
export const useInboxWritable = () => useInboxFeature('inbox.enabled', true)

export const useInboxWhatsAppEnabled = () => useInboxFeature('inbox.whatsapp')
export const useInboxTikTokEnabled = () => useInboxFeature('inbox.tiktok')
export const useInboxWhatsAppWritable = () => useInboxFeature('inbox.whatsapp', true)
export const useInboxTikTokWritable = () => useInboxFeature('inbox.tiktok', true)
export const useInboxTeamWritable = () => useInboxFeature('inbox.team', true)
export const useInboxFlowsEnabled = () => useInboxFeature('inbox.flows')

/**
 * Whether a module is on, so that what belongs to it may be chosen for something new. What was stored with it stays
 * readable (`useInboxFeature`) after it is switched off.
 */
export function useInboxModuleOpen(feature: string) {
  const { me } = useMe()
  return computed(() => moduleOpen((key, level) => hasFeature(me.value, key, level), feature, 'inbox.enabled'))
}
export const useInboxFlowsOpen = () => useInboxModuleOpen('inbox.flows')
/** While it is off the inbox is one shared box: what still names a team has no effect, so no screen shows it. */
export const useInboxTeamOpen = () => useInboxModuleOpen('inbox.team')

/**
 * One shared box: the policy has the inbox without its team module. Automatic distribution then picks among all staff.
 * The server decides it by the policy, never by the lifecycle, so a read-only tenant is in it too.
 */
export const isSharedBox = (features: FeatureAccess) => features('inbox.enabled', 'included') && !features('inbox.team', 'included')

export function useInboxSharedBox() {
  const { me } = useMe()
  return computed(() => isSharedBox((key, level) => hasFeature(me.value, key, level)))
}

/** Whether the tenant may still send on a channel of this kind; false while the kind is not known. */
export function useInboxChannelKindWritable(kind: () => InboxChannelKind | undefined) {
  const { me } = useMe()
  return computed(() => {
    const value = kind()
    return !!value && hasFeature(me.value, CHANNEL_KIND_FEATURE[value], true)
  })
}

/**
 * Whether a module is off on a tenant that may otherwise write; false while the module is not known. A read-only tenant
 * (unpaid or expired) writes nothing at all and keeps its modules, so it is never told a module is off.
 */
export function useInboxModuleOff(feature: () => string | undefined) {
  const { me } = useMe()
  const writable = useInboxWritable()
  return computed(() => {
    const key = feature()
    return writable.value && !!key && !hasFeature(me.value, key, true)
  })
}

export function useInboxChannelKindOff(kind: () => InboxChannelKind | undefined) {
  return useInboxModuleOff(() => {
    const value = kind()
    return value && CHANNEL_KIND_FEATURE[value]
  })
}

/**
 * Tells whether a refused action was refused because the module of this kind went off while the screen was open. If so
 * the identity is read again, so every control of the screen follows the same answer.
 */
export function useInboxChannelRefusal(kind: () => InboxChannelKind | undefined) {
  const { refresh } = useMe()
  return (error: unknown) => {
    const value = kind()
    if (!value || !(error instanceof ApiError) || error.code !== 'feature_not_included' || error.details?.feature !== CHANNEL_KIND_FEATURE[value]) return false
    void refresh()
    return true
  }
}

/** Whether any channel kind is writable, so there is a channel the tenant may still connect. */
export function useInboxAnyKindWritable() {
  const { me } = useMe()
  return computed(() => Object.values(CHANNEL_KIND_FEATURE).some(feature => hasFeature(me.value, feature, true)))
}
