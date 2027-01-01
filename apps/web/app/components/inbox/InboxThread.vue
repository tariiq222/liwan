<script setup lang="ts">
import { useMediaQuery } from '@vueuse/core'
import { useInboxProviderError } from '@/composables/inbox/inboxProviderError'
import type { InboxChannelKind, InboxMessage } from '@liwan/contracts'
import { useInboxChannelKindWritable, useInboxChannelRefusal } from '@/composables/inbox/inboxFeatures'
import { useInboxMessages, useReactToInboxMessage, useRetryInboxMessage } from '@/composables/inbox/useInbox'
import { DELIVERY_ICON, inboxDayKey } from '@/composables/inbox/inboxPresentation'
import { INBOX_REACTION_EMOJIS } from '@/composables/inbox/inboxReactions'
import { windowClosedErrorKey } from '@/composables/inbox/inboxWindow'

// The message thread of one conversation, oldest first. Inbound messages sit at the start of the line, replies at the
// end, internal notes are a full-width tinted block that is never sent to the customer. Inside the reply window an agent
// can quote a message (the `reply` event) and react to it with an emoji; the customer's reaction shows beside it. A kind
// whose module is off keeps the history and offers no quote, reaction or retry.
const props = defineProps<{ conversationId: number; channelId?: number; channelKind?: InboxChannelKind; channelProvider?: 'twilio'; canReply: boolean; windowOpen: boolean }>()
const emit = defineEmits<{ reply: [target: { id: number; preview: string }] }>()
const { t, locale } = useI18n()
const { providerText } = useInboxProviderError()
const hydrated = useHydrated()
const kindWritable = useInboxChannelKindWritable(() => props.channelKind)
const channelRefused = useInboxChannelRefusal(() => props.channelKind)
const toast = useToast()
const { items, isLoading, isError, error, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInboxMessages(() => props.conversationId)
const { mutate: retry, isPending: retrying, variables: retryingId } = useRetryInboxMessage(() => props.conversationId)
const { mutate: react } = useReactToInboxMessage(() => props.conversationId)
const scroller = ref<HTMLElement | null>(null)
const highlightedId = ref<number | null>(null)
const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
let disposed = false
let quoteRequest = 0
let highlightTimer: ReturnType<typeof setTimeout> | undefined
const pendingLayouts = new Set<() => void>()
// How close to the bottom (px) the agent still counts as following the conversation.
const NEAR_BOTTOM_PX = 120
const nearBottom = ref(true)
const hasNewMessages = ref(false)
let justOpened = true
function clearHighlight() {
  if (highlightTimer !== undefined) clearTimeout(highlightTimer)
  highlightTimer = undefined
  highlightedId.value = null
}
watch(() => props.conversationId, () => {
  quoteRequest += 1
  clearHighlight()
  justOpened = true
  nearBottom.value = true
  hasNewMessages.value = false
}, { flush: 'sync' })
onScopeDispose(() => {
  disposed = true
  quoteRequest += 1
  clearHighlight()
  for (const finish of pendingLayouts) finish()
})
const timeFormat = computed(() => new Intl.DateTimeFormat(locale.value, { hour: 'numeric', minute: '2-digit' }))
const dayFormat = computed(() => new Intl.DateTimeFormat(locale.value, { weekday: 'long', day: 'numeric', month: 'long' }))

type Row = { kind: 'day'; key: string } | { kind: 'message'; item: InboxMessage }
const rows = computed<Row[]>(() => {
  const result: Row[] = []
  let day = ''
  for (const item of items.value) {
    // The viewer's day is known only in the browser: the server render and the first client render draw no separator.
    const key = hydrated.value ? inboxDayKey(item.created_at) : ''
    if (key !== day) {
      day = key
      result.push({ kind: 'day', key })
    }
    result.push({ kind: 'message', item })
  }
  return result
})

// A new message follows to the bottom when the conversation was just opened, the agent is already near the bottom, or the
// message is the agent's own: a reply or an internal note they wrote. Otherwise the reading position stays and a chip offers the jump.
const isOwnMessage = (message: InboxMessage | undefined) =>
  message?.direction === 'out' ? !message.automated : message?.direction === 'note' && message.author !== null
function onScroll() {
  const element = scroller.value
  if (!element) return
  nearBottom.value = element.scrollHeight - element.scrollTop - element.clientHeight <= NEAR_BOTTOM_PX
  if (nearBottom.value) hasNewMessages.value = false
}
function showNewest() {
  hasNewMessages.value = false
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: reducedMotion.value ? 'instant' : 'smooth' })
}
const newestId = computed(() => items.value.at(-1)?.id)
watch(newestId, async (id, previousId) => {
  const conversation = props.conversationId
  const newest = items.value.at(-1)
  const follow = justOpened || previousId === undefined || nearBottom.value || isOwnMessage(newest)
  justOpened = false
  if (!follow) {
    hasNewMessages.value = true
    return
  }
  hasNewMessages.value = false
  await nextTick()
  const element = scroller.value
  if (disposed || !element || props.conversationId !== conversation) return
  element.scrollTo({ top: element.scrollHeight })
  await afterMessageLayout()
  if (!disposed && props.conversationId === conversation && scroller.value === element && newestId.value === id) element.scrollTo({ top: element.scrollHeight })
}, { immediate: true, flush: 'post' })

