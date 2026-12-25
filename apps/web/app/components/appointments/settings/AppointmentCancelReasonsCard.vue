<script setup lang="ts">
import type { AppointmentReason } from '@liwan/contracts'
import { useAppointmentReasonMutation } from '@/composables/appointments/useAppointmentReasons'
import { saveErrorMessage } from '@/utils/formFeedback'

// Cancel reasons edited inline: add, rename, archive and restore, with no dialogs or toasts.
const props = defineProps<{
  rows: AppointmentReason[]
  loading: boolean
  error: unknown
  canEdit: boolean
}>()
const emit = defineEmits<{ retry: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const mutation = useAppointmentReasonMutation()
const newName = ref('')
const adding = ref(false)
const savingId = ref<number | null>(null)
const resetGeneration = ref(0)
const failure = ref('')

const busy = computed(() => mutation.isPending.value || adding.value || savingId.value !== null)
const locked = computed(() => !hydrated.value || !props.canEdit || busy.value)

async function addRow() {
  const trimmed = newName.value.trim()
  if (locked.value || !trimmed) return
  failure.value = ''
  adding.value = true
  try {
    await mutation.mutateAsync({ action: 'create', body: { kind: 'cancel', name: trimmed } })
    newName.value = ''
  } catch (cause) {
    failure.value = saveErrorMessage(cause, t('appointments.settings.cancelReasons.failed'), t('errors.saveUncertain'))
  } finally {
    adding.value = false
  }
}

async function renameRow(row: AppointmentReason, name: string) {
  const trimmed = name.trim()
  if (locked.value || !trimmed || trimmed === row.name) return
  failure.value = ''
  savingId.value = row.id
  try {
    await mutation.mutateAsync({ action: 'update', id: row.id, body: { name: trimmed } })
  } catch (cause) {
    resetGeneration.value += 1
    failure.value = saveErrorMessage(cause, t('appointments.settings.cancelReasons.failed'), t('errors.saveUncertain'))
  } finally {
    savingId.value = null
  }
}

async function toggleRow(row: AppointmentReason, active: boolean) {
  if (locked.value) return
  failure.value = ''
  savingId.value = row.id
  try {
    await mutation.mutateAsync({ action: active ? 'unarchive' : 'archive', id: row.id })
  } catch (cause) {
    failure.value = saveErrorMessage(cause, t('appointments.settings.cancelReasons.failed'), t('errors.saveUncertain'))
  } finally {
    savingId.value = null
  }
}
</script>

<template>
  <SharedSettingsList
    id="cancel-reasons"
    data-testid="appointments-cancel-reasons"
    :title="t('appointments.settings.cancelReasons.title')"
    :description="t('appointments.settings.cancelReasons.hint')"
    :can-edit="canEdit"
    :message="failure"
    :loading="loading"
    :error="error"
    :empty="!rows.length"
    :adding="adding"
    :add-disabled="busy || !newName.trim()"
    @add="addRow"
    @retry="emit('retry')"
  >
    <SharedSettingsListRow
      v-for="row in rows"
      :key="`${row.id}-${resetGeneration}`"
      :name="row.name"
      :active="row.active"
      :can-edit="canEdit"
      :busy="busy"
      :maxlength="255"
      :data-testid="`appointments-cancel-reason-${row.id}`"
      @rename="name => renameRow(row, name)"
      @toggle="active => toggleRow(row, active)"
    />
    <template #add>
      <UInput
        v-model="newName"
        class="min-w-40 flex-1"
        :placeholder="t('app.list.newName')"
        :aria-label="t('appointments.settings.cancelReasons.newName')"
        :maxlength="255"
        :disabled="locked"
        data-testid="appointments-cancel-reason-input"
      />
    </template>
  </SharedSettingsList>
</template>
