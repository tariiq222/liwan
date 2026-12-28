<script setup lang="ts">
import { ChatMessageListSchema, type ChatMessage } from '@liwan/contracts'
import { createReadPosition } from './readPosition'
import ChatAttachment from '@/components/chat/ChatAttachment.vue'
import { ApiError } from '@/composables/useApi'
import { chatDeletedBatch } from '@/composables/useBus'
import { formatDate, formatTime } from '@liwan/ui/app/utils/formatDate'
import { avatarProps } from '@liwan/ui/app/utils/avatarTone'
import {
  applyDeleteResult,
  dropMessage,
  CHAT_PAGE_SIZE,
  CHAT_REACTIONS,
  isFatalChatStatus,
  mergeMessages,
  messageDayKey,
  needsMessageCatchUp,
  visibleReadMessageId,
} from '@/utils/chatState'

const props = defineProps<{
  conversationId: number
  pendingBody?: string
  denied?: boolean
  peerSeenMessageId?: number | null
  direct?: boolean
  q?: string
  /** Only the reader's starred messages: the list's Starred filter applied to the open thread. */
  starred?: boolean
  /** False for a read-only tenant: no write action is offered and nothing is marked read. */
  writable?: boolean
}>()
const emit = defineEmits<{ denied: []; reply: [ChatMessage] }>()
const { t, locale } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const toast = useToast()
const { $api } = useApi()
// Another participant removed a message for good: the refetch cannot say so, the event does.
watch(chatDeletedBatch, (batch) => {
  for (const event of batch) {
    if (event.conversationId === props.conversationId) items.value = dropMessage(items.value, event.messageId)
  }
})
const { data, dataUpdatedAt, isFetching, isError, error, refetch } = useChatMessages(() => props.conversationId, {}, () => props.q || '', () => props.starred === true)
const { mutateAsync: markRead } = useMarkChatRead(() => props.conversationId)
let historyGeneration = 0
const readContext = () => `${props.conversationId}:${me.value?.company.id}:${me.value?.id}`
function newReadPosition() {
  const generation = historyGeneration
  const context = readContext()
  return createReadPosition(markRead, Date.now, () => generation === historyGeneration && context === readContext())
}
let acknowledgeRead = newReadPosition()
let historyRequest: AbortController | null = null
let olderRequest: AbortController | null = null
let polling = false
const { mutateAsync: patchMessage } = usePatchChatMessage(() => props.conversationId)
const { mutateAsync: removeMessage } = useDeleteChatMessage(() => props.conversationId)
const { mutateAsync: reactMessage } = useReactChatMessage(() => props.conversationId)
const { mutateAsync: pinMessage } = usePinChatMessage(() => props.conversationId)
const { mutateAsync: starMessage } = useStarChatMessage(() => props.conversationId)
const editingId = ref<number | null>(null)
const editDraft = ref('')
const confirmingDelete = ref<number | null>(null)
const busyId = ref<number | null>(null)
const items = ref<ChatMessage[]>([])
const scroller = ref<HTMLElement | null>(null)
const stickToEnd = ref(true)
const loadingOlder = ref(false)
const hasOlder = ref(false)
const olderError = ref<string | null>(null)
const hasLoaded = ref(false)
const jumpCount = ref(0)
const sealed = ref(false)

const timeFmt = { format: (value: Date) => formatTime(value) }

const rows = computed(() => {
  const out: Array<{ kind: 'day'; key: string } | { kind: 'message'; item: ChatMessage }> = []
  let lastDay = ''
  for (const item of items.value) {
    const day = messageDayKey(item.created_at)
    if (day !== lastDay) {
      out.push({ kind: 'day', key: day })
      lastDay = day
    }
    out.push({ kind: 'message', item })
  }
  return out
})

