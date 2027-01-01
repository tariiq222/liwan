<script setup lang="ts">
import { useMediaQuery } from '@vueuse/core'
import { useQueryClient } from '@tanstack/vue-query'
import AiAvatar from '@/components/ai/AiAvatar.vue'
import AiComposer from '@/components/ai/AiComposer.vue'
import AiConfirmCard from '@/components/ai/AiConfirmCard.vue'
import AiContextChip from '@/components/ai/AiContextChip.vue'
import AiCopyButton from '@/components/ai/AiCopyButton.vue'
import AiDraftCard from '@/components/ai/AiDraftCard.vue'
import AiLimitNotice from '@/components/ai/AiLimitNotice.vue'
import AiMessage from '@/components/ai/AiMessage.vue'
import AiRecordCards from '@/components/ai/AiRecordCards.vue'
import AiRunList from '@/components/ai/AiRunList.vue'
import AiSuggestionChips from '@/components/ai/AiSuggestionChips.vue'
import AiToolTrace from '@/components/ai/AiToolTrace.vue'
import type { AiConversationMode } from '@liwan/contracts'
import { useAiConversation } from '@/composables/useAiConversation'
import { isBlockingLimit, useAiRun } from '@/composables/useAiRun'
import { aiRunKeys, useAiRuns } from '@/composables/useAiRuns'
import { useAssistantSheet } from '@/composables/useAssistantSheet'
import { parseAiContext } from '@/utils/aiContext'
import { forgetCreatedId, parseCreatedId, prepareDraftHandoff, readCreatedId, rememberCreatedId } from '@/utils/aiDraft'
import { AI_HELP_STARTER_KEYS, AI_STARTER_KEYS } from '@/utils/aiSuggestions'
import { itemSummary, latestPendingIndex } from '@/utils/aiThread'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const config = useRuntimeConfig()
const { runId, mode: runMode, status, items, limit, limitResetsAt, error, failedPrompt, unavailable, send, decide, load, stop, reset } = useAiRun()
const queryClient = useQueryClient()
const { me } = useMe()
const { data: runList } = useAiRuns(false)
const { currentRunId, newRunTick } = useAiConversation()
const { returnToDocked } = useAssistantSheet()
const identity = computed(() => me.value ? `${me.value.company.id}:${me.value.id}` : null)
const composerText = ref('')
const decidingDraftId = ref<string | null>(null)

const disabledByConfig = computed(() => !config.public.aiEnabled)
const showUnavailable = computed(() => disabledByConfig.value || unavailable.value)

// On desktop (>= 1100px) `AiSidebar` owns the one mounted `AiRunList`; below 1100px (tablet + phone) this page mounts the inline disclosure.
const isDesktop = useMediaQuery('(min-width: 1100px)', { ssrWidth: 1280 })

// `?context=project:12` comes from the page the user opened the assistant from.
const context = computed(() => parseAiContext(route.query.context))
// `?mode=setup` (from the AI settings) or `?mode=help` (from the help entries) chooses the mode of a NEW conversation only.
const queryMode = computed<AiConversationMode | null>(() => (route.query.mode === 'setup' || route.query.mode === 'help' ? route.query.mode : null))
// An open conversation (or one opened by `?run=`) keeps the mode it started in, which the server reports: the URL cannot change it.
const mode = computed<AiConversationMode | null>(() => {
  if (runId.value === null && typeof route.query.run !== 'string') return queryMode.value
  return runMode.value === 'setup' || runMode.value === 'help' ? runMode.value : null
})
// The help entry keeps the page the assistant was opened from, so the help agent knows which page is meant.
const helpTo = computed(() => ({ path: '/ai', query: { mode: 'help', ...(typeof route.query.context === 'string' ? { context: route.query.context } : {}) } }))
const generalTo = computed(() => ({ path: '/ai', ...(typeof route.query.context === 'string' ? { query: { context: route.query.context } } : {}) }))
const streaming = computed(() => status.value === 'streaming')
// A pending card is answered before another message: the service holds one pending call per run.
const composerDisabled = computed(() => !hydrated.value || isBlockingLimit(limit.value) || status.value === 'waiting_user')
// Only the newest pending confirm/draft card is the page's one `action` block (DESIGN.md); older pending ones are tinted.
const latestPending = computed(() => latestPendingIndex(items.value))
const conversation = computed(() => items.value.length > 0)
const firstName = computed(() => me.value?.name.trim().split(/\s+/)[0] ?? '')
// The open run's name as the history list shows it; a run not in the list yet (just started, or archived) is named by its first question.
const runTitle = computed(() => {
  const listed = runList.value?.items.find(run => run.run_id === runId.value)?.title
  const firstQuestion = items.value.find(item => item.kind === 'user')
  return listed ?? (firstQuestion?.kind === 'user' ? firstQuestion.text : t('ai.history.untitled'))
})
const starters = computed(() => mode.value === 'help' ? AI_HELP_STARTER_KEYS.map(key => t(`ai.helpStarters.${key}`)) : AI_STARTER_KEYS.map(key => t(`ai.starters.${key}`)))

