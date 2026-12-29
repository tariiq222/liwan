<script setup lang="ts">
import { InboxSettingsPatchSchema, type InboxSettings } from '@liwan/contracts'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { useInboxSettings, useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'

// The panel of a step that is one number of the inbox settings, where 0 switches the step off. It sends that number alone.
const props = defineProps<{
  field: 'first_response_alert_minutes' | 'auto_close_hours'
  max: number
  title: string
  label: string
  hint: string
  testId: string
  readonly: boolean
}>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const query = useInboxSettings()
const { mutate: save, isPending } = useUpdateInboxSettings()
const { draft, dirty, reset } = useInboxBoardDraft(
  () => query.data.value,
  (settings: InboxSettings): { value: number | null } => ({ value: settings[props.field] }),
  () => props.readonly,
  value => emit('update:dirty', value),
)
const off = computed(() => !hydrated.value || isPending.value || props.readonly)
/** The body a save sends, or null while the number is empty or out of range. */
const write = computed(() => {
  const value = draft.value?.value
  if (!Number.isInteger(value)) return null
  const parsed = InboxSettingsPatchSchema.safeParse({ [props.field]: value })
  return parsed.success ? parsed.data : null
})

function submit() {
  if (off.value || !dirty.value || !write.value) return
  save(write.value, {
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
    :title="props.title"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="isPending"
    :can-save="write !== null"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <SharedPageState :loading="!draft && !query.error.value" :error="draft ? undefined : query.error.value" @retry="query.refetch()">
      <UFormField v-if="draft" :label="props.label" :help="props.hint">
        <UInputNumber v-model="draft.value" class="w-full" :min="0" :max="props.max" :disabled="off" :data-testid="props.testId" />
      </UFormField>
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
