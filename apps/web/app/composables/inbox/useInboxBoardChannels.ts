import type { InboxChannelKind } from '@liwan/contracts'
import type { InboxBoardChannel, InboxBoardContext } from './inboxBoardNodes'
import { boardChannelSource, inboxModuleOpen } from './inboxBoardNodes'
import { CHANNEL_KIND_FEATURE } from './inboxChannelKind'
import { useInboxAutomationChannels } from './useInboxAutomation'
import { useInboxChannels, useInboxChannelWork } from './useInboxSettings'

/** The channels the board can show: the ones of a kind whose module is on. */
export const openChannels = <C extends { kind: InboxChannelKind }>(features: InboxBoardContext['features'], channels: readonly C[]) =>
  channels.filter(({ kind }) => inboxModuleOpen(features, CHANNEL_KIND_FEATURE[kind]))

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
    const items: InboxBoardChannel[] | undefined = list.value.data.value?.items
    return items && openChannels(gate.features, items)
  })
  return { data, error: computed(() => list.value?.error.value ?? null), refetch: () => list.value?.refetch() }
}