// Stay at the bottom while the reader is there, and always after their own message or a reopened run.
const NEAR_BOTTOM_PX = 120
const scroller = ref<HTMLElement | null>(null)
const atBottom = ref(true)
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
  const near = !el || el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_PX
  const follow = near || before.length === 0 || now.at(-1)?.kind === 'user'
  await nextTick()
  if (follow && scroller.value) {
    scroller.value.scrollTop = scroller.value.scrollHeight
    atBottom.value = true
  } else {
    onThreadScroll()
  }
})
const summary = (item: { summaryAr: string | null; summaryEn: string | null }) => itemSummary(item, locale.value)

// The route loader owns opening runs; ending the shared conversation or changing identity
// must also clear this page's local transcript, including a load not yet published as a run id.
watch([identity, currentRunId], ([owner, id], [beforeOwner]) => {
  if (owner === beforeOwner && id !== null) return
  reset()
  if (route.path !== '/ai') return
  const { run: _run, resume: _resume, created: _created, ...query } = route.query
  if (_run !== undefined || _resume !== undefined || _created !== undefined) void router.replace({ path: '/ai', query })
}, { flush: 'sync' })

// Reopen a run by link/refresh; a `resume` query means the create page finished (or left) a draft.
onMounted(async () => {
  if (disabledByConfig.value) return
  // Without `?run=` the conversation the sheet has open continues here, except that a free agent always starts
  // a conversation of its own (an ordinary one would keep its mode and never offer that agent's tools).
  if (queryMode.value && typeof route.query.run !== 'string') currentRunId.value = null
  const id = typeof route.query.run === 'string' ? route.query.run : currentRunId.value
  if (!id) return
  const owner = identity.value
  const resume = typeof route.query.resume === 'string' ? route.query.resume : null
  const created = parseCreatedId(route.query.created)
  // Kept before anything can fail, until the decision reaches the server: a failed load or decide cannot lose the project.
  if (resume && created !== null) rememberCreatedId(id, resume, created)
  await load(id)
  if (identity.value !== owner || runId.value !== id) return
  // The query goes first, so a refresh during the answer cannot resume a second time.
  if (resume) {
    const { resume: _resume, created: _created, ...rest } = route.query
    await router.replace({ path: '/ai', query: rest })
  }
  // A draft whose project already exists is finished with it, never opened again.
  const finished = items.value.find(item => item.kind === 'draft' && item.state === 'pending' && readCreatedId(id, item.callId) !== null)
  const callId = resume ?? (finished && 'callId' in finished ? finished.callId : null)
  if (callId) await resumeDraft(id, callId, resume !== null)
})

async function resumeDraft(id: string, callId: string, cancellable: boolean) {
  // One resume only: the service accepts a pending call_id once (a second call answers 409).
  const card = items.value.find(item => item.kind === 'draft' && item.callId === callId)
  if (!runId.value || card?.kind !== 'draft' || card.state !== 'pending') return
  const createdId = readCreatedId(id, callId)
  // Leaving the create page without a project is a rejection; a remembered id without that query is only a retry of the approval.
  if (createdId === null && !cancellable) return
  const accepted = await decide(callId, createdId === null ? 'rejected' : 'approved', createdId === null ? undefined : { id: createdId })
  if (accepted) forgetCreatedId(id, callId)
}

