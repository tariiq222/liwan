import type { InboxChannelKind } from '@liwan/contracts'
import { hasFeature } from '../../modules/registry'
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
export const useInboxTeamEnabled = () => useInboxFeature('inbox.team')
export const useInboxWhatsAppWritable = () => useInboxFeature('inbox.whatsapp', true)
export const useInboxTikTokWritable = () => useInboxFeature('inbox.tiktok', true)
export const useInboxTeamWritable = () => useInboxFeature('inbox.team', true)
export const useInboxFlowsEnabled = () => useInboxFeature('inbox.flows')
export const useInboxAutomationEnabled = () => useInboxFeature('inbox.automation')

/** Whether the tenant may still send on a channel of this kind; false while the kind is not known. */
export function useInboxChannelKindWritable(kind: () => InboxChannelKind | undefined) {
  const { me } = useMe()
  return computed(() => {
    const value = kind()
    return !!value && hasFeature(me.value, CHANNEL_KIND_FEATURE[value], true)
  })
}

/** Whether any channel kind is writable, so there is a channel the tenant may still connect. */
export function useInboxAnyKindWritable() {
  const { me } = useMe()
  return computed(() => Object.values(CHANNEL_KIND_FEATURE).some(feature => hasFeature(me.value, feature, true)))
}