function loadOlder() {
  void fetchNextPage()
}
/** The title of a refused retry: the closed-window line of the conversation's kind when it names that reason
 * (the kinds share the reason but not the sentence), else the message the refusal carried. */
const retryErrorTitle = (e: unknown) => {
  const key = windowClosedErrorKey(e, props.channelKind)
  return key ? t(key) : e instanceof Error ? e.message : t('errors.generic')
}
function retryMessage(id: number) {
  retry(id, { onError: e => { if (!channelRefused(e)) toast.add({ title: retryErrorTitle(e), color: 'error' }) } })
}
const loadedIds = computed(() => new Set(items.value.map(item => item.id)))
// Only a message WhatsApp knows can be quoted or reacted to: every inbound one, and an outbound one once sent.
const PROVIDER_STATES = new Set<InboxMessage['delivery_state']>(['received', 'sent', 'delivered', 'read'])
const canAct = (item: InboxMessage) => kindWritable.value && props.channelProvider !== 'twilio' && props.canReply && props.windowOpen && item.direction !== 'note' && PROVIDER_STATES.has(item.delivery_state)

function quote(item: InboxMessage) {
  emit('reply', { id: item.id, preview: (item.body || t(`inbox.kinds.${item.kind}`)).slice(0, 80) })
}
function pickReaction(item: InboxMessage, emoji: string) {
  react({ messageId: item.id, emoji: item.reactions.agent === emoji ? '' : emoji }, { onError: e => { if (!channelRefused(e)) toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }) } })
}
// The quoted message is scrolled to and flashed when it is loaded; an older one that is not loaded stays a plain quote.
// Native offscreen containment initially uses estimated row heights. One paint
// resolves the revealed subtree; the following frame can align its real bounds.
function afterMessageLayout() {
  return new Promise<void>(resolve => {
    let frame = requestAnimationFrame(() => { frame = requestAnimationFrame(finish) })
    function finish() {
      cancelAnimationFrame(frame)
      pendingLayouts.delete(finish)
      resolve()
    }
    pendingLayouts.add(finish)
  })
}
async function showQuoted(id: number) {
  const request = ++quoteRequest
  const conversation = props.conversationId
  clearHighlight()
  const element = scroller.value
  const target = element?.querySelector(`[data-message-id="${id}"]`)
  if (disposed || !target) return
  target.scrollIntoView({ block: 'center', behavior: 'instant' })
  await afterMessageLayout()
  if (disposed || props.conversationId !== conversation || request !== quoteRequest || scroller.value !== element || !element?.contains(target)) return
  target.scrollIntoView({ block: 'center', behavior: reducedMotion.value ? 'instant' : 'smooth' })
  highlightedId.value = id
  highlightTimer = setTimeout(clearHighlight, 1600)
}
// A link such as /inbox/5?message=17 (from a form answer) scrolls to that message once it is loaded.
const route = useRoute()
const linkedMessage = computed(() => {
  const value = Number(Array.isArray(route.query.message) ? route.query.message[0] : route.query.message)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
watch([linkedMessage, loadedIds], async ([id, loaded]) => {
  if (id === null || !loaded.has(id)) return
  await nextTick()
  showQuoted(id)
}, { immediate: true, flush: 'post' })
const deliveryLabel = (item: InboxMessage) => t(`inbox.delivery.${item.delivery_state}`)
</script>

<template>
  <div class="relative flex min-h-0 flex-1 flex-col">
    <SharedErrorState v-if="isError && !items.length" :error="error" class="m-4" @retry="refetch()" />
    <SharedLoadingSkeleton v-else-if="isLoading" class="m-4" />
    <SharedEmptyState icon="i-lucide-message-square" v-else-if="!items.length" :title="t('inbox.thread.empty')" class="m-4" />
    <div v-else ref="scroller" class="liwan-thin-scroll min-h-0 flex-1 overflow-y-auto bg-(--liwan-sidebar) px-4 py-5 md:px-6 dark:bg-(--liwan-canvas)" data-testid="inbox-thread-scroller" @scroll.passive="onScroll">
      <div v-if="hasNextPage" class="flex justify-center p-2">
        <UButton type="button" color="neutral" variant="ghost" size="sm" :disabled="!hydrated || isFetchingNextPage" :label="t('inbox.thread.loadOlder')" @click="loadOlder" />
      </div>
      <ol class="mx-auto flex w-full max-w-4xl flex-col gap-3" :aria-label="t('inbox.thread.label')">
        <template v-for="row in rows" :key="row.kind === 'day' ? row.key : row.item.id">
          <li v-if="row.kind === 'day'" class="my-2 flex justify-center"><time :datetime="row.key" class="rounded-inner bg-default px-3 py-1 text-xs font-medium text-muted ring-1 ring-default">{{ dayFormat.format(new Date(`${row.key}T12:00:00`)) }}</time></li>
          <li
            v-else
            :data-message-id="row.item.id"
            :data-direction="row.item.direction"
            class="group flex flex-col gap-1 supports-[(content-visibility:auto)_and_(contain-intrinsic-block-size:auto_1px)_and_(overflow-clip-margin:1px)]:[content-visibility:auto] [contain-intrinsic-block-size:auto_var(--liwan-row-h)] [overflow-clip-margin:var(--liwan-subcard-pad)] print:[content-visibility:visible]"
            :class="row.item.direction === 'out' ? 'ms-auto max-w-full items-end' : row.item.direction === 'in' ? 'me-auto max-w-full items-start' : 'w-full items-stretch'"
          >
            <div :class="row.item.direction === 'note' ? 'w-full' : ['flex max-w-full items-end gap-2', { 'flex-row-reverse': row.item.direction === 'out' }]">
              <div
                class="min-w-0 rounded-card text-start text-sm leading-relaxed break-words transition-shadow"
                :data-highlighted="highlightedId === row.item.id || undefined"
                :class="[
                  row.item.direction === 'in' && 'max-w-[min(100%,28rem)] rounded-es-[5px] bg-default px-4 py-2.5 text-highlighted shadow-[0_1px_2px_rgb(20_16_42/5%)] dark:shadow-(--liwan-message-edge)',
                  row.item.direction === 'out' && 'max-w-[min(100%,28rem)] rounded-ee-[5px] bg-[color-mix(in_srgb,var(--app-accent,var(--primary))_10%,var(--ui-bg))] px-4 py-2.5 text-highlighted shadow-[0_1px_2px_rgb(20_16_42/4%)] dark:bg-[color-mix(in_srgb,var(--app-accent,var(--primary))_18%,var(--ui-bg))]',
                  row.item.direction === 'note' && row.item.author && 'w-full border-s-[3px] border-status-warning bg-status-warning-soft/85 px-4 py-3 shadow-none',
                  row.item.direction === 'note' && !row.item.author && 'w-full bg-default/90 px-4 py-2.5 shadow-none',
                  highlightedId === row.item.id
                    ? 'ring-2 ring-primary'
                    : row.item.direction === 'out'
                      ? 'ring-1 ring-[color-mix(in_srgb,var(--app-accent,var(--primary))_22%,var(--ui-border))] dark:ring-[color-mix(in_srgb,var(--app-accent,var(--primary))_32%,var(--ui-border))]'
                      : row.item.direction === 'note' && row.item.author
                        ? 'ring-1 ring-(--status-warning-border)'
                        : 'ring-1 ring-default',
                ]"
              >
                <div v-if="row.item.direction === 'note'" class="mb-1.5 flex items-center justify-between gap-2">
                  <p v-if="!row.item.author" class="flex items-center gap-1 text-xs font-medium text-muted" data-testid="inbox-system-note">
                    <UIcon name="i-lucide-bot" class="size-3.5 shrink-0" aria-hidden="true" />{{ t('inbox.thread.system') }}
                  </p>
                  <p v-else class="flex items-center gap-1 text-xs font-medium text-status-warning-foreground">
                    <UIcon name="i-lucide-sticky-note" class="size-3.5 shrink-0" aria-hidden="true" />{{ t('inbox.thread.note') }}
                  </p>
                  <p class="flex shrink-0 items-center gap-1.5 text-xs text-muted/90 tabular-nums">
                    <template v-if="row.item.author">
                      <span>{{ row.item.author.name }}</span>
                      <span aria-hidden="true">·</span>
                    </template>
                    <time :datetime="row.item.created_at">{{ timeFormat.format(new Date(row.item.created_at)) }}</time>
                  </p>
                </div>
                <div v-if="row.item.automated || row.item.campaign || row.item.template" class="mb-1.5 flex flex-wrap items-center gap-1">
                  <p v-if="row.item.automated" class="inline-flex items-center gap-1 rounded-inner bg-default/65 px-2 py-0.5 text-xs font-medium text-(--app-accent-text,var(--ui-text-muted)) dark:bg-(--liwan-canvas)/50" data-testid="inbox-automated">
                    <UIcon name="i-lucide-bot" class="size-3.5 shrink-0" aria-hidden="true" />{{ t('inbox.thread.automated') }}
                  </p>
                  <p v-if="row.item.campaign" class="inline-flex items-center gap-1 rounded-inner bg-default/65 px-2 py-0.5 text-xs font-medium text-(--app-accent-text,var(--ui-text-muted)) dark:bg-(--liwan-canvas)/50" data-testid="inbox-campaign-label">
                    <UIcon name="i-lucide-megaphone" class="size-3.5 shrink-0" aria-hidden="true" />{{ t('inbox.thread.campaign', { name: row.item.campaign.name }) }}
                  </p>
                  <p v-if="row.item.template" class="inline-flex items-center gap-1 rounded-inner bg-default/65 px-2 py-0.5 text-xs font-medium text-(--app-accent-text,var(--ui-text-muted)) dark:bg-(--liwan-canvas)/50">
                    <UIcon name="i-lucide-file-text" class="size-3.5 shrink-0" aria-hidden="true" />{{ t('inbox.thread.template', { name: row.item.template.name }) }}
                  </p>
                </div>
                <component
                  :is="loadedIds.has(row.item.reply_to.id) ? 'button' : 'div'"
                  v-if="row.item.reply_to"
                  :type="loadedIds.has(row.item.reply_to.id) ? 'button' : undefined"
                  class="mb-2 flex w-full flex-col gap-0.5 rounded-inner border-s-[3px] border-(--app-accent,var(--primary)) bg-default/75 px-2.5 py-1.5 text-start text-xs dark:bg-(--liwan-canvas)/50"
                  :class="{ 'cursor-pointer hover:bg-default dark:hover:bg-(--liwan-canvas)/70': loadedIds.has(row.item.reply_to.id) }"
                  data-testid="inbox-quote"
                  @click="loadedIds.has(row.item.reply_to.id) && showQuoted(row.item.reply_to.id)"
                >
                  <span class="font-semibold text-(--app-accent-text,var(--ui-primary))">{{ t('inbox.thread.inReplyTo') }}</span>
                  <span class="truncate text-muted">{{ row.item.reply_to.preview || t('inbox.thread.quotedMedia') }}</span>
                </component>
                <InboxMessageContent :message="row.item" :conversation-id="props.conversationId" :channel-id="props.channelId" :window-open="props.windowOpen" />
                <p v-if="row.item.direction !== 'note'" class="mt-1.5 flex items-center justify-end gap-1.5 text-xs text-muted/90 tabular-nums">
                  <template v-if="row.item.author && row.item.direction !== 'in'">
                    <span>{{ row.item.author.name }}</span>
                    <span aria-hidden="true">·</span>
                  </template>
                  <time :datetime="row.item.created_at">{{ timeFormat.format(new Date(row.item.created_at)) }}</time>
                  <span v-if="row.item.direction === 'out'" class="inline-flex items-center gap-0.5" :class="{ 'text-error': row.item.delivery_state === 'failed', 'text-(--app-accent-text,var(--brand-link))': row.item.delivery_state === 'read' }" :data-delivery="row.item.delivery_state">
                    <UIcon :name="DELIVERY_ICON[row.item.delivery_state]" class="size-3.5" aria-hidden="true" />{{ deliveryLabel(row.item) }}
                  </span>
                </p>
              </div>
              <div v-if="canAct(row.item)" class="flex shrink-0 items-center gap-0.5 rounded-control bg-default/95 p-0.5 opacity-0 shadow-sm ring-1 ring-default transition-opacity group-hover:opacity-100 focus-within:opacity-100 [@media(hover:none)]:opacity-100">
                <UTooltip :text="t('inbox.thread.reply')">
                  <UButton type="button" size="xs" color="neutral" variant="ghost" square icon="i-lucide-reply" :aria-label="t('inbox.thread.reply')" :disabled="!hydrated" data-testid="inbox-reply-action" @click="quote(row.item)" />
                </UTooltip>
                <UPopover v-if="props.channelKind !== 'tiktok'">
                  <UTooltip :text="t('inbox.thread.react')">
                    <UButton type="button" size="xs" color="neutral" variant="ghost" square icon="i-lucide-smile-plus" :aria-label="t('inbox.thread.react')" :disabled="!hydrated" data-testid="inbox-react-action" />
                  </UTooltip>
                  <template #content>
                    <div class="flex gap-0.5 p-1" role="group" :aria-label="t('inbox.thread.react')">
                      <UButton
                        v-for="emoji in INBOX_REACTION_EMOJIS"
                        :key="emoji"
                        type="button"
                        size="sm"
                        color="neutral"
                        :variant="row.item.reactions.agent === emoji ? 'soft' : 'ghost'"
                        square
                        :aria-pressed="row.item.reactions.agent === emoji"
                        :aria-label="emoji"
                        @click="pickReaction(row.item, emoji)"
                      >
                        <span class="text-lg" aria-hidden="true">{{ emoji }}</span>
                      </UButton>
                    </div>
                  </template>
                </UPopover>
              </div>
            </div>
            <ul v-if="row.item.reactions.customer || row.item.reactions.agent" class="z-10 -mt-2.5 flex gap-1 px-2" :aria-label="t('inbox.thread.reactions')" data-testid="inbox-reactions">
              <li v-if="row.item.reactions.customer" class="rounded-inner bg-default px-2 py-0.5 text-xs shadow-xs ring-1 ring-default" :aria-label="t('inbox.thread.customerReaction', { emoji: row.item.reactions.customer })">{{ row.item.reactions.customer }}</li>
              <li v-if="row.item.reactions.agent" class="rounded-inner bg-[color-mix(in_srgb,var(--app-accent,var(--primary))_12%,var(--ui-bg))] px-2 py-0.5 text-xs shadow-xs ring-1 ring-[color-mix(in_srgb,var(--app-accent,var(--primary))_28%,var(--ui-border))]" :aria-label="t('inbox.thread.agentReaction', { emoji: row.item.reactions.agent })">{{ row.item.reactions.agent }}</li>
            </ul>
            <p v-if="row.item.media_failed" class="text-xs text-error" role="alert" data-testid="inbox-inbound-error">{{ t('inbox.thread.mediaFailed', { kind: t(`inbox.kinds.${row.item.kind}`) }) }}</p>
            <div v-if="row.item.direction === 'out' && row.item.delivery_state === 'failed'" class="flex flex-wrap items-center gap-2 text-xs text-error" role="alert">
              <span>{{ row.item.unconfirmed ? t('inbox.providerError.uncertain') : row.item.error ? providerText(row.item.error, row.item.error_code) : t('inbox.thread.failed') }}</span>
              <UButton
                v-if="props.canReply && kindWritable && !row.item.campaign"
                type="button"
                size="xs"
                color="error"
                variant="outline"
                icon="i-lucide-rotate-ccw"
                :label="t('inbox.thread.retry')"
                :loading="retrying && retryingId === row.item.id"
                :disabled="!hydrated || retrying"
                @click="retryMessage(row.item.id)"
              />
            </div>
          </li>
        </template>
      </ol>
    </div>
    <div class="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center" aria-live="polite">
      <UButton
        v-if="hasNewMessages"
        type="button"
        size="sm"
        color="neutral"
        variant="solid"
        icon="i-lucide-arrow-down"
        class="pointer-events-auto max-md:min-h-11"
        :label="t('inbox.thread.newMessages')"
        data-testid="inbox-new-messages"
        @click="showNewest"
      />
    </div>
  </div>
</template>
