import type { InboxBoardChannel, InboxBoardContext } from './inboxBoardNodes'
import { boardChannelSource, inboxModuleOpen } from './inboxBoardNodes'
import { CHANNEL_KIND_FEATURE } from './inboxChannelKind'
import { useInboxAutomationChannels } from './useInboxAutomation'
import { useInboxChannels, useInboxChannelWork } from './useInboxSettings'

/** The channels the board's picker offers: the first list the user may read, without the kinds whose module is off. */
export function useInboxBoardChannels(gate: Pick<InboxBoardContext, 'features' | 'can'>) {
  const source = computed(() => boardChannelSource(gate))
  const lists = {
    work: useInboxChannelWork(() => source.value === 'work'),
    channels: useInboxChannels(() => source.value === 'channels'),
    automation: useInboxAutomationChannels(() => source.value === 'automation'),
  }
  const list = computed(() => (source.value ? lists[source.value] : null))
  const data = computed<InboxBoardChannel[] | undefined>(() => {
    if (!list.value) return []
    return list.value.data.value?.items.filter(channel => inboxModuleOpen(gate.features, CHANNEL_KIND_FEATURE[channel.kind]))
  })
  return { data, error: computed(() => list.value?.error.value ?? null), refetch: () => list.value?.refetch() }
}
