import type { InboxChannelWork } from '@liwan/contracts'
import type { InboxBoardChannel, InboxBoardGate } from './inboxBoardNodes'
import { boardChannelSource, inboxModuleOpen } from './inboxBoardNodes'
import { CHANNEL_KIND_FEATURE } from './inboxChannelKind'
import { useInboxAutomationChannels } from './useInboxAutomation'
import { useInboxChannels, useInboxChannelWork } from './useInboxSettings'

/** The channels the board can show: the ones of the working company whose kind's module is on. */
export const openChannels = <C extends Pick<InboxChannelWork, 'company_id' | 'kind'>>({ features, ownCompany }: Pick<InboxBoardGate, 'features' | 'ownCompany'>, channels: readonly C[]) =>
  channels.filter(({ company_id, kind }) => ownCompany(company_id) && inboxModuleOpen(features, CHANNEL_KIND_FEATURE[kind]))

/** The channels the board's picker offers, from the first list the user may read. */
export function useInboxBoardChannels(gate: InboxBoardGate) {
  const source = computed(() => boardChannelSource(gate))
  const lists = {
    work: useInboxChannelWork(() => source.value === 'work'),
    channels: useInboxChannels(() => source.value === 'channels'),
    automation: useInboxAutomationChannels(() => source.value === 'automation'),
  }
  const list = computed(() => (source.value ? lists[source.value] : null))
  const data = computed<InboxBoardChannel[] | undefined>(() => {
    if (!list.value) return []
    const items: (InboxBoardChannel & Pick<InboxChannelWork, 'company_id'>)[] | undefined = list.value.data.value?.items
    return items && openChannels(gate, items)
  })
  return { data, error: computed(() => list.value?.error.value ?? null), refetch: () => list.value?.refetch() }
}
