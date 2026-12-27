<script setup lang="ts">
import { refDebounced, useMediaQuery } from '@vueuse/core'
import EmptyState from '@liwan/ui/app/components/shared/feedback/EmptyState.vue'
import { ApiError } from '@/composables/useApi'
import { useChatWritable } from '@/composables/useChat'
import { avatarProps } from '@liwan/ui/app/utils/avatarTone'
import { chatListTime } from '@/utils/chatTime'
import { CHAT_PAGE_SIZE, isFatalChatStatus, nextListOffset, serializeChatListRoute, type ChatFilter, type ChatListRoute } from '@/utils/chatState'

// The conversation list pane of the chat page (its left column): filters and search are the URL query, owned by the page.
const props = defineProps<{
  routeState: ChatListRoute
  selectedId?: number
}>()
const emit = defineEmits<{ 'update:routeState': [ChatListRoute]; denied: [] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const writable = useChatWritable()
const { data, isLoading, isError, refetch, error } = useChatConversations(() => props.routeState)
const items = computed(() => data.value?.items ?? [])
const total = computed(() => data.value?.total ?? 0)
const isDesktop = useMediaQuery('(min-width: 768px)', { ssrWidth: 1024 })
const noConversations = computed(() => hydrated.value && !isLoading.value && !isError.value && !items.value.length && !props.routeState.q && props.routeState.filter === 'all')
const showStartEmpty = computed(() => noConversations.value && !isDesktop.value)
const quietEmpty = computed(() => noConversations.value && isDesktop.value)
const q = ref(props.routeState.q)
const debouncedQ = refDebounced(q, 250)
const timeLabel = (value: string | null) => chatListTime(value, { locale: locale.value, yesterday: t('chat.yesterday') })
const listQuery = computed(() => serializeChatListRoute(props.routeState))
const createItems = computed(() => [
  { label: t('chat.newDirect'), icon: 'i-lucide-message-circle', to: { path: '/chat/new', query: { ...listQuery.value, kind: 'direct' } } },
  { label: t('chat.group'), icon: 'i-lucide-users-round', to: { path: '/chat/new', query: { ...listQuery.value, kind: 'group' } } },
  { label: t('chat.channel'), icon: 'i-lucide-hash', to: { path: '/chat/new', query: { ...listQuery.value, kind: 'channel' } } },
])
watch(() => props.routeState.q, value => { q.value = value })
watch(debouncedQ, (value) => {
  const trimmed = value.trim()
  if (trimmed !== props.routeState.q) emit('update:routeState', { ...props.routeState, q: trimmed, offset: 0 })
})
watch(error, (value) => {
  if (value instanceof ApiError && isFatalChatStatus(value.status)) emit('denied')
})

function setFilter(filter: ChatListRoute['filter']) {
  emit('update:routeState', { ...props.routeState, filter, offset: 0 })
}
function applySearch() {
  const trimmed = q.value.trim()
  if (trimmed !== props.routeState.q) emit('update:routeState', { ...props.routeState, q: trimmed, offset: 0 })
}
function clearSearch() {
  q.value = ''
  if (props.routeState.q) emit('update:routeState', { ...props.routeState, q: '', offset: 0 })
}
const filterItems = computed(() => [
  { value: 'all', label: t('chat.filterAll') },
  { value: 'unread', label: t('chat.filterUnread') },
  { value: 'groups', label: t('chat.filterGroups') },
  { value: 'channels', label: t('chat.filterChannels') },
  { value: 'starred', label: t('chat.filterStarred') },
])
const currentPage = computed(() => Math.floor(props.routeState.offset / CHAT_PAGE_SIZE) + 1)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / CHAT_PAGE_SIZE)))
function goToPage(next: number) {
  if (!hydrated.value) return
  emit('update:routeState', { ...props.routeState, offset: nextListOffset(0, total.value, (next - 1) * CHAT_PAGE_SIZE) })
}
function conversationTo(id: number) {
  return { path: `/chat/${id}`, query: listQuery.value }
}
</script>

