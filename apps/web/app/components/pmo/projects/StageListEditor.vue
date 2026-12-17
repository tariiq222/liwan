<script setup lang="ts">
import { VueDraggable } from 'vue-draggable-plus'
import { moveId, stageMoveIndex, type StageMoveTarget } from '@/composables/stageOrder'

// Presentational: no composable calls here. The host (ProjectSettingsForm)
// owns the mutations and wires every emit to useAddStage/useUpdateStage/
// useReorderStages/useDeleteStage, so this component only ever reflects
// `stages` back out as edit intents; the host calls `clearNewName` and `restoreOrder` with the outcome.
interface StageRow {
  id: number | string
  name: string
  fold: boolean
  task_count?: number
}

const props = withDefaults(defineProps<{ stages: StageRow[]; busy?: boolean }>(), { busy: false })
const emit = defineEmits<{
  add: [name: string]
  rename: [id: StageRow['id'], name: string]
  fold: [id: StageRow['id'], fold: boolean]
  reorder: [ids: StageRow['id'][]]
  delete: [id: StageRow['id']]
}>()

const { t } = useI18n()
const hydrated = useHydrated()

const disabled = computed(() => !hydrated.value || props.busy)

// vue-draggable-plus mutates this local copy directly while dragging; reset
// it whenever the prop list changes from outside (server refresh after an
// add/rename/delete round-trip invalidates the project detail query).
const localStages = ref<StageRow[]>([...props.stages])
watch(
  () => props.stages,
  (v) => {
    localStages.value = [...v]
  },
  { flush: 'sync' },
)

function onDragEnd() {
  emit(
    'reorder',
    localStages.value.map((s) => s.id),
  )
}

function moveStage(stageId: StageRow['id'], target: StageMoveTarget) {
  if (disabled.value) return
  const from = localStages.value.findIndex((stage) => stage.id === stageId)
  if (from < 0) return
  const to = stageMoveIndex(localStages.value.length, from, target)
  if (from === to) return
  const next = moveId(localStages.value, from, to)
  localStages.value = next
  emit('reorder', next.map((stage) => stage.id))
}

function onHandleKeydown(event: KeyboardEvent, stage: StageRow) {
  const target: StageMoveTarget | null = event.key === 'ArrowUp'
    ? 'up'
    : event.key === 'ArrowDown'
      ? 'down'
      : event.key === 'Home'
        ? 'first'
        : event.key === 'End'
          ? 'last'
          : null
  if (!target) return
  event.preventDefault()
  moveStage(stage.id, target)
}

// --- inline rename ------------------------------------------------------------
const editingId = ref<StageRow['id'] | null>(null)
const editDraft = ref('')
const pendingDeleteId = ref<StageRow['id'] | null>(null)
// The Input sits inside v-for, so a named string ref would be marked
// ref_for by Vue and renameInputEl.value would come back as an array
// ([componentInstance]) instead of the element, leaving focus()/select()
// silently doing nothing. A function ref sidesteps that: Vue calls it with
// the element (or null on unmount) for each v-for instance individually.
const renameInputEl = shallowRef<HTMLInputElement | null>(null)

async function startRename(stage: StageRow) {
  if (disabled.value) return
  editingId.value = stage.id
  editDraft.value = stage.name
  await nextTick()
  const el = renameInputEl.value
  el?.focus()
  el?.select()
}
function cancelRename() {
  editingId.value = null
}
function commitRename(stage: StageRow) {
  editingId.value = null
  const name = editDraft.value.trim()
  if (!name || name === stage.name) return
  emit('rename', stage.id, name)
}

// --- fold --------------------------------------------------------------------
const foldOptions = computed(() => [
  { value: 'open', label: t('projects.stages.open') },
  { value: 'folded', label: t('projects.stages.folded') },
])
function onFoldChange(stage: StageRow, fold: boolean) {
  if (stage.fold === fold) return
  emit('fold', stage.id, fold)
}

// --- add ------------------------------------------------------------------------
const newName = ref('')
function submitAdd() {
  const name = newName.value.trim()
  if (!name) return
  emit('add', name)
}

// The host owns the mutations: the typed name stays until the server accepts it, and a failed reorder puts the list back.
defineExpose({
  clearNewName: () => { newName.value = '' },
  restoreOrder: () => { localStages.value = [...props.stages] },
})

function requestDelete(stageId: StageRow['id']) {
  if (disabled.value) return
  pendingDeleteId.value = stageId
}

function cancelDelete() {
  if (!props.busy) pendingDeleteId.value = null
}

function confirmDelete(stageId: StageRow['id']) {
  if (pendingDeleteId.value !== stageId || disabled.value) return
  pendingDeleteId.value = null
  emit('delete', stageId)
}
</script>

