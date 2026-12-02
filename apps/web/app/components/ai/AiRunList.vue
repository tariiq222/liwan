<script setup lang="ts">
import { formatDate, formatTime } from '@liwan/ui/app/utils/formatDate'
import { AI_RUN_TITLE_MAX_CHARS, AiRunPatchSchema, type AiRunSummary } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useAiRunActions, useAiRuns } from '@/composables/useAiRuns'
import { filterRunsByTitle, groupRunsByDate } from '@/utils/aiRunGroups'

// The history pane of the /ai page: the user's own conversations in a 24px card beside the open thread (from 1024px); below
// that the page mounts this same component with `disclosure`: a toggle that opens the list inline (never an overlay) and closes
// again when a conversation or "new" is chosen. The runs are grouped by date and filtered live by the search field (client side,
// over the loaded titles).
// The selected one is the `?run=` of the route; the page reacts to the route, so the rows only link. A row can be renamed in
// place or archived (both reversible); the archived ones are one toggle away and an open conversation stays open when archived.
const props = defineProps<{ disclosure?: boolean }>()
// The "new" link goes to `/ai`, which changes nothing on a bare `/ai`: the page starts the fresh conversation itself.
const emit = defineEmits<{ new: [] }>()
// Touch targets below 768px are 44px (DESIGN.md); the inline disclosure body is capped so it scrolls inside itself.
const TOUCH_TARGET = 'liwan-touch-target'
const TOUCH_TARGET_BUTTONS = 'liwan-touch-target-buttons'
const TOUCH_TARGET_ROW_ACTION = 'liwan-touch-target-row-actions'
const DISCLOSURE_BODY = 'liwan-disclosure-body border-t border-default'
const route = useRoute()
const { t } = useI18n()
const toast = useToast()
const hydrated = useHydrated()
const showArchived = ref(false)
const { data, isLoading, isError, error, refetch } = useAiRuns(showArchived)
const { rename, setArchived } = useAiRunActions()
const items = computed(() => data.value?.items ?? [])
const open = ref(false)
const expanded = computed(() => !props.disclosure || open.value)
const closeOnNavigate = (event: MouseEvent) => {
  if (props.disclosure && (event.target as HTMLElement).closest('a')) open.value = false
}
const selectedId = computed(() => (typeof route.query.run === 'string' ? route.query.run : null))

const isToday = (value: string) => new Date(value).toDateString() === new Date().toDateString()
const shortDate = (run: AiRunSummary) => (isToday(run.updated_at) ? formatTime(run.updated_at) : formatDate(run.updated_at))
const hint = (run: AiRunSummary) => (run.status === 'waiting_user' ? t('ai.history.waiting') : run.status === 'failed' ? t('ai.history.failed') : null)
const titleOf = (run: AiRunSummary) => run.title ?? t('ai.history.untitled')
const query = ref('')
const groups = computed(() => groupRunsByDate(filterRunsByTitle(items.value, query.value, titleOf)))
const emptyText = computed(() => (query.value.trim() ? t('ai.history.noMatch') : showArchived.value ? t('ai.history.emptyArchived') : t('ai.history.empty')))

const announcement = ref('')
const views = computed(() => [
  { value: 'active', label: t('ai.history.views.active'), testId: 'ai-view-active' },
  { value: 'archived', label: t('ai.history.views.archived'), testId: 'ai-view-archived' },
])

const failure = (e: unknown) => (e instanceof ApiError ? e.message : t('errors.generic'))

async function toggleArchived(run: AiRunSummary) {
  try {
    await setArchived(run.run_id, !run.archived)
    announcement.value = t(run.archived ? 'ai.history.announce.unarchived' : 'ai.history.announce.archived')
  } catch (e) {
    toast.add({ title: failure(e), color: 'error' })
  }
}

const editingId = ref<string | null>(null)
const draft = ref('')
const renameError = ref('')
const saving = ref(false)
let editor: { inputRef?: HTMLInputElement | null } | null = null // a ref inside v-for: only the open editor is kept
const bindEditor = (el: unknown) => { editor = el as typeof editor }

