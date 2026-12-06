<script setup lang="ts">
import { InboxChannelKindSchema, type InboxConversation, type InboxMessageKind } from '@liwan/contracts'
import { useDebounceFn } from '@vueuse/core'
import { avatarProps } from '@liwan/ui/app/utils/avatarTone'
import EmptyState from '@liwan/ui/app/components/shared/feedback/EmptyState.vue'
import { useInboxAgents, useInboxConversations } from '@/composables/inbox/useInbox'
import { useInboxWhatsAppEnabled } from '@/composables/inbox/inboxFeatures'
import { CHANNEL_KIND_ICON, channelKindLabelKey } from '@/composables/inbox/inboxChannelKind'
import { useInboxChannelWork, useInboxDepartments } from '@/composables/inbox/useInboxSettings'
import { CONVERSATION_STATES, CONVERSATION_STATE_TONE, CSAT_SCORES, CSAT_TONE, DEFAULT_CONVERSATION_STATE, PRIORITIES, INBOX_PRIORITY_TONE, inboxAbsoluteTime, inboxFileKindKey, inboxListTime, inboxWaitingTime } from '@/composables/inbox/inboxPresentation'
import { inboxContactName } from '@/composables/inbox/inboxContactName'
import { useInboxConversationsExport } from '@/composables/inbox/useInboxConversationsExport'
import { exportTooLargeMessage } from '@/utils/exportErrors'
import { DEFAULT_INBOX_LIST_ROUTE, INBOX_PAGE_SIZE, inboxOffsetCorrection, inboxPageOffset, serializeInboxListRoute, type InboxListRoute } from '@/composables/inbox/inboxListRoute'

// The conversation list pane of the inbox page (its left column): filters (scope, state, department, priority, channel, rating, search) are the URL query, owned by the page
// that hosts this list. The component only reads them and emits the next filter state; whether the secondary filters and the sort are folded away is local UI state.
const props = defineProps<{ routeState: InboxListRoute; selectedId?: number }>()
const emit = defineEmits<{ 'update:routeState': [InboxListRoute, options?: { replace: boolean }] }>()
const { t, n, locale } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const whatsApp = useInboxWhatsAppEnabled()
const { data, isLoading, isError, isPlaceholderData, error, refetch } = useInboxConversations(() => props.routeState)
const departments = useInboxDepartments()
const items = computed(() => data.value?.items ?? [])
const total = computed(() => data.value?.total ?? 0)
const filtered = computed(() => props.routeState.assignee !== 'all' || !!props.routeState.state || !!props.routeState.priority || !!props.routeState.channel || !!props.routeState.channelId || !!props.routeState.departmentId || !!props.routeState.csat || props.routeState.unreadOnly || !!props.routeState.q)
const q = ref(props.routeState.q)
watch(() => props.routeState.q, (value) => { q.value = value })
// Typing applies the search after a short pause, Enter applies it at once and clearing the box resets the results at once.
const SEARCH_DEBOUNCE_MS = 300
const applySearchLater = useDebounceFn(applySearch, SEARCH_DEBOUNCE_MS)
watch(q, (value) => {
  if (!value && props.routeState.q) applySearch()
  else applySearchLater()
})

