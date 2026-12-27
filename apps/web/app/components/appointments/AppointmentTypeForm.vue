<script setup lang="ts">
import type { AppointmentType } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { useAppointmentCombinations } from '@/composables/appointments/useAppointmentCombinations'
import { useAppointmentTypeMutation } from '@/composables/appointments/useAppointmentTypes'

const props = defineProps<{
  type?: AppointmentType | null
  backTo: string
  panel?: boolean
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const mutation = useAppointmentTypeMutation()
const combinations = useAppointmentCombinations(hydrated)
const combinationIds = ref<string[]>([])
const combinationItems = computed(() => (combinations.data.value?.items ?? []).map(item => ({ value: String(item.id), label: item.name })))

const name = ref('')
const durationMinutes = ref('30')
const slotMinutes = ref('30')
const ownDeadlineHours = ref('')
const location = ref('')
const videocallLocation = ref('')
const submitted = ref(false)
const saved = ref(false)
const failure = ref<string | null>(null)
const formEl = ref<HTMLFormElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)

function sync(record: AppointmentType | null | undefined) {
  combinationIds.value = (record?.combination_ids ?? []).map(String)
  name.value = record?.name ?? ''
  durationMinutes.value = record ? String(record.duration_minutes) : '30'
  slotMinutes.value = record ? String(record.slot_minutes) : '30'
  ownDeadlineHours.value = record?.own_deadline_hours != null ? String(record.own_deadline_hours) : ''
  location.value = record?.location ?? ''
  videocallLocation.value = record?.videocall_location ?? ''
}

let initialised = false
watch(() => props.type, (record, previous) => {
  if (initialised && previous?.id === record?.id && dirty.value) return
  initialised = true
  sync(record)
}, { immediate: true })

function parseIntInRange(raw: string, min: number, max: number): number | null {
  const trimmed = raw.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const value = Number(trimmed)
  return Number.isSafeInteger(value) && value >= min && value <= max ? value : null
}

const nameError = computed(() => !name.value.trim() ? t('appointments.types.form.nameRequired') : undefined)
const durationParsed = computed(() => parseIntInRange(durationMinutes.value, 1, 1440))
const durationError = computed(() => durationParsed.value === null ? t('appointments.types.form.durationInvalid') : undefined)
const slotParsed = computed(() => parseIntInRange(slotMinutes.value, 5, 480))
const slotError = computed(() => slotParsed.value === null ? t('appointments.types.form.slotInvalid') : undefined)
const deadlineParsed = computed(() => {
  if (!ownDeadlineHours.value.trim()) return { ok: true as const, value: null as number | null }
  const parsed = parseIntInRange(ownDeadlineHours.value, 0, 720)
  return parsed === null ? { ok: false as const, value: null } : { ok: true as const, value: parsed }
})
const deadlineError = computed(() => !deadlineParsed.value.ok ? t('appointments.types.form.ownDeadlineInvalid') : undefined)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!submitted.value) return []
  const list: ErrorSummaryItem[] = []
  if (nameError.value) list.push({ field: 'type-name', message: nameError.value })
  if (durationError.value) list.push({ field: 'type-duration', message: durationError.value })
  if (slotError.value) list.push({ field: 'type-slot', message: slotError.value })
  if (deadlineError.value) list.push({ field: 'type-deadline', message: deadlineError.value })
  return list
})

const dirty = computed(() => {
  if (saved.value) return false
  const r = props.type
  if (!r) {
    return Boolean(
      combinationIds.value.length
      || name.value.trim()
      || durationMinutes.value !== '30'
      || slotMinutes.value !== '30'
      || ownDeadlineHours.value.trim()
      || location.value.trim()
      || videocallLocation.value.trim(),
    )
  }
  return combinationIds.value.map(Number).join(',') !== r.combination_ids.join(',')
    || name.value !== r.name
    || durationMinutes.value !== String(r.duration_minutes)
    || slotMinutes.value !== String(r.slot_minutes)
    || ownDeadlineHours.value !== (r.own_deadline_hours != null ? String(r.own_deadline_hours) : '')
    || location.value !== (r.location ?? '')
    || videocallLocation.value !== (r.videocall_location ?? '')
})