function openDraft(item: { callId: string; tool: string; payload: Record<string, unknown> }) {
  if (!runId.value) return
  // The project of this draft already exists (an earlier decision failed): finish that, do not create another.
  if (readCreatedId(runId.value, item.callId) !== null) {
    void resumeDraft(runId.value, item.callId, false)
    return
  }
  void router.push(prepareDraftHandoff(runId.value, item))
}

async function onSend(text: string) {
  const ok = await send(text, context.value, mode.value ?? undefined)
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

// The address follows the conversation as soon as the service names it, so a new-conversation click always changes the route.
watch(runId, async (id) => {
  // Leaving the page empties its own run; the shared conversation (the sheet's) must survive that.
  if (route.path !== '/ai') return
  if (id) currentRunId.value = id
  if (id && route.query.run !== id) await router.replace({ path: '/ai', query: { ...route.query, run: id } })
}, { flush: 'sync' })

// Opening a free agent while this page is already shown starts a fresh conversation with it.
watch(queryMode, (now) => {
  if (now && typeof route.query.run !== 'string') currentRunId.value = null
})

// "New" on a bare `/ai` changes no route, so no watcher fires: it clears a failed conversation that has no run id here.
function startNew() {
  reset()
  currentRunId.value = null
}

// Clicking "New conversation" from `AiSidebar` (which lives outside this page) increments `newRunTick`.
watch(() => newRunTick?.value, () => {
  if (route.path === '/ai') startNew()
})

// The history list opens another conversation or starts a new one by changing `?run=` (back/forward do the same).
watch(() => route.query.run, async (value) => {
  // Navigating away drops the query too: that is not "start a new conversation".
  if (route.path !== '/ai') return
  const id = typeof value === 'string' ? value : null
  if (id === null) {
    currentRunId.value = null
    reset()
    return
  }
  if (id === runId.value) return
  reset()
  await load(id)
})

// A conversation that was created, answered or decided changes the history list: fetch it again once the stream settles.
watch(status, (now, before) => {
  if (before === 'streaming' && now !== 'streaming') void queryClient.invalidateQueries({ queryKey: aiRunKeys.all })
})
</script>

<template>
  <SharedPageContainer data-template="ai-conversation" class="flex min-h-0 flex-1 flex-col gap-0">
    <header class="flex h-14 shrink-0 items-center justify-between gap-3 px-4 md:px-6" data-testid="ai-topbar">
      <div class="flex min-w-0 items-center gap-2">
        <h1 v-if="conversation" dir="auto" class="min-w-0 truncate text-sm font-semibold text-highlighted">{{ runTitle }}</h1>
        <h1 v-else class="sr-only">{{ t('ai.title') }}</h1>
        <AiContextChip v-if="context" :page="context.page" />
        <UBadge
          v-if="mode"
          color="neutral"
          variant="soft"
          size="sm"
          :icon="mode === 'help' ? 'i-lucide-circle-help' : 'i-lucide-wand-sparkles'"
          :title="t(`ai.${mode}.banner`)"
          :data-testid="`ai-${mode}-banner`"
        >
          {{ t(`ai.${mode}.open`) }}
        </UBadge>
      </div>
      <UButton
        type="button"
        color="neutral"
        variant="ghost"
        size="sm"
        class="liwan-touch-target shrink-0"
        icon="i-lucide-panel-left"
        :ui="{ leadingIcon: 'ltr:rotate-180' }"
        :disabled="!hydrated"
        :label="t('ai.full.openSidePanel')"
        data-testid="ai-dock-return"
        @click="returnToDocked?.()"
      />
    </header>

    <div v-if="!isDesktop && !showUnavailable" class="shrink-0 px-4 pb-2">
      <AiRunList disclosure @new="startNew" />
    </div>

    <div v-if="showUnavailable" class="flex min-h-0 flex-1 items-center justify-center p-4">
      <SharedEmptyState icon="i-lucide-sparkles" bordered :title="t('ai.errors.unavailable')" data-testid="ai-unavailable" />
    </div>

    <div v-else-if="!conversation" class="flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-4 pb-12 pt-4" data-testid="ai-empty">
      <div class="mx-auto my-auto flex w-full max-w-2xl flex-col items-center gap-6">
        <div class="flex flex-col items-center gap-3 text-center">
          <AiAvatar size="lg" />
          <h2 class="font-display text-center text-2xl font-bold text-highlighted">
            {{ firstName ? t('ai.greeting', { name: firstName }) : t('ai.greetingAnonymous') }}
          </h2>
          <p v-if="mode" class="max-w-lg text-sm text-muted">{{ t(`ai.${mode}.banner`) }}</p>
        </div>

        <div v-if="limit || error" class="flex w-full flex-col gap-3">
          <AiLimitNotice v-if="limit" :limit="limit" :resets-at="limitResetsAt" />
          <UAlert v-if="error" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="error">
            <template v-if="failedPrompt" #actions>
              <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="composerDisabled" :label="t('ai.composer.retry')" data-testid="ai-retry" @click="retryLastPrompt" />
            </template>
          </UAlert>
        </div>

        <AiComposer v-model="composerText" class="w-full" :disabled="composerDisabled" :pending="streaming" stoppable @send="onSend" @stop="stop">
          <UButton
            v-if="!mode"
            :to="helpTo"
            color="neutral"
            variant="ghost"
            size="xs"
            class="liwan-touch-target"
            icon="i-lucide-circle-help"
            :label="t(context ? 'ai.help.askPage' : 'ai.help.open')"
            data-testid="ai-help-open"
          />
          <UButton
            v-else
            :to="generalTo"
            color="neutral"
            variant="ghost"
            size="xs"
            class="liwan-touch-target"
            icon="i-lucide-sparkles"
            :label="t('ai.mode.general')"
            data-testid="ai-help-open"
          />
        </AiComposer>

        <AiSuggestionChips class="justify-center" :items="starters" :label="t('ai.starters.label')" :disabled="composerDisabled" @pick="onSend" />
      </div>
    </div>

    <div v-else class="flex min-h-0 flex-1 flex-col">
      <div class="relative flex min-h-0 flex-1 flex-col">
        <div ref="scroller" class="min-h-0 flex-1 overflow-y-auto overscroll-y-contain px-4 py-6" @scroll="onThreadScroll">
          <div class="mx-auto flex w-full max-w-180 flex-col gap-6" role="log" aria-live="polite">
            <template v-for="(item, index) in items" :key="index">
              <AiMessage v-if="item.kind === 'user'" role="user" :text="item.text" />
              <AiMessage v-else-if="item.kind === 'assistant'" role="assistant" :text="item.text" :streaming="item.streaming">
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
        <div v-if="!atBottom" class="pointer-events-none absolute inset-x-0 bottom-3 z-10 flex justify-center px-4">
          <UButton type="button" size="sm" color="neutral" variant="solid" class="pointer-events-auto shadow-md" icon="i-lucide-arrow-down" :disabled="!hydrated" data-testid="ai-jump-latest" :label="t('ai.thread.jumpLatest')" @click="jumpToLatest" />
        </div>
      </div>

      <div class="shrink-0 bg-default px-4 pb-4 pt-2">
        <div class="mx-auto flex w-full max-w-180 flex-col gap-2">
          <AiLimitNotice v-if="limit" :limit="limit" :resets-at="limitResetsAt" />
          <UAlert v-if="error" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="error">
            <template v-if="failedPrompt" #actions>
              <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="composerDisabled" :label="t('ai.composer.retry')" data-testid="ai-retry" @click="retryLastPrompt" />
            </template>
          </UAlert>
          <AiComposer v-model="composerText" compact :disabled="composerDisabled" :pending="streaming" stoppable @send="onSend" @stop="stop" />
        </div>
      </div>
    </div>
  </SharedPageContainer>
</template>