watch([() => props.conversationId, () => props.q, () => props.starred, () => me.value?.id, () => me.value?.company.id], () => {
  acknowledgeRead.dispose()
  historyGeneration++
  historyRequest?.abort()
  olderRequest?.abort()
  historyRequest = null
  polling = false
  loadingOlder.value = false
  hasOlder.value = false
  olderError.value = null
  hasLoaded.value = false
  acknowledgeRead = newReadPosition()
  items.value = []
  stickToEnd.value = true
  jumpCount.value = 0
  sealed.value = false
  editingId.value = null
  confirmingDelete.value = null
}, { flush: 'sync' })

watch([() => data.value?.items, dataUpdatedAt], async ([incoming]) => {
  if (!incoming || sealed.value) return
  hasLoaded.value = true
  const ownGeneration = historyGeneration
  const lastKnown = items.value.at(-1)?.id
  // A latest page can skip more than a page of messages after a disconnect.
  // Fill that gap before merging it; the query owns the only periodic timer.
  if (lastKnown && incoming.length >= CHAT_PAGE_SIZE && incoming[0]!.id > lastKnown && !await pollNewer()) return
  if (ownGeneration !== historyGeneration || sealed.value) return
  const mode = items.value.length ? 'newer' : 'replace'
  const previousHeight = scroller.value?.scrollHeight ?? 0
  const previousTop = scroller.value?.scrollTop ?? 0
  const knownIds = new Set(items.value.map(item => item.id))
  items.value = mergeMessages(items.value, incoming, mode)
  if (mode === 'replace') {
    const total = data.value?.total
    hasOlder.value = total !== undefined ? total > items.value.length : incoming.length >= CHAT_PAGE_SIZE
  }
  if (mode === 'newer' && !stickToEnd.value) {
    jumpCount.value += new Set(incoming.filter(item => !knownIds.has(item.id)).map(item => item.id)).size
  }
  await nextTick()
  if (ownGeneration !== historyGeneration || !scroller.value) return
  if (mode === 'replace' || stickToEnd.value) {
    scroller.value.scrollTop = scroller.value.scrollHeight
  } else {
    scroller.value.scrollTop = previousTop + (scroller.value.scrollHeight - previousHeight)
  }
  void maybeMarkRead()
})

watch(error, (value) => {
  if (value) hasLoaded.value = true
  if (value instanceof ApiError && isFatalChatStatus(value.status)) seal()
})

function seal() {
  acknowledgeRead.dispose()
  sealed.value = true
  historyRequest?.abort()
  olderRequest?.abort()
  items.value = []
  jumpCount.value = 0
  emit('denied')
}

function onScroll() {
  if (!scroller.value) return
  const remaining = scroller.value.scrollHeight - scroller.value.scrollTop - scroller.value.clientHeight
  stickToEnd.value = remaining < 48
  if (stickToEnd.value) jumpCount.value = 0
  void maybeMarkRead()
}

async function restoreScroll(kind: 'older' | 'bottom') {
  await nextTick()
  if (!scroller.value) return
  if (kind === 'bottom') scroller.value.scrollTop = scroller.value.scrollHeight
}

async function loadOlder() {
  const oldest = items.value[0]
  if (!oldest || loadingOlder.value || sealed.value) return
  loadingOlder.value = true
  olderError.value = null
  const ownGeneration = historyGeneration
  const conversationId = props.conversationId
  const previousHeight = scroller.value?.scrollHeight ?? 0
  const previousCount = items.value.length
  const controller = new AbortController()
  olderRequest = controller
  try {
    const page = await $api(`/api/v1/chat/conversations/${conversationId}/messages`, {
      signal: controller.signal,
      query: { limit: CHAT_PAGE_SIZE, before: oldest.id, q: props.q || undefined, ...(props.starred ? { starred: '1' } : {}) },
      schema: ChatMessageListSchema,
    })
    if (ownGeneration !== historyGeneration || sealed.value) return
    items.value = mergeMessages(items.value, page.items, 'older')
    hasOlder.value = page.items.length >= CHAT_PAGE_SIZE && items.value.length > previousCount
    await nextTick()
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight - previousHeight
  } catch (value) {
    if (ownGeneration === historyGeneration) {
      if (value instanceof ApiError && isFatalChatStatus(value.status)) seal()
      else if (!controller.signal.aborted && !(value instanceof Error && value.name === 'AbortError')) {
        const message = value instanceof ApiError ? value.message : t('chat.loadOlderFailed')
        olderError.value = message
        toast.add({ title: message, color: 'error' })
      }
    }
  } finally {
    if (ownGeneration === historyGeneration) { loadingOlder.value = false; olderRequest = null }
  }
}

