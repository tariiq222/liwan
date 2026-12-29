import { hasFeature } from '../../modules/registry'

/** Whether the tenant holds one Customer Messages sub-feature, so the screens that act on it are offered at all. */
export function useInboxFeature(feature: string) {
  const { me } = useMe()
  return computed(() => hasFeature(me.value, feature))
}

/** Whether the tenant may change anything in Customer Messages; without it the screens show and offer no write. */
export function useInboxWritable() {
  const { me } = useMe()
  return computed(() => hasFeature(me.value, 'inbox.enabled', true))
}

export const useInboxWhatsAppEnabled = () => useInboxFeature('inbox.whatsapp')
export const useInboxTikTokEnabled = () => useInboxFeature('inbox.tiktok')
export const useInboxTeamEnabled = () => useInboxFeature('inbox.team')
export const useInboxFlowsEnabled = () => useInboxFeature('inbox.flows')
export const useInboxAutomationEnabled = () => useInboxFeature('inbox.automation')