async function startRename(run: AiRunSummary) {
  editingId.value = run.run_id
  draft.value = run.title ?? ''
  renameError.value = ''
  // The row menu hands focus back to its button as it closes; take it for the input after that.
  await nextTick()
  setTimeout(() => { editor?.inputRef?.focus(); editor?.inputRef?.select() }, 0)
}

function cancelRename() {
  editingId.value = null
  renameError.value = ''
}

/** Enter and blur save; an unchanged name just closes the editor, an invalid or refused one keeps it open with the reason beside it. */
async function commitRename(run: AiRunSummary) {
  if (editingId.value !== run.run_id || saving.value) return
  const title = draft.value.trim()
  if (title === (run.title ?? '')) return cancelRename()
  if (!AiRunPatchSchema.safeParse({ title }).success) {
    renameError.value = t('ai.history.rename.invalid', { max: AI_RUN_TITLE_MAX_CHARS })
    return
  }
  saving.value = true
  try {
    await rename(run.run_id, title)
    announcement.value = t('ai.history.announce.renamed')
    cancelRename()
  } catch (e) {
    renameError.value = failure(e)
  } finally {
    saving.value = false
  }
}

const actionsOf = (run: AiRunSummary) => [
  { label: t('ai.history.actions.rename'), icon: 'i-lucide-pencil' as const, onSelect: () => startRename(run) },
  run.archived
    ? { label: t('ai.history.actions.unarchive'), icon: 'i-lucide-archive-restore' as const, onSelect: () => toggleArchived(run) }
    : { label: t('ai.history.actions.archive'), icon: 'i-lucide-archive' as const, onSelect: () => toggleArchived(run) },
]
</script>

