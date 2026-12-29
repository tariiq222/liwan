<script setup lang="ts">
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { inboxModuleOpen, type InboxBoardChannel } from '@/composables/inbox/inboxBoardNodes'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxDepartments, usePatchInboxChannel } from '@/composables/inbox/useInboxSettings'

// The picked channel, and the team its new conversations belong to until a rule moves them.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ channel: InboxBoardChannel | null; readonly: boolean; supportReason?: string }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { features } = useInboxBoardGate()
const NONE = 'none'

const teamsOpen = computed(() => inboxModuleOpen(features, 'inbox.team') && props.channel?.department !== undefined)
const teams = useInboxDepartments(teamsOpen)
/** Support may name a channel's first team, and change none it has. */
const fenced = computed(() => props.supportReason !== undefined && !!props.channel?.department)
const readonly = computed(() => props.readonly || !teamsOpen.value || fenced.value)

const { mutate: save, isPending } = usePatchInboxChannel(() => props.channel!.id)
const { draft, dirty, reset } = useInboxBoardDraft(
  () => props.channel ?? undefined, ({ department }: Pick<InboxBoardChannel, 'department'>) => ({ department_id: department?.id ?? null }), () => readonly.value, value => emit('update:dirty', value),
)
const items = computed(() => {
  const listed = teams.data.value?.items ?? []
  const stored = props.channel?.department
  // The stored team stays named when the list does not have it.
  const unlisted = stored && !listed.some(({ id }) => id === stored.id) ? [stored] : []
  return [{ value: NONE, label: t('inboxBoard.rule.noTeam') }, ...[...listed, ...unlisted].map(({ id, name }) => ({ value: String(id), label: name }))]
})

function submit() {
  if (!hydrated.value || !dirty.value || isPending.value) return
  save(draft.value!, {
    onSuccess: (saved) => {
      reset(saved)
      toast.add({ title: t('inbox.settings.saved'), color: 'success' })
    },
    onError: e => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }),
  })
}
function cancel() {
  reset()
  emit('close')
}
</script>

<template>
  <InboxBoardPanelFrame
    :title="t('inboxBoard.units.start.title')"
    :readonly="readonly"
    :dirty="dirty"
    :pending="isPending"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <p class="text-sm text-muted">{{ props.channel ? t('inboxBoard.start.channel', { name: props.channel.name }) : t('inboxBoard.noChannel') }}</p>
    <UFormField v-if="teamsOpen && draft" :label="t('inboxBoard.start.team')" :description="fenced ? props.supportReason : t('inboxBoard.start.teamHint')">
      <USelect
        :model-value="draft.department_id === null ? NONE : String(draft.department_id)"
        :items="items"
        class="w-full"
        :disabled="!hydrated || readonly || isPending"
        data-testid="inbox-start-team"
        @update:model-value="draft.department_id = $event === NONE ? null : Number($event)"
      />
    </UFormField>
  </InboxBoardPanelFrame>
</template>