const pending = computed(() => mutation.isPending.value)

async function submit() {
  submitted.value = true
  if (!hydrated.value || pending.value) return
  if (summaryErrors.value.length) {
    await nextTick()
    if (formEl.value && summaryErrors.value[0]) focusFormField(formEl.value, summaryErrors.value[0].field)
    else summaryRef.value?.focus()
    return
  }
  failure.value = null
  const body = {
    name: name.value.trim(),
    combination_ids: combinationIds.value.map(Number),
    duration_minutes: durationParsed.value!,
    slot_minutes: slotParsed.value!,
    own_deadline_hours: deadlineParsed.value.value,
    location: location.value.trim() || null,
    videocall_location: videocallLocation.value.trim() || null,
  }
  try {
    if (props.type) await mutation.mutateAsync({ action: 'update', id: props.type.id, body })
    else await mutation.mutateAsync({ action: 'create', body })
    saved.value = true
    await navigateTo(props.backTo, { replace: true })
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}
</script>

<template>
  <form ref="formEl" class="liwan-form" novalidate data-testid="appointment-type-form" @submit.prevent="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedErrorSummary ref="summaryRef" :title="t('appointments.form.errorSummary')" :errors="summaryErrors" />
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointment-type-form-error" />

    <SharedFormSection :panel="props.panel" :title="t('appointments.types.form.section')">
      <SharedFormField :label="t('appointments.types.form.name')" name="type-name" required :error="nameError" :submitted="submitted" class="liwan-span-full">
        <UInput v-model="name" class="w-full" :disabled="!hydrated || pending" data-testid="appointment-type-name" />
      </SharedFormField>

      <SharedFormField :label="t('appointments.types.form.combinations')" name="type-combinations" :help="t('appointments.types.form.combinationsHelp')" class="liwan-span-full">
        <SharedPageState :loading="combinations.isLoading.value" :error="combinations.error.value" @retry="combinations.refetch()" />
        <USelect v-model="combinationIds" multiple :items="combinationItems" class="w-full" :disabled="!hydrated || pending || combinations.isLoading.value" data-testid="appointment-type-combinations" />
      </SharedFormField>
      <SharedFormField :label="t('appointments.types.form.duration')" name="type-duration" required :error="durationError" :submitted="submitted">
        <UInput v-model="durationMinutes" dir="ltr" inputmode="numeric" class="w-full tabular-nums" :disabled="!hydrated || pending" data-testid="appointment-type-duration" />
      </SharedFormField>

      <SharedFormField :label="t('appointments.types.form.slot')" name="type-slot" required :error="slotError" :submitted="submitted">
        <UInput v-model="slotMinutes" dir="ltr" inputmode="numeric" class="w-full tabular-nums" :disabled="!hydrated || pending" data-testid="appointment-type-slot" />
      </SharedFormField>

      <SharedFormField
        :label="t('appointments.types.form.ownDeadline')"
        name="type-deadline"
        :help="t('appointments.types.form.ownDeadlineHelp')"
        :error="deadlineError"
        :submitted="submitted"
      >
        <UInput v-model="ownDeadlineHours" dir="ltr" inputmode="numeric" class="w-full tabular-nums" :disabled="!hydrated || pending" data-testid="appointment-type-deadline" />
      </SharedFormField>

      <SharedFormField :label="t('appointments.types.form.location')" name="type-location">
        <UInput v-model="location" class="w-full" :disabled="!hydrated || pending" data-testid="appointment-type-location" />
      </SharedFormField>

      <SharedFormField :label="t('appointments.types.form.videocall')" name="type-videocall" class="liwan-span-full">
        <UInput v-model="videocallLocation" dir="ltr" type="url" class="w-full" :disabled="!hydrated || pending" data-testid="appointment-type-videocall" />
      </SharedFormField>
    </SharedFormSection>

    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton
          type="submit"
          :icon="props.type ? undefined : 'i-lucide-plus'"
          :disabled="!hydrated || pending"
          :loading="pending"
          :label="props.type ? t('app.saveChanges') : t('appointments.types.form.create')"
          data-testid="appointment-type-submit"
        />
      </div>
    </SharedFormActions>
  </form>
</template>