<template>
  <section class="flex h-full min-h-0 flex-col" data-testid="chat-list">
    <header class="flex flex-none flex-col gap-2 border-b-[1.5px] border-default p-3">
      <div class="flex items-center gap-2">
        <form class="flex min-w-0 flex-1" @submit.prevent="applySearch">
          <UInput
            id="chat-list-search"
            v-model="q"
            class="w-full"
            icon="i-lucide-search"
            :placeholder="t('chat.search')"
            :aria-label="t('chat.search')"
            :disabled="!hydrated"
          >
            <template v-if="q" #trailing>
              <UButton type="button" color="neutral" variant="ghost" size="xs" square icon="i-lucide-x" :aria-label="t('chat.clearSearch')" :disabled="!hydrated" @click="clearSearch" />
            </template>
          </UInput>
        </form>
        <UDropdownMenu v-if="writable" :items="createItems" :content="{ align: 'end' }">
          <UButton type="button" color="neutral" variant="soft" icon="i-lucide-plus" :label="t('chat.newAction')" :disabled="!hydrated" class="shrink-0" />
        </UDropdownMenu>
      </div>
      <div class="liwan-thin-scroll max-w-full overflow-x-auto pb-0.5" data-testid="chat-filters-scroll">
        <SharedSegmentedControl
          class="min-w-max [&_button]:shrink-0 [&_button]:whitespace-nowrap"
          size="sm"
          :model-value="props.routeState.filter"
          :items="filterItems"
          :label="t('chat.filters')"
          @update:model-value="setFilter($event as ChatFilter)"
        />
      </div>
    </header>
    <!-- With no conversations at all, the thread column carries the single empty state (with its start action); below 768px the list is the only column, so it carries it. -->
    <EmptyState icon="i-lucide-messages-square" v-if="showStartEmpty" class="m-4" :title="t('chat.empty')" :description="t('chat.emptyDescription')">
      <template v-if="writable" #action>
        <UButton :to="{ path: '/chat/new', query: listQuery }" icon="i-lucide-message-square-plus" :label="t('chat.start')" />
      </template>
    </EmptyState>
    <div v-else-if="quietEmpty" class="flex-1" />
    <SharedPageState empty-icon="i-lucide-filter-x"
      v-else
      :loading="isLoading || !hydrated"
      :error="isError ? error : undefined"
      :empty="!items.length"
      :empty-text="t('chat.emptyFiltered')"
      @retry="refetch()"
    >
      <ul class="min-h-0 flex-1 overflow-y-auto">
        <li v-for="item in items" :key="item.id">
          <NuxtLink
            :to="conversationTo(item.id)"
            class="flex gap-3 border-b border-default px-4 py-[14px] text-start text-highlighted transition-colors hover:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary aria-[current=page]:bg-(--brand-soft) motion-reduce:transition-none"
            :aria-current="props.selectedId === item.id ? 'page' : undefined"
          >
            <span class="relative shrink-0">
              <UAvatar v-bind="avatarProps(item.name, item.id)" class="size-(--liwan-conversation-avatar)" :ui="{ fallback: 'text-(length:--liwan-fs-section)' }" />
              <span
                v-if="item.type === 'direct' && item.im_status"
                class="absolute end-0 bottom-0 z-10 size-3 rounded-full border-2 border-(--ui-bg)"
                :class="item.im_status === 'online' ? 'liwan-status-dot-success' : 'bg-(--ui-text-dimmed)'"
                :title="item.im_status === 'online' ? t('chat.online') : t('chat.offline')"
              />
              <span v-else-if="item.type !== 'direct'" class="absolute end-0 bottom-0 z-10 grid size-4 place-items-center rounded-inner bg-primary text-inverted" :title="t(`chat.${item.type}`)">
                <UIcon name="i-lucide-users-round" class="size-3" aria-hidden="true" />
              </span>
            </span>
            <span class="min-w-0 flex-1">
              <span class="flex items-center justify-between gap-2">
                <span class="truncate" :class="item.unread_count ? 'font-bold' : 'font-medium'">{{ item.name }}{{ item.muted ? ` · ${t('chat.muted')}` : '' }}</span>
                <time v-if="item.last_message_at" class="shrink-0 text-xs" :class="item.unread_count ? 'font-semibold text-highlighted' : 'text-muted'">{{ timeLabel(item.last_message_at) }}</time>
              </span>
              <span class="flex items-center justify-between gap-2">
                <span class="truncate text-(length:--liwan-fs-small-label) text-muted">{{ item.last_message_preview || t(`chat.${item.type}`) }}</span>
                <UBadge v-if="item.unread_count" size="xs" variant="solid">{{ item.unread_count }}</UBadge>
              </span>
            </span>
          </NuxtLink>
        </li>
      </ul>
    </SharedPageState>
    <SharedPagination class="border-t-[1.5px] border-default p-2" :page="currentPage" :pages="pageCount" @update:page="goToPage" />
  </section>
</template>