<template>
  <section
    :class="disclosure ? 'rounded-control ring ring-default' : 'flex min-h-0 flex-col overflow-hidden rounded-surface border-[1.5px] border-default bg-default'"
    data-testid="ai-run-list"
    :aria-label="t('ai.history.title')"
  >
    <UButton
      v-if="disclosure"
      type="button"
      block
      color="neutral"
      variant="ghost"
      size="lg"
      :class="[TOUCH_TARGET, 'justify-between']"
      icon="i-lucide-messages-square"
      :trailing-icon="open ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'"
      :label="t('ai.history.title')"
      :disabled="!hydrated"
      :aria-expanded="open"
      aria-controls="ai-run-list-body"
      data-testid="ai-history-toggle"
      @click="open = !open"
    />
    <h2 v-else class="px-4 pt-4 text-base font-semibold text-highlighted">{{ t('ai.history.title') }}</h2>
    <div
      v-if="expanded"
      id="ai-run-list-body"
      :class="['flex min-h-0 flex-col', disclosure ? DISCLOSURE_BODY : 'flex-1']"
      data-testid="ai-run-list-body"
      @click="closeOnNavigate"
    >
      <div class="flex flex-col gap-2 p-3">
        <UButton to="/ai" block :class="TOUCH_TARGET" icon="i-lucide-plus" :label="t('ai.history.new')" data-testid="ai-new-run" @click="emit('new')" />
        <UButton to="/ai/memory" block color="neutral" variant="ghost" :class="TOUCH_TARGET" icon="i-lucide-brain" :label="t('ai.memory.title')" data-testid="ai-memory-link" />
        <UInput v-model="query" :disabled="!hydrated" type="search" size="sm" class="w-full" icon="i-lucide-search" :placeholder="t('ai.history.search')" :aria-label="t('ai.history.search')" data-testid="ai-run-search">
          <template v-if="query" #trailing>
            <UButton type="button" color="neutral" variant="ghost" size="xs" square icon="i-lucide-x" :aria-label="t('ai.history.clearSearch')" :disabled="!hydrated" data-testid="ai-run-search-clear" @click="query = ''" />
          </template>
        </UInput>
        <SharedSegmentedControl
          block
          :class="TOUCH_TARGET_BUTTONS"
          :label="t('ai.history.views.label')"
          :items="views"
          :model-value="showArchived ? 'archived' : 'active'"
          @update:model-value="showArchived = $event === 'archived'"
        />
      </div>
      <p class="sr-only" role="status" data-testid="ai-run-announcement">{{ announcement }}</p>
      <SharedPageState empty-icon="i-lucide-sparkles"
        :loading="!hydrated || isLoading"
        :error="isError ? error : undefined"
        :empty="!groups.length"
        :empty-text="emptyText"
        @retry="refetch()"
      >
        <div class="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
          <section v-for="group in groups" :key="group.key" :aria-label="t(`ai.history.groups.${group.key}`)" class="flex flex-col gap-0.5 pb-2">
            <h3 class="px-2 py-1 text-xs text-muted">{{ t(`ai.history.groups.${group.key}`) }}</h3>
            <ul class="flex flex-col gap-0.5">
              <li v-for="run in group.runs" :key="run.run_id" class="flex items-start">
                <form v-if="editingId === run.run_id" class="flex min-w-0 flex-1 flex-col gap-1 px-2 py-2" data-testid="ai-run-rename" @submit.prevent="commitRename(run)">
                  <div class="flex items-center gap-1">
                    <UInput
                      :ref="bindEditor"
                      v-model="draft"
                      size="sm"
                      dir="auto"
                      class="min-w-0 flex-1"
                      :maxlength="AI_RUN_TITLE_MAX_CHARS"
                      :readonly="saving"
                      :aria-label="t('ai.history.rename.label')"
                      :aria-invalid="Boolean(renameError)"
                      :aria-describedby="renameError ? `ai-rename-error-${run.run_id}` : undefined"
                      data-testid="ai-run-rename-input"
                      @keydown.esc.prevent="cancelRename"
                      @blur="commitRename(run)"
                    />
                    <UButton
                      type="button"
                      color="neutral"
                      variant="ghost"
                      size="xs"
                      square
                      class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11 shrink-0"
                      icon="i-lucide-x"
                      :aria-label="t('ai.history.rename.cancel')"
                      :disabled="saving"
                      data-testid="ai-run-rename-cancel"
                      @mousedown.prevent
                      @click="cancelRename"
                    />
                  </div>
                  <p v-if="renameError" :id="`ai-rename-error-${run.run_id}`" role="alert" class="text-xs text-error" data-testid="ai-run-rename-error">{{ renameError }}</p>
                </form>
                <template v-else>
                  <NuxtLink
                    :to="{ path: '/ai', query: { run: run.run_id } }"
                    class="flex min-w-0 flex-1 flex-col gap-0.5 rounded-control px-3 py-2 text-start hover:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary data-[selected=true]:bg-(--liwan-nav-active) data-[selected=true]:text-(--liwan-rail-active-ink)"
                    :data-selected="run.run_id === selectedId"
                    :aria-current="run.run_id === selectedId ? 'page' : undefined"
                    data-testid="ai-run-item"
                  >
                    <span dir="auto" :class="['truncate text-sm font-medium', run.run_id === selectedId ? 'text-(--liwan-rail-active-ink)' : 'text-highlighted']">{{ titleOf(run) }}</span>
                    <span class="flex items-center justify-between gap-2 text-xs text-muted">
                      <time :datetime="run.updated_at">{{ shortDate(run) }}</time>
                      <span v-if="hint(run)" :class="run.status === 'failed' ? 'text-error' : 'liwan-status-text-warning'">{{ hint(run) }}</span>
                    </span>
                  </NuxtLink>
                  <div :class="['shrink-0 pt-1 max-md:self-center max-md:pt-0', TOUCH_TARGET_ROW_ACTION]">
                    <SharedRowActions :actions="actionsOf(run)" :label="t('ai.history.actions.menu', { title: titleOf(run) })" />
                  </div>
                </template>
              </li>
            </ul>
          </section>
        </div>
      </SharedPageState>
      <p class="m-3 mt-auto rounded-control bg-elevated p-3 text-xs leading-6 text-muted" data-testid="ai-privacy-note">{{ t('ai.history.privacy') }}</p>
    </div>
  </section>
</template>