async function pollNewer(): Promise<boolean> {
  if (polling || sealed.value || props.denied || document.visibilityState !== 'visible') return false
  const last = items.value.at(-1)?.id
  if (!last) return true
  polling = true
  const ownGeneration = historyGeneration
  const conversationId = props.conversationId
  const controller = new AbortController()
  historyRequest = controller
  try {
    let after = last
    const beforeCount = items.value.length
    for (;;) {
      const page = await $api(`/api/v1/chat/conversations/${conversationId}/messages`, {
        signal: controller.signal,
        query: { limit: CHAT_PAGE_SIZE, after, q: props.q || undefined, ...(props.starred ? { starred: '1' } : {}) },
        schema: ChatMessageListSchema,
      })
      if (controller.signal.aborted || ownGeneration !== historyGeneration || sealed.value) return false
      items.value = mergeMessages(items.value, page.items, 'newer')
      if (!needsMessageCatchUp(after, page.items)) break
      const next = page.items.at(-1)?.id
      if (!next || next === after) break
      after = next
    }
    const added = items.value.length - beforeCount
    if (added && !stickToEnd.value) jumpCount.value += added
    else if (stickToEnd.value) await restoreScroll('bottom')
    if (added) void maybeMarkRead()
    return true
  } catch (value) {
    if (ownGeneration === historyGeneration && value instanceof ApiError && isFatalChatStatus(value.status)) seal()
    return false
  } finally {
    if (ownGeneration === historyGeneration) { polling = false; historyRequest = null }
  }
}

function visibleIds(): number[] {
  if (!scroller.value) return []
  const root = scroller.value.getBoundingClientRect()
  const ids: number[] = []
  for (const node of scroller.value.querySelectorAll('[data-message-id]')) {
    const box = node.getBoundingClientRect()
    if (box.bottom > root.top && box.top < root.bottom) {
      const id = Number((node as HTMLElement).dataset.messageId)
      if (Number.isInteger(id)) ids.push(id)
    }
  }
  return ids
}

async function maybeMarkRead() {
  if (sealed.value || !props.writable || typeof document === 'undefined') return
  const ownGeneration = historyGeneration
  const acknowledge = acknowledgeRead
  await nextTick()
  if (ownGeneration !== historyGeneration || sealed.value || !props.writable) return
  const target = visibleReadMessageId({
    tabVisible: typeof document !== 'undefined' && document.visibilityState === 'visible',
    pageVisible: typeof document !== 'undefined' && document.hasFocus(),
    visibleIds: visibleIds(),
  })
  if (!target) return
  try {
    await acknowledge(target)
  } catch (value) {
    if (ownGeneration === historyGeneration && value instanceof ApiError && isFatalChatStatus(value.status)) seal()
  }
}

function jumpToLatest() {
  stickToEnd.value = true
  jumpCount.value = 0
  void restoreScroll('bottom')
  void maybeMarkRead()
}

async function applyMessage(next: ChatMessage) {
  items.value = items.value.flatMap(item => item.id !== next.id ? [item] : props.starred && !next.starred ? [] : [next])
}

async function runMessageAction(item: ChatMessage, work: () => Promise<ChatMessage>) {
  if (busyId.value) return false
  busyId.value = item.id
  try {
    await applyMessage(await work())
    return true
  } catch (value) {
    if (value instanceof ApiError && isFatalChatStatus(value.status)) seal()
    else toast.add({ title: value instanceof ApiError ? value.message : t('chat.actionFailed'), color: 'error' })
    return false
  } finally {
    busyId.value = null
  }
}