<template>
  <div class="grid max-w-4xl gap-3">
    <p v-if="stages.length === 0" class="text-sm text-muted">{{ t('projects.stages.empty') }}</p>
    <p v-else id="stage-reorder-help" class="text-xs text-toned">{{ t('projects.stages.reorderHelp') }}</p>

    <VueDraggable v-model="localStages" :disabled="disabled" handle=".stage-drag-handle" :animation="150" class="grid gap-2" @end="onDragEnd">
      <SharedSubCard v-for="stage in localStages" :key="stage.id" data-testid="stage-row" class="flex flex-wrap items-center gap-3">
        <div class="flex min-w-36 flex-1 items-center gap-2">
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            square
            class="stage-drag-handle shrink-0 rounded-inner p-1 text-muted outline-none focus-visible:ring-2 focus-visible:ring-primary"
            :class="disabled ? 'cursor-not-allowed' : 'cursor-grab'"
            :disabled="disabled"
            :title="t('projects.stages.reorderHint')"
            :aria-label="t('projects.stages.reorder', { name: stage.name })"
            aria-describedby="stage-reorder-help"
            @keydown="onHandleKeydown($event, stage)"
          >
            <UIcon name="i-lucide-grip-vertical" class="size-4" />
          </UButton>

          <UFormField v-if="editingId === stage.id" :label="t('projects.stages.rename')" class="min-w-0 flex-1">
            <UInput
              :id="`stage-rename-${stage.id}`"
              :ref="(el) => { if (stage.id === editingId) renameInputEl = (el as any)?.inputRef ?? (el as any)?.$el ?? el ?? null }"
              v-model="editDraft"
              class="w-full"
              size="sm"
              :disabled="disabled"
              @keydown.enter="($event.target as HTMLInputElement).blur()"
              @keydown.escape.stop.prevent="cancelRename"
              @blur="commitRename(stage)"
            />
          </UFormField>
          <span v-else class="min-w-0 flex-1 truncate px-1 text-start text-sm font-medium text-highlighted">{{ stage.name }}</span>
        </div>

        <div class="flex shrink-0 items-center gap-2 text-sm" data-testid="stage-fold-control">
          <span class="text-xs text-muted">{{ t('projects.stages.boardColumn') }}</span>
          <SharedSegmentedControl
            size="sm"
            :model-value="stage.fold ? 'folded' : 'open'"
            :items="foldOptions"
            :label="`${t('projects.stages.boardColumn')}: ${stage.name}`"
            :disabled="disabled"
            @update:model-value="onFoldChange(stage, $event === 'folded')"
          />
        </div>

        <div class="flex shrink-0 items-center gap-1">
          <UTooltip v-if="editingId !== stage.id" :text="t('projects.stages.rename')">
            <UButton
              type="button"
              color="neutral"
              variant="ghost"
              square
              icon="i-lucide-pencil"
              :disabled="disabled"
              :aria-label="t('projects.stages.rename')"
              @click="startRename(stage)"
            />
          </UTooltip>

          <UButton
            v-if="(stage.task_count ?? 0) === 0"
            color="neutral"
            variant="ghost"
            square
            type="button"
            data-testid="stage-delete"
            icon="i-lucide-trash-2"
            :aria-label="t('projects.stages.delete')"
            :disabled="disabled"
            @click="requestDelete(stage.id)"
          />
          <UTooltip v-else :text="t('projects.stages.notEmpty', { count: stage.task_count ?? 0 }, stage.task_count ?? 0)" :delay-duration="0">
            <span>
              <UButton color="neutral" variant="ghost" square type="button" data-testid="stage-delete" icon="i-lucide-trash-2" :aria-label="t('projects.stages.delete')" disabled />
            </span>
          </UTooltip>
        </div>

        <SharedInlineConfirm
          v-if="(stage.task_count ?? 0) === 0 && pendingDeleteId === stage.id"
          class="basis-full"
          data-testid="stage-delete-confirm"
          :title="t('projects.stages.deleteConfirm')"
          :confirm-label="t('projects.stages.delete')"
          :pending="props.busy"
          @cancel="cancelDelete"
          @confirm="confirmDelete(stage.id)"
        />
      </SharedSubCard>
    </VueDraggable>

    <div class="grid max-w-md gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
      <UFormField :label="t('projects.stages.addPlaceholder')">
        <UInput
          id="stage-add-name"
          v-model="newName"
          class="w-full"
          :placeholder="t('projects.stages.addPlaceholder')"
          data-testid="stage-add-input"
          :disabled="disabled"
          @keydown.enter="submitAdd"
        />
      </UFormField>
      <UButton
        type="button"
        :color="newName.trim() ? 'primary' : 'neutral'"
        :variant="newName.trim() ? 'solid' : 'outline'"
        icon="i-lucide-plus"
        :disabled="disabled || !newName.trim()"
        :label="t('projects.stages.add')"
        data-testid="stage-add-button"
        @click="submitAdd"
      />
    </div>
  </div>
</template>