const ALL = 'all'
// The five filters and the sort share the pane's width as soft chips, two to a row.
const FILTER_REGION_ID = 'inbox-list-filters'
const FILTER_SELECT = 'min-w-0 flex-[1_1_calc(50%-4px)]'
const scopeItems = computed(() => [
  { value: 'all', label: t('inbox.list.scopeAll') },
  { value: 'me', label: t('inbox.list.scopeMine') },
  { value: 'unassigned', label: t('inbox.list.scopeUnassigned') },
])
const stateItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyState') },
  ...CONVERSATION_STATES.map(value => ({ value, label: t(`inbox.states.${value}`) })),
])
const priorityItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyPriority') },
  ...PRIORITIES.map(value => ({ value, label: t(`inbox.priorities.${value}`) })),
])
const channelItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyChannel') },
  ...InboxChannelKindSchema.options.map(value => ({ value, label: t(channelKindLabelKey(value)), icon: CHANNEL_KIND_ICON[value] })),
])
const departmentItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyDepartment') },
  ...(departments.data.value?.items ?? []).map(department => ({ value: String(department.id), label: department.name })),
])
const csatItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyCsat') },
  ...CSAT_SCORES.map(value => ({ value, label: t(`inbox.csat.${value}`) })),
])
// An agent picked by user id is a filter of the folded region; the scope control above owns 'all', 'me' and 'unassigned'.
const agentId = computed(() => (typeof props.routeState.assignee === 'number' ? props.routeState.assignee : null))
const activeFilterCount = computed(() => [props.routeState.state, props.routeState.departmentId, props.routeState.priority, props.routeState.channel, props.routeState.channelId, props.routeState.csat, props.routeState.unreadOnly, agentId.value].filter(Boolean).length)
const sorted = computed(() => props.routeState.sort !== DEFAULT_INBOX_LIST_ROUTE.sort)
const canClear = computed(() => activeFilterCount.value > 0 || !!props.routeState.q || sorted.value)
// A deep link shows the filters and the sort it carries; after that the agent folds the region open or shut.
const filtersOpen = ref(activeFilterCount.value > 0 || sorted.value)
// The channel and agent lists load once the region is open; a channel select is offered only when there is a choice.
const channelWork = useInboxChannelWork(() => hydrated.value && filtersOpen.value)
const agents = useInboxAgents(() => hydrated.value && filtersOpen.value)
const channelAccountItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyChannelAccount') },
  ...(channelWork.data.value?.items ?? []).map(channel => ({ value: String(channel.id), label: channel.name, icon: CHANNEL_KIND_ICON[channel.kind] })),
])
const showChannelAccounts = computed(() => (channelWork.data.value?.items.length ?? 0) > 1)
const agentItems = computed(() => [
  { value: ALL, label: t('inbox.list.anyAgent') },
  ...(agents.data.value?.items ?? []).map(agent => ({ value: String(agent.id), label: agent.name })),
])
const showAgents = computed(() => (agents.data.value?.items.length ?? 0) > 0)
const sortItems = computed(() => [
  { value: 'recent', label: t('inbox.list.sortRecent') },
  { value: 'waiting', label: t('inbox.list.sortWaiting') },
])
const showDepartments = computed(() => (departments.data.value?.items.length ?? 0) > 0)