async function saveEdit(item: ChatMessage) {
  if (!editDraft.value.trim()) return
  if (await runMessageAction(item, () => patchMessage({ messageId: item.id, body: editDraft.value }))) {
    editingId.value = null
  }
}

function onEditKeydown(event: KeyboardEvent, item: ChatMessage) {
  if (event.key === 'Escape') {
    event.preventDefault()
    editingId.value = null
  } else if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void saveEdit(item)
  }
}

function messageMenuItems(item: ChatMessage) {
  const primary = [
    { label: t(item.starred ? 'chat.unstar' : 'chat.star'), icon: 'i-lucide-star', onSelect: () => { void runMessageAction(item, () => starMessage(item.id)) } },
    { label: item.pinned ? t('chat.unpin') : t('chat.pin'), icon: 'i-lucide-pin', onSelect: () => { void runMessageAction(item, () => pinMessage({ messageId: item.id, pinned: !item.pinned })) } },
  ]
  if (item.author.id !== me.value?.id) return [primary]
  return [
    primary,
    [
      { label: t('chat.edit'), icon: 'i-lucide-pencil', onSelect: () => { editingId.value = item.id; editDraft.value = item.body } },
      { label: t('chat.delete'), icon: 'i-lucide-trash-2', color: 'error' as const, onSelect: () => { confirmingDelete.value = item.id } },
    ],
  ]
}

// The company decides what a delete leaves: a cleared row comes back with the answer, a removed message is dropped here.
async function deleteMessage(item: ChatMessage) {
  if (busyId.value) return
  busyId.value = item.id
  try {
    const result = await removeMessage(item.id)
    items.value = applyDeleteResult(items.value, item.id, result)
    confirmingDelete.value = null
  } catch (value) {
    if (value instanceof ApiError && isFatalChatStatus(value.status)) seal()
    else toast.add({ title: value instanceof ApiError ? value.message : t('chat.actionFailed'), color: 'error' })
  } finally {
    busyId.value = null
  }
}

function onVisibility() {
  if (document.visibilityState === 'hidden') return
  void maybeMarkRead()
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener('focus', onVisibility)
})
onBeforeUnmount(() => {
  acknowledgeRead.dispose()
  historyGeneration++
  historyRequest?.abort()
  olderRequest?.abort()
})
onUnmounted(() => {
  document.removeEventListener('visibilitychange', onVisibility)
  window.removeEventListener('focus', onVisibility)
})

watch(() => props.denied, (value) => { if (value) seal() })
</script>

