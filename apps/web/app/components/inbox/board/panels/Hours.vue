<script setup lang="ts">
import type { InboxWorkingHours } from '@liwan/contracts'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import InboxWorkingHoursEditor from '@/components/inbox/InboxWorkingHoursEditor.vue'
import { draftToHours, hoursToDraft, hoursValid } from '@/composables/inbox/inboxAutomation'
import { useInboxWorkingHours, useSaveInboxWorkingHours } from '@/composables/inbox/useInboxAutomation'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'

// The company's working hours: the weekly grid, the timezone and the holidays that decide when the "away" message and
// the rules' hours conditions apply. A team may have its own.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const query = useInboxWorkingHours()
const { mutate: save, isPending } = useSaveInboxWorkingHours()
const { draft, dirty, reset } = useInboxBoardDraft(
  () => query.data.value, (hours: InboxWorkingHours) => hoursToDraft(hours), () => props.readonly, value => emit('update:dirty', value),
)
const valid = computed(() => draft.value !== null && hoursValid(draft.value))

function submit() {
  if (!hydrated.value || !dirty.value || !valid.value || isPending.value) return
  save(draftToHours(draft.value!), {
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
    :title="t('inbox.automation.hours.title')"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="isPending"
    :can-save="valid"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <SharedPageState :loading="!draft && !query.error.value" :error="draft ? undefined : query.error.value" @retry="query.refetch()">
      <p class="mb-4 text-sm text-muted">{{ t('inbox.automation.hours.hint') }}</p>
      <InboxWorkingHoursEditor v-if="draft" v-model="draft" :disabled="isPending || props.readonly" />
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
