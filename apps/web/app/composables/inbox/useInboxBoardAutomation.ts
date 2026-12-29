import type { InboxChannelAutomation } from '@liwan/contracts'
import { computed } from 'vue'
import { automationToDraft, type automationBlockWrite } from './inboxAutomation'
import { useInboxAutomationChannels, useInboxChannelAutomation, useSaveInboxChannelAutomation } from './useInboxAutomation'
import { useInboxBoardDraft, useInboxBoardSettle } from './useInboxBoardDraft'

/** The picked channel and the draft of its automatic messages, which a panel saves one block at a time. */
export function useInboxBoardAutomation(channelId: () => number | null, readonly: () => boolean, onDirty: (dirty: boolean) => void, close: () => void) {
  const hydrated = useHydrated()
  const channels = useInboxAutomationChannels()
  const channel = computed(() => channels.data.value?.items.find(({ id }) => id === channelId()))
  const query = useInboxChannelAutomation(channelId)
  const { mutate: save, isPending } = useSaveInboxChannelAutomation(() => channelId()!)
  const { draft, dirty, reset } = useInboxBoardDraft(
    () => query.data.value, (automation: InboxChannelAutomation) => automationToDraft(automation), readonly, onDirty,
  )
  const { answer, cancel } = useInboxBoardSettle(reset, close)
  const off = computed(() => !hydrated.value || isPending.value || readonly())
  const error = computed(() => channels.error.value ?? query.error.value)
  const loaded = computed(() => !!draft.value && !!channel.value)
  const retry = () => { channels.refetch(); query.refetch() }
  function submit(write: ReturnType<typeof automationBlockWrite>) {
    if (off.value || !dirty.value || !write) return
    save(write, answer)
  }
  return { channel, query, draft, dirty, isPending, off, error, loaded, retry, submit, cancel }
}
