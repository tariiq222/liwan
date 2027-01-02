<script setup lang="ts">
import { defineComponent, onScopeDispose } from 'vue'
import type { AiRunSummary } from '@liwan/contracts'
import AiAvatar from '@/components/ai/AiAvatar.vue'
import AiComposer from '@/components/ai/AiComposer.vue'
import AiConfirmCard from '@/components/ai/AiConfirmCard.vue'
import AiContextChip from '@/components/ai/AiContextChip.vue'
import AiCopyButton from '@/components/ai/AiCopyButton.vue'
import AiDraftCard from '@/components/ai/AiDraftCard.vue'
import AiLimitNotice from '@/components/ai/AiLimitNotice.vue'
import AiMessage from '@/components/ai/AiMessage.vue'
import AiRecordCards from '@/components/ai/AiRecordCards.vue'
import AiSuggestionChips from '@/components/ai/AiSuggestionChips.vue'
import AiToolTrace from '@/components/ai/AiToolTrace.vue'
import { followSharedConversation, useAiConversation } from '@/composables/useAiConversation'
import { isBlockingLimit, useAiRun } from '@/composables/useAiRun'
import { useAiRuns } from '@/composables/useAiRuns'
import { assistantContext, useAssistantSheet } from '@/composables/useAssistantSheet'
import { useShellModel } from '@/composables/useShellModel'
import { parseAiContext } from '@/utils/aiContext'
import { prepareDraftHandoff, readCreatedId } from '@/utils/aiDraft'
import { AI_STARTER_KEYS } from '@/utils/aiSuggestions'
import { itemSummary, latestPendingIndex } from '@/utils/aiThread'

// The docked AI side panel body: a slim switcher bar, the active conversation (shared with `/ai`), and a compact
// composer carrying the live page context chip inside its footer toolbar.
const RECENT_RUNS_LIMIT = 8

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const config = useRuntimeConfig()
const { me } = useMe()
const { activeModule } = useShellModel()
const sheet = useAssistantSheet()
const { currentRunId } = useAiConversation()
const identity = computed(() => me.value ? `${me.value.company.id}:${me.value.id}` : null)
// The run, shared conversation and recent runs list fetch only while this surface is open and enabled.
function canFetch() { return sheet.shown.value && !disabled.value }
const { runId, status, items, limit, limitResetsAt, error, failedPrompt, unavailable, send, decide, load, stop, reset } = useAiRun({ enabled: canFetch })
const composerText = ref('')
const decidingDraftId = ref<string | null>(null)
const atBottom = ref(true)
const historyOpen = ref(false)
const recentRuns = ref<AiRunSummary[]>([])
const recentLoading = ref(false)
let refetchRecentRuns: (() => unknown) | undefined

// Headless sync mounted only while `canFetch()` is true so `useAiRuns(false)` stays completely silent when closed/off.
const SheetRunsSync = defineComponent({
  setup() {
    const query = useAiRuns(false)
    refetchRecentRuns = query.refetch ?? undefined
    watch(
      [() => query.data.value, () => query.isLoading?.value ?? false],
      ([list, loading]) => {
        recentRuns.value = list?.items ?? []
        recentLoading.value = loading
      },
      { immediate: true, flush: 'sync' },
    )
    onScopeDispose(() => {
      recentRuns.value = []
      recentLoading.value = false
      refetchRecentRuns = undefined
    })
    return () => null
  },
})