<template>
  <div class="relative flex min-h-0 flex-1 flex-col">
    <div v-if="hasOlder && items.length && !sealed" class="flex justify-center p-2">
      <UButton type="button" color="neutral" variant="ghost" size="sm" :loading="loadingOlder" :disabled="!hydrated || isFetching || loadingOlder || sealed" :label="t('chat.loadOlder')" @click="loadOlder" />
    </div>
    <UAlert v-if="olderError && !sealed" role="alert" color="error" variant="subtle" class="mx-4 mt-2" :title="olderError">
      <template #actions>
        <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="!hydrated || loadingOlder" :label="t('app.retry')" @click="loadOlder" />
      </template>
    </UAlert>
    <SharedErrorState v-if="isError && !items.length" :error="error" :title="t('chat.unavailable')" class="m-4" @retry="refetch()" />
    <SharedEmptyState v-else-if="sealed && !items.length" icon="i-lucide-lock" :title="t('chat.unavailable')" class="m-4" />
    <div v-else-if="(!hydrated || (isFetching && !hasLoaded)) && !items.length" class="p-4">
      <SharedLoadingSkeleton :count="4" />
    </div>
    <SharedEmptyState
      v-else-if="!items.length && !pendingBody"
      :icon="q || starred ? 'i-lucide-filter-x' : 'i-lucide-messages-square'"
      :title="t(q ? 'chat.emptySearchMessages' : starred ? 'chat.emptyStarredMessages' : 'chat.emptyThread')"
      :description="q || starred ? undefined : t('chat.emptyThreadHint')"
      class="m-4"
    />
    <div v-else ref="scroller" class="liwan-chat-scroller min-h-0 flex-1 overflow-y-auto px-4 py-2" data-testid="chat-scroller" @scroll="onScroll">
      <ol class="flex flex-col gap-1">
        <template v-for="row in rows" :key="row.kind === 'day' ? row.key : row.item.id">
          <li v-if="row.kind === 'day'" class="liwan-chat-day">{{ formatDate(row.key) }}</li>
          <li v-else-if="row.item.notice" :data-message-id="row.item.id" class="liwan-chat-day" data-testid="chat-notice">
            {{ t('chat.memberRemovedNotice', { actor: row.item.author.name, name: row.item.notice.user.name }) }}
          </li>
          <li
            v-else
            :data-message-id="row.item.id"
            class="liwan-chat-row flex max-w-[min(100%,28rem)] flex-col gap-1"
            :class="row.item.author.id === me?.id ? 'ms-auto items-end' : 'me-auto items-start'"
          >
            <span v-if="!direct && row.item.author.id !== me?.id" class="flex items-center gap-2 px-1 text-xs font-medium text-muted">
              <UAvatar v-bind="avatarProps(row.item.author.name, row.item.author.id)" size="xs" />
              <span>{{ row.item.author.name }}</span>
            </span>
            <div
              class="liwan-chat-bubble max-w-full text-start text-sm whitespace-pre-wrap break-words"
              :data-out="row.item.author.id === me?.id"
            >
              <p v-if="row.item.parent" class="mb-1 border-s-2 ps-2 text-xs opacity-80">{{ row.item.parent.author.name }}: {{ row.item.parent.body }}</p>
              <template v-if="editingId === row.item.id">
                <UTextarea v-model="editDraft" :rows="2" :aria-label="t('chat.editMessage')" :disabled="!hydrated || busyId === row.item.id" class="w-full" @keydown="onEditKeydown($event, row.item)" />
                <div class="mt-2 flex gap-2">
                  <UButton type="button" size="sm" :loading="busyId === row.item.id" :disabled="!hydrated || busyId === row.item.id || !editDraft.trim()" :label="t('chat.save')" @click="saveEdit(row.item)" />
                  <UButton type="button" size="sm" color="neutral" variant="outline" :disabled="!hydrated || busyId === row.item.id" :label="t('app.cancel')" @click="editingId = null" />
                </div>
              </template>
              <p v-else-if="row.item.deleted" class="italic opacity-70" data-testid="chat-message-deleted">{{ t('chat.deletedMessage') }}</p>
              <template v-else>
                {{ row.item.body }}
                <span v-if="row.item.edited" class="ms-1 text-xs opacity-70">{{ t('chat.edited') }}</span>
                <span v-if="row.item.starred" class="ms-1 text-xs opacity-70" data-testid="chat-message-starred">{{ t('chat.filterStarred') }}</span>
                <span v-if="row.item.pinned" class="ms-1 text-xs opacity-70">{{ t('chat.pinned') }}</span>
              </template>
              <div v-if="row.item.attachments.length" class="mt-2 flex flex-col gap-1">
                <ChatAttachment v-for="attachment in row.item.attachments" :key="attachment.id" :attachment="attachment" />
              </div>
              <div v-if="row.item.reactions.length" class="mt-1 flex flex-wrap gap-1">
                <UButton
                  v-for="reaction in row.item.reactions"
                  :key="reaction.content"
                  type="button"
                  color="neutral"
                  :variant="reaction.me ? 'soft' : 'ghost'"
                  size="xs"
                  :aria-pressed="reaction.me"
                  :disabled="!hydrated || busyId === row.item.id || !props.writable"
                  @click="props.writable && runMessageAction(row.item, () => reactMessage({ messageId: row.item.id, content: reaction.content, action: reaction.me ? 'remove' : 'add' }))"
                  :label="`${reaction.content} ${reaction.count}`"
                />
              </div>
              <p class="liwan-chat-bubble-meta">
                <time>{{ timeFmt.format(new Date(row.item.created_at)) }}</time>
                <span v-if="direct && row.item.author.id === me?.id">{{ peerSeenMessageId && row.item.id <= peerSeenMessageId ? t('chat.seen') : t('chat.sent') }}</span>
              </p>
            </div>
            <div v-if="props.writable && !row.item.deleted" class="liwan-chat-msg-actions flex flex-wrap items-center gap-1 text-xs text-muted">
              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                size="xs"
                icon="i-lucide-reply"
                class="liwan-touch-target pointer-coarse:min-h-11"
                :disabled="!hydrated || busyId === row.item.id"
                :label="t('chat.reply')"
                @click="emit('reply', row.item)"
              />
              <UPopover :content="{ align: row.item.author.id === me?.id ? 'end' : 'start' }">
                <UButton
                  type="button"
                  color="neutral"
                  variant="ghost"
                  size="xs"
                  square
                  icon="i-lucide-smile-plus"
                  class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11"
                  :aria-label="t('chat.react')"
                  :disabled="!hydrated || busyId === row.item.id"
                />
                <template #content="{ close }">
                  <div class="flex items-center gap-1 p-1">
                    <UButton
                      v-for="emoji in CHAT_REACTIONS"
                      :key="emoji"
                      type="button"
                      color="neutral"
                      variant="ghost"
                      size="xs"
                      square
                      class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11"
                      :disabled="!hydrated || busyId === row.item.id"
                      :label="emoji"
                      @click="runMessageAction(row.item, () => reactMessage({ messageId: row.item.id, content: emoji, action: 'add' })); close()"
                    />
                  </div>
                </template>
              </UPopover>
              <UDropdownMenu :items="messageMenuItems(row.item)" :content="{ align: row.item.author.id === me?.id ? 'end' : 'start' }">
                <UButton
                  type="button"
                  color="neutral"
                  variant="ghost"
                  size="xs"
                  square
                  icon="i-lucide-ellipsis"
                  class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11"
                  :aria-label="t('chat.moreActions')"
                  :disabled="!hydrated || busyId === row.item.id"
                />
              </UDropdownMenu>
            </div>
            <SharedInlineConfirm
              v-if="confirmingDelete === row.item.id"
              class="w-full"
              :title="t('chat.deleteConfirmTitle')"
              :confirm-label="t('chat.confirmDelete')"
              :pending="busyId === row.item.id"
              :disabled="!hydrated || busyId === row.item.id"
              @confirm="deleteMessage(row.item)"
              @cancel="confirmingDelete = null"
            />
          </li>
        </template>
        <li v-if="pendingBody" class="ms-auto flex max-w-[min(100%,24rem)] flex-col items-end gap-1" data-testid="chat-pending">
          <div class="liwan-chat-bubble max-w-full text-start text-sm whitespace-pre-wrap break-words" data-out="true">{{ pendingBody }}</div>
          <p class="text-xs text-muted">{{ t('chat.pending') }}</p>
        </li>
      </ol>
    </div>
    <div v-if="jumpCount" class="pointer-events-none absolute inset-x-0 bottom-3 z-10 flex justify-center px-4">
      <UButton type="button" size="sm" class="pointer-events-auto shadow-md" icon="i-lucide-arrow-down" :disabled="!hydrated" data-testid="chat-jump-latest" :label="t('chat.jumpLatest', { count: jumpCount }, jumpCount)" @click="jumpToLatest" />
    </div>
  </div>
</template>