function update(patch: Partial<InboxListRoute>) {
  emit('update:routeState', { ...props.routeState, ...patch, offset: 0 })
}
// Refining an applied term replaces its history entry so typing does not stack entries; the first term is a step Back returns from.
function applySearch() {
  const term = q.value.trim()
  if (term === props.routeState.q) return
  emit('update:routeState', { ...props.routeState, q: term, offset: 0 }, term && props.routeState.q ? { replace: true } : undefined)
}
function clearFilters() {
  update({
    state: '', departmentId: null, priority: '', channel: '', channelId: null, csat: '', unreadOnly: false, q: '', sort: DEFAULT_INBOX_LIST_ROUTE.sort,
    ...(agentId.value !== null ? { assignee: DEFAULT_INBOX_LIST_ROUTE.assignee } : {}),
  })
}
// Arrow keys move between the rows' links; Tab order and the links themselves are untouched.
const rowList = useTemplateRef<HTMLUListElement>('rowList')
function moveRowFocus(event: KeyboardEvent) {
  const links = Array.from(rowList.value?.querySelectorAll('a') ?? [])
  const current = links.indexOf(document.activeElement as HTMLAnchorElement)
  const target = { ArrowDown: current + 1, ArrowUp: current - 1, Home: 0, End: links.length - 1 }[event.key]
  if (target === undefined || !links.length) return
  event.preventDefault()
  links[Math.min(Math.max(target, 0), links.length - 1)]?.focus()
}
// A row whose customer waits for an agent shows how long; any other row shows when the last message came.
function rowStamp(item: InboxConversation) {
  return item.waiting_since ?? item.last_message_at
}
function rowTime(item: InboxConversation) {
  const stamp = rowStamp(item)
  if (!stamp) return ''
  return item.waiting_since && hydrated.value ? inboxWaitingTime(stamp, locale.value) : inboxListTime(stamp, locale.value)
}
function rowTimeTone(item: InboxConversation) {
  if (item.waiting_overdue) return 'font-semibold text-warning'
  return item.unread ? 'font-semibold text-highlighted' : 'text-muted'
}
const rowTimeTitle = (value: string) => (hydrated.value ? inboxAbsoluteTime(value, locale.value) : undefined)
const currentPage = computed(() => Math.floor(props.routeState.offset / INBOX_PAGE_SIZE) + 1)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / INBOX_PAGE_SIZE)))
function goToPage(page: number) {
  if (hydrated.value) emit('update:routeState', { ...props.routeState, offset: inboxPageOffset(page, total.value) })
}
// A link whose offset is past the end or off a page boundary lands on a valid page instead of an empty list; it replaces that entry so Back does not return to it.
// Immediate, because a direct load or refresh already has its result when the component mounts. The previous query's total stays on show while the new one loads, so only this query's own total can correct the offset.
watch(() => [data.value?.total, props.routeState.offset, isPlaceholderData.value] as const, ([count, offset, stale]) => {
  if (stale || count === undefined) return
  const corrected = inboxOffsetCorrection(offset, count)
  if (corrected !== null) emit('update:routeState', { ...props.routeState, offset: corrected }, { replace: true })
}, { immediate: true })
const listQuery = computed(() => serializeInboxListRoute(props.routeState))
const conversationTo = (id: number) => ({ path: `/inbox/${id}`, query: listQuery.value })
const exportCsv = useInboxConversationsExport()
const toast = useToast()
function downloadCsv() {
  exportCsv.mutate(props.routeState, { onError: error => toast.add({ title: exportTooLargeMessage(error, t, n) ?? t('inbox.list.exportFailed'), color: 'error' }) })
}
// A file sent without a caption has no text; the row names the file kind instead.
const fileLabel = (kind: InboxMessageKind | null) => {
  const key = inboxFileKindKey(kind)
  return key ? t(key) : ''
}
const showResultCount = computed(() => filtered.value && hydrated.value && !!data.value && !isPlaceholderData.value && !isError.value)
const empty = computed(() => hydrated.value && !isLoading.value && !isError.value && !items.value.length)
</script>