const disabled = computed(() => !config.public.aiEnabled || unavailable.value)
const streaming = computed(() => status.value === 'streaming')
const composerDisabled = computed(() => !hydrated.value || isBlockingLimit(limit.value) || status.value === 'waiting_user')
const latestPending = computed(() => latestPendingIndex(items.value))
const conversation = computed(() => items.value.length > 0)
const contextParam = computed(() => assistantContext(route.path, activeModule.value))
const context = computed(() => parseAiContext(contextParam.value))
// "Ask about this page": a help conversation on the full page, started with the page the user is on as its context.
const helpTo = computed(() => ({ path: '/ai', query: { mode: 'help', ...(contextParam.value ? { context: contextParam.value } : {}) } }))
const starters = computed(() => AI_STARTER_KEYS.map(key => t(`ai.starters.${key}`)))
const visibleRecentRuns = computed(() => recentRuns.value.slice(0, RECENT_RUNS_LIMIT))
const currentTitle = computed(() => {
  if (!conversation.value) return t('ai.history.new')
  const listed = recentRuns.value.find(run => run.run_id === runId.value)?.title
  const firstQuestion = items.value.find(item => item.kind === 'user')
  return listed ?? (firstQuestion?.kind === 'user' ? firstQuestion.text : t('ai.history.untitled'))
})
const summary = (item: { summaryAr: string | null; summaryEn: string | null }) => itemSummary(item, locale.value)
const statusHint = (run: AiRunSummary) => (run.status === 'waiting_user' ? t('ai.history.waiting') : run.status === 'failed' ? t('ai.history.failed') : null)

// The sheet stays mounted while closed: opening it again lets a temporary "unavailable" be tried again, and closing it
// clears cached recent runs, closes the history popover, and discards any queued prompt that could not run while blocked.
watch(sheet.shown, (now) => {
  if (now) {
    unavailable.value = false
  } else {
    historyOpen.value = false
    recentRuns.value = []
    sheet.consumePrompt?.()
  }
})

// Switching user or company drops any previously cached conversation titles from the popover immediately.
watch(identity, () => {
  recentRuns.value = []
  historyOpen.value = false
}, { flush: 'sync' })

watch(historyOpen, (isOpen) => {
  if (isOpen && canFetch()) void refetchRecentRuns?.()
})

// Follows the conversation the full page (or an earlier visit) has open; its own new run is written back.
const { startNew } = followSharedConversation({ runId, streaming, load, reset }, canFetch)

function selectRun(id: string) {
  currentRunId.value = id
  historyOpen.value = false
}

async function onSend(text: string) {
  const ok = await send(text, context.value)
  if (!ok && failedPrompt.value === text && !composerText.value.trim()) composerText.value = text
}

async function retryLastPrompt() {
  const prompt = failedPrompt.value
  if (!prompt) return
  if (composerText.value.trim() === prompt) composerText.value = ''
  await onSend(prompt)
}

async function discardDraft(callId: string) {
  decidingDraftId.value = callId
  try { await decide(callId, 'rejected') } finally { decidingDraftId.value = null }
}

// A contextual suggestion clicked outside the sheet (e.g. HomeAssistantBanner) queues its prompt and opens the sheet;
// as soon as the sheet is shown and ready to send, consume and execute it once.
watch(
  [() => sheet.shown.value, () => sheet.pendingPrompt?.value, composerDisabled, streaming, disabled],
  ([isShown, queued, isBlocked, isStreaming, isDisabled]) => {
    if (!isShown || !queued || isBlocked || isStreaming || isDisabled) return
    const prompt = sheet.consumePrompt?.()
    if (prompt) void onSend(prompt)
  },
  { immediate: true },
)

// The draft hand-off is the page's own; a project already created for this draft is finished on the full page.
function openDraft(item: { callId: string; tool: string; payload: Record<string, unknown> }) {
  if (!runId.value) return
  void router.push(readCreatedId(runId.value, item.callId) !== null ? { path: '/ai', query: { run: runId.value } } : prepareDraftHandoff(runId.value, item))
}

