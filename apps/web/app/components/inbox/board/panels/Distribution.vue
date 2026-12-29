<script setup lang="ts">
import type { InboxAssignmentPolicy, InboxSettings, InboxUnavailableRelease } from '@liwan/contracts'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { ASSIGNMENT_POLICIES, useInboxSettings, useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'

// Who gets a conversation the rules left without an assignee, and what happens to those of an agent who becomes
// unavailable. Both belong to the team module, which is writable whenever this step is open to change.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const query = useInboxSettings()
const { mutate: save, isPending } = useUpdateInboxSettings()
const { draft, dirty, reset, changes } = useInboxBoardDraft(
  () => query.data.value,
  ({ assignment_policy, unavailable_release }: InboxSettings) => ({ assignment_policy, unavailable_release }),
  () => props.readonly,
  value => emit('update:dirty', value),
)
const off = computed(() => !hydrated.value || isPending.value || props.readonly)
const RELEASES: readonly InboxUnavailableRelease[] = ['keep', 'release']
const assignments = computed(() => ASSIGNMENT_POLICIES.map(value => ({ value, label: t(`inboxBoard.distribution.assignment.${value}`), description: t(`inboxBoard.distribution.assignmentHint.${value}`) })))
const releases = computed(() => RELEASES.map(value => ({ value, label: t(`inboxBoard.distribution.release.${value}`), description: t(`inboxBoard.distribution.releaseHint.${value}`) })))

function submit() {
  if (off.value || !dirty.value) return
  save(changes(), {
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
    :title="t('inboxBoard.units.distribution.title')"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="isPending"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <SharedPageState :loading="!draft && !query.error.value" :error="draft ? undefined : query.error.value" @retry="query.refetch()">
      <div v-if="draft" class="flex flex-col gap-4">
        <UFormField :label="t('inboxBoard.distribution.assignmentLabel')" :description="t('inboxBoard.distribution.assignmentDescription')">
          <SharedOptionCards :model-value="draft.assignment_policy" :options="assignments" :label="t('inboxBoard.distribution.assignmentLabel')" :disabled="off" data-testid="inbox-assignment" @update:model-value="draft.assignment_policy = $event as InboxAssignmentPolicy" />
        </UFormField>
        <UFormField :label="t('inboxBoard.distribution.releaseLabel')" :description="t('inboxBoard.distribution.releaseDescription')">
          <SharedOptionCards :model-value="draft.unavailable_release" :options="releases" :label="t('inboxBoard.distribution.releaseLabel')" :disabled="off" data-testid="inbox-unavailable-release" @update:model-value="draft.unavailable_release = $event as InboxUnavailableRelease" />
        </UFormField>
      </div>
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