<template>
  <section class="flex h-full min-h-0 flex-col" data-testid="inbox-list" :aria-label="t('inbox.list.label')">
    <div class="flex flex-none flex-col gap-2 border-b-[1.5px] border-default p-3">
      <div class="flex items-center gap-2">
        <form class="flex min-w-0 flex-1" @submit.prevent="applySearch">
          <UInput
            id="inbox-list-search"
            v-model="q"
            class="w-full"
            icon="i-lucide-search"
            :placeholder="t('inbox.list.search')"
            :aria-label="t('inbox.list.search')"
            :disabled="!hydrated"
            data-shortcut-search
          />
        </form>
        <UButton
          color="neutral"
          :variant="filtersOpen ? 'soft' : 'ghost'"
          icon="i-lucide-sliders-horizontal"
          :aria-expanded="filtersOpen"
          :aria-controls="FILTER_REGION_ID"
          :label="t('inbox.list.filters')"
          :disabled="!hydrated"
          data-testid="inbox-filters-toggle"
          @click="filtersOpen = !filtersOpen"
        >
          <template v-if="activeFilterCount" #trailing>
            <UBadge color="primary" variant="solid" size="sm" :label="n(activeFilterCount)" />
          </template>
        </UButton>
        <UTooltip v-if="can('inbox.conversations.export')" :text="t('inbox.list.export')">
          <UButton color="neutral" variant="soft" square icon="i-lucide-download" :loading="exportCsv.isPending.value" :disabled="!hydrated || exportCsv.isPending.value" :aria-label="t('inbox.list.export')" data-testid="inbox-export" @click="downloadCsv" />
        </UTooltip>
      </div>
      <SharedSegmentedControl
        class="w-full"
        block
        :model-value="agentId === null ? props.routeState.assignee as string : undefined"
        :items="scopeItems"
        :label="t('inbox.list.scope')"
        @update:model-value="update({ assignee: $event as 'all' | 'me' | 'unassigned' })"
      />
      <UCollapsible v-model:open="filtersOpen" :unmount-on-hide="false">
        <template #content>
          <div :id="FILTER_REGION_ID" class="flex flex-wrap gap-2">
            <USelect
              :model-value="props.routeState.state || ALL"
              :items="stateItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.state')"
              :disabled="!hydrated"
              @update:model-value="update({ state: $event === ALL ? '' : ($event as InboxListRoute['state']) })"
            />
            <USelect
              v-if="showDepartments"
              :model-value="props.routeState.departmentId ? String(props.routeState.departmentId) : ALL"
              :items="departmentItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.department')"
              :disabled="!hydrated"
              @update:model-value="update({ departmentId: $event === ALL ? null : Number($event) })"
            />
            <USelect
              :model-value="props.routeState.priority || ALL"
              :items="priorityItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.priority')"
              :disabled="!hydrated"
              data-testid="inbox-priority-filter"
              @update:model-value="update({ priority: $event === ALL ? '' : ($event as InboxListRoute['priority']) })"
            />
            <USelect
              :model-value="props.routeState.channel || ALL"
              :items="channelItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.channel')"
              :disabled="!hydrated"
              data-testid="inbox-channel-filter"
              @update:model-value="update({ channel: $event === ALL ? '' : ($event as InboxListRoute['channel']) })"
            />
            <USelect
              v-if="showChannelAccounts"
              :model-value="props.routeState.channelId ? String(props.routeState.channelId) : ALL"
              :items="channelAccountItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.channelAccount')"
              :disabled="!hydrated"
              data-testid="inbox-channel-account-filter"
              @update:model-value="update({ channelId: $event === ALL ? null : Number($event) })"
            />
            <USelect
              v-if="showAgents"
              :model-value="agentId ? String(agentId) : ALL"
              :items="agentItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.agent')"
              :disabled="!hydrated"
              data-testid="inbox-agent-filter"
              @update:model-value="update({ assignee: $event === ALL ? DEFAULT_INBOX_LIST_ROUTE.assignee : Number($event) })"
            />
            <USelect
              :model-value="props.routeState.csat || ALL"
              :items="csatItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.csat')"
              :disabled="!hydrated"
              data-testid="inbox-csat-filter"
              @update:model-value="update({ csat: $event === ALL ? '' : ($event as InboxListRoute['csat']) })"
            />
            <USelect
              :model-value="props.routeState.sort"
              :items="sortItems"
              variant="soft"
              :class="FILTER_SELECT"
              :aria-label="t('inbox.list.sort')"
              :disabled="!hydrated"
              data-testid="inbox-sort"
              @update:model-value="update({ sort: $event as InboxListRoute['sort'] })"
            />
            <USwitch
              :model-value="props.routeState.unreadOnly"
              class="w-full"
              :label="t('inbox.list.unreadOnly')"
              :disabled="!hydrated"
              data-testid="inbox-unread-filter"
              @update:model-value="update({ unreadOnly: $event })"
            />
          </div>
        </template>
      </UCollapsible>
      <div v-if="canClear || showResultCount" class="flex items-center justify-between gap-2">
        <p v-if="showResultCount" class="text-xs text-muted" data-testid="inbox-result-count">{{ t('inbox.list.resultCount', { count: n(total) }, total) }}</p>
        <UButton v-if="canClear" color="neutral" variant="ghost" size="xs" class="ms-auto" :label="t('inbox.list.clearFilters')" :disabled="!hydrated" data-testid="inbox-clear-filters" @click="clearFilters" />
      </div>
    </div>
    <EmptyState v-if="empty && !filtered" icon="i-lucide-messages-square" class="m-4" :title="t('inbox.list.empty')" :description="t(whatsApp ? 'inbox.list.emptyDescription' : 'inbox.list.emptyDescriptionAnyChannel')">
    </EmptyState>
    <SharedPageState empty-icon="i-lucide-filter-x"
      v-else
      :loading="isLoading || !hydrated"
      :error="isError ? error : undefined"
      :empty="empty"
      :empty-text="t('inbox.list.emptyFiltered')"
      @retry="refetch()"
    >
      <ul ref="rowList" class="min-h-0 flex-1 overflow-y-auto" @keydown="moveRowFocus">
        <li v-for="item in items" :key="item.id">
          <NuxtLink
            :to="conversationTo(item.id)"
            class="flex gap-3 border-b border-s-[3px] border-default border-s-transparent px-4 py-[14px] text-start text-highlighted transition-colors hover:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary aria-[current=page]:border-s-(--app-accent,var(--primary)) aria-[current=page]:bg-[color-mix(in_srgb,var(--app-accent,var(--primary))_9%,var(--ui-bg))] motion-reduce:transition-none"
            :aria-current="props.selectedId === item.id ? 'page' : undefined"
            :data-testid="`inbox-conversation-${item.id}`"
          >
            <UAvatar v-bind="avatarProps(inboxContactName(item.contact, t), item.contact.id)" class="size-(--liwan-conversation-avatar) shrink-0" :ui="{ fallback: 'text-(length:--liwan-fs-section)' }" />
            <span class="min-w-0 flex-1">
              <span class="flex items-center justify-between gap-2">
                <span class="truncate" :class="item.unread ? 'font-bold' : 'font-medium'">{{ inboxContactName(item.contact, t) }}</span>
                <span v-if="rowStamp(item)" class="flex shrink-0 items-center gap-1 text-xs" :class="rowTimeTone(item)">
                  <UIcon v-if="item.waiting_overdue" name="i-lucide-clock-alert" class="size-3.5" role="img" :aria-label="t('inbox.list.waitingOverdue')" :data-testid="`inbox-conversation-overdue-${item.id}`" />
                  <time :datetime="rowStamp(item)!" :title="rowTimeTitle(rowStamp(item)!)">{{ rowTime(item) }}</time>
                </span>
              </span>
              <span class="flex items-center justify-between gap-2">
                <span class="truncate text-(length:--liwan-fs-small-label) text-muted">{{ item.last_message_preview || fileLabel(item.last_message_kind) || item.contact.phone || t('inbox.list.noMessages') }}</span>
                <span v-if="item.unread" class="size-(--liwan-conversation-unread-dot) shrink-0 rounded-full bg-primary" :title="t('inbox.list.unread')" role="img" :aria-label="t('inbox.list.unread')" />
              </span>
              <span class="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                <UIcon :name="CHANNEL_KIND_ICON[item.channel.kind]" class="size-(--liwan-conversation-channel-icon) shrink-0" :class="{ 'text-(color:--liwan-whatsapp)': item.channel.kind === 'whatsapp' }" role="img" :aria-label="t(channelKindLabelKey(item.channel.kind))" :data-testid="`inbox-conversation-kind-${item.id}`" />
                <SharedStatusBadge v-if="item.state !== DEFAULT_CONVERSATION_STATE" size="sm" :tone="CONVERSATION_STATE_TONE[item.state]" :label="t(`inbox.states.${item.state}`)" />
                <SharedStatusBadge v-if="INBOX_PRIORITY_TONE[item.priority]" size="sm" :tone="INBOX_PRIORITY_TONE[item.priority]!" :label="t(`inbox.priorities.${item.priority}`)" data-testid="inbox-priority-badge" />
                <SharedStatusBadge v-if="item.csat" size="sm" :tone="CSAT_TONE[item.csat.score]" :label="t(`inbox.csat.${item.csat.score}`)" />
                <span class="truncate">{{ item.assignee?.name ?? t('inbox.unassigned') }}</span>
              </span>
            </span>
          </NuxtLink>
        </li>
      </ul>
    </SharedPageState>
    <SharedPagination class="border-t-[1.5px] border-default p-2" :page="currentPage" :pages="pageCount" @update:page="goToPage" />
  </section>
</template>