// Stay at the bottom while the reader is there, and always after their own message or a reopened run.
const NEAR_BOTTOM_PX = 120
const scroller = ref<HTMLElement | null>(null)
function onThreadScroll() {
  const el = scroller.value
  if (!el) return
  atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_PX
}
function jumpToLatest() {
  if (!scroller.value) return
  scroller.value.scrollTop = scroller.value.scrollHeight
  atBottom.value = true
}
watch(items, async (now, before) => {
  const el = scroller.value
  if (!el) return
  const near = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_PX
  const follow = near || before.length === 0 || now.at(-1)?.kind === 'user'
  await nextTick()
  if (follow) {
    el.scrollTop = el.scrollHeight
    atBottom.value = true
  } else {
    onThreadScroll()
  }
})
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col" data-testid="ai-sheet">
    <SharedEmptyState v-if="disabled" icon="i-lucide-sparkles" :title="t('ai.errors.unavailable')" data-testid="ai-sheet-unavailable" />
    <template v-else>
      <SheetRunsSync v-if="canFetch()" />

      <div class="flex shrink-0 items-center justify-between gap-2 border-b border-default/60 px-3 py-2" data-testid="ai-sheet-topbar">
        <UPopover v-model:open="historyOpen" :content="{ align: 'start' }">
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            size="xs"
            class="liwan-touch-target min-w-0 max-w-full"
            trailing-icon="i-lucide-chevron-down"
            :disabled="!hydrated"
            :aria-label="t('ai.sheet.history')"
            data-testid="ai-sheet-history"
          >
            <span dir="auto" class="truncate text-sm font-medium text-highlighted">{{ currentTitle }}</span>
          </UButton>
          <template #content>
            <div class="flex w-72 max-w-full flex-col gap-1 p-1.5" data-testid="ai-sheet-history-menu">
              <p class="px-2 py-1 text-xs font-medium text-muted">{{ t('ai.sheet.history') }}</p>
              <div v-if="recentLoading && !visibleRecentRuns.length" class="flex justify-center py-3">
                <SharedSaduLoader class="[&_svg]:size-5" />
              </div>
              <ul v-else-if="visibleRecentRuns.length" class="flex max-h-64 flex-col gap-0.5 overflow-y-auto" role="list" :aria-label="t('ai.sheet.history')">
                <li v-for="run in visibleRecentRuns" :key="run.run_id">
                  <button
                    type="button"
                    class="flex w-full items-center gap-2 rounded-control px-2.5 py-2 text-start text-sm hover:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary data-[selected=true]:bg-(--liwan-nav-active) data-[selected=true]:text-(--liwan-rail-active-ink)"
                    :data-selected="run.run_id === runId"
                    data-testid="ai-sheet-history-item"
                    @click="selectRun(run.run_id)"
                  >
                    <span v-if="statusHint(run)" aria-hidden="true" :class="['size-2 shrink-0 rounded-full', run.status === 'failed' ? 'bg-error' : 'bg-warning']" />
                    <span v-if="statusHint(run)" class="sr-only">{{ statusHint(run) }}</span>
                    <span dir="auto" class="min-w-0 flex-1 truncate">{{ run.title ?? t('ai.history.untitled') }}</span>
                  </button>
                </li>
              </ul>
              <p v-else class="px-2 py-3 text-center text-xs text-muted">{{ t('ai.history.empty') }}</p>
              <div class="mt-1 border-t border-default pt-1">
                <NuxtLink
                  to="/ai"
                  class="flex items-center justify-between gap-2 rounded-control px-2.5 py-1.5 text-xs font-medium text-primary hover:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
                  data-testid="ai-sheet-all-conversations"
                  @click="historyOpen = false"
                >
                  <span>{{ t('ai.sheet.allConversations') }}</span>
                  <UIcon name="i-lucide-arrow-left" class="size-3.5 shrink-0 ltr:rotate-180" aria-hidden="true" />
                </NuxtLink>
              </div>
            </div>
          </template>
        </UPopover>

        <div class="flex shrink-0 items-center gap-1">
          <UButton
            v-if="conversation"
            type="button"
            color="neutral"
            variant="ghost"
            size="xs"
            square
            class="liwan-touch-target"
            icon="i-lucide-square-pen"
            :disabled="!hydrated"
            :aria-label="t('ai.history.new')"
            :title="t('ai.history.new')"
            data-testid="ai-sheet-new"
            @click="startNew"
          />
          <UButton
            :to="helpTo"
            color="neutral"
            variant="ghost"
            size="xs"
            square
            class="liwan-touch-target"
            icon="i-lucide-circle-help"
            :aria-label="t(context ? 'ai.help.askPage' : 'ai.help.open')"
            :title="t(context ? 'ai.help.askPage' : 'ai.help.open')"
            data-testid="ai-sheet-help"
          />
        </div>
      </div>

      <div class="relative flex min-h-0 flex-1 flex-col">
        <div ref="scroller" class="min-h-0 flex-1 overflow-y-auto overscroll-y-contain" @scroll="onThreadScroll">
          <div v-if="!conversation" class="flex min-h-full flex-col items-center justify-center gap-5 px-4 py-6" data-testid="ai-sheet-empty">
            <div class="flex flex-col items-center gap-2 text-center">
              <AiAvatar />
              <p class="text-sm text-muted">{{ t('ai.prompt') }}</p>
              <p class="flex items-center justify-center gap-2 text-xs text-muted">
                <UIcon name="i-lucide-shield-check" aria-hidden="true" class="size-4 shrink-0" />
                <span>{{ t('ai.note') }}</span>
              </p>
            </div>
            <AiSuggestionChips class="justify-center" :items="starters" :label="t('ai.starters.label')" :disabled="composerDisabled" @pick="onSend" />
          </div>
          <div v-else class="flex flex-col gap-4 px-3 py-4" role="log" aria-live="polite">
            <template v-for="(item, index) in items" :key="index">
              <AiMessage v-if="item.kind === 'user'" role="user" compact :text="item.text" />
              <AiMessage v-else-if="item.kind === 'assistant'" role="assistant" compact :text="item.text" :streaming="item.streaming">
                <template #footer>
                  <div v-if="item.records.length || (item.text && !item.streaming)" class="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <AiRecordCards v-if="item.records.length" :records="item.records" />
                    <AiCopyButton v-if="item.text && !item.streaming" :text="item.text" />
                  </div>
                </template>
              </AiMessage>
              <AiHandoffLine v-else-if="item.kind === 'agent'" :name="locale === 'en' ? item.nameEn : item.nameAr" />
              <AiWithheldLine v-else-if="item.kind === 'withheld'" :source="item.source" />
              <AiToolTrace v-else-if="item.kind === 'tool'" :summary="summary(item)" :state="item.state" :disabled="!hydrated || streaming" @retry="decide(item.callId, 'approved')" />
              <AiConfirmCard v-else-if="item.kind === 'confirm'" :summary="summary(item)" :read="item.toolKind === 'read'" :state="item.state" :latest="index === latestPending" :disabled="!hydrated || streaming || item.busy" :busy="item.busy" :note="item.busy ? t('ai.confirm.executing') : undefined" @approve="decide(item.callId, 'approved')" @reject="decide(item.callId, 'rejected')" />
              <AiDraftCard v-else :summary="summary(item)" :state="item.state" :latest="index === latestPending" :disabled="!hydrated || streaming || decidingDraftId === item.callId" :busy="decidingDraftId === item.callId" @open="openDraft(item)" @discard="discardDraft(item.callId)" />
            </template>
          </div>
        </div>
        <div v-if="conversation && !atBottom" class="pointer-events-none absolute inset-x-0 bottom-2 z-10 flex justify-center px-3">
          <UButton type="button" size="xs" color="neutral" variant="solid" class="pointer-events-auto shadow-md" icon="i-lucide-arrow-down" :disabled="!hydrated" data-testid="ai-sheet-jump-latest" :label="t('ai.thread.jumpLatest')" @click="jumpToLatest" />
        </div>
      </div>

      <div class="flex shrink-0 flex-col gap-2 bg-default p-3">
        <AiLimitNotice v-if="limit" :limit="limit" :resets-at="limitResetsAt" />
        <UAlert v-if="error" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="error">
          <template v-if="failedPrompt" #actions>
            <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="composerDisabled" :label="t('ai.composer.retry')" data-testid="ai-sheet-retry" @click="retryLastPrompt" />
          </template>
        </UAlert>
        <AiComposer v-model="composerText" compact hide-notice :disabled="composerDisabled" :pending="streaming" stoppable @send="onSend" @stop="stop">
          <AiContextChip v-if="context" :page="context.page" />
        </AiComposer>
      </div>
    </template>
  </div>
</template>
