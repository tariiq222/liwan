import { hasFeature } from '../../modules/registry'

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
