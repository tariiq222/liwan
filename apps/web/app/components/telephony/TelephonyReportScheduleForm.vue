<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { refDebounced } from '@vueuse/core'
import { TelephonyReportScheduleSchema, TelephonyReportRecipientListSchema, TelephonyQueueListSchema, type TelephonyReportSchedule, type TelephonyReportScheduleWrite } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'

const props = defineProps<{ schedule?: TelephonyReportSchedule; backTo: string }>()
const emit = defineEmits<{ saved: [schedule: TelephonyReportSchedule] }>()
const { t } = useI18n()
const { $api } = useApi()
const { me } = useMe()
const client = useQueryClient()
const hydrated = useHydrated()
const form = reactive({
  name: props.schedule?.name ?? '', frequency: props.schedule?.frequency ?? 'daily',
  time: props.schedule?.time ?? '08:00', timezone: props.schedule?.timezone ?? (me.value?.tz || 'Asia/Riyadh'),
  queueId: props.schedule?.queue ? String(props.schedule.queue.id) : 'all',
  recipientIds: props.schedule?.recipients.map(person => person.id) ?? [], active: props.schedule?.active ?? false,
})
const initial = ref(JSON.stringify(form))
const dirty = computed(() => JSON.stringify(form) !== initial.value)
const submitting = ref(false)
const locked = computed(() => !hydrated.value || submitting.value)
const summaryError = ref<string | null>(null)
const fieldErrors = ref<Record<string, string>>({})
const search = ref('')
const debouncedSearch = refDebounced(search, 250)
const recipients = useQuery({
  queryKey: computed(() => ['telephony', 'report-recipients', debouncedSearch.value.trim()]),
  queryFn: ({ signal }) => $api('/api/v1/telephony/report-schedules/recipients', { query: { q: debouncedSearch.value.trim() || undefined }, schema: TelephonyReportRecipientListSchema, signal }),
})
const queues = useQuery({ queryKey: ['telephony', 'queues'], queryFn: ({ signal }) => $api('/api/v1/telephony/queues', { schema: TelephonyQueueListSchema, signal }) })
const recipientNames = ref(new Map((props.schedule?.recipients ?? []).map(person => [person.id, person.name])))
watch(() => recipients.data.value, (result) => {
  const next = new Map(recipientNames.value)
  for (const person of result?.items ?? []) next.set(person.id, person.name)
  recipientNames.value = next
}, { immediate: true })
const recipientItems = computed(() => {
  const available = new Set([...(recipients.data.value?.items ?? []).map(person => person.id), ...form.recipientIds])
  return [...recipientNames.value].filter(([id]) => available.has(id)).map(([value, label]) => ({ value, label }))
})
const queueUnavailable = computed(() => form.queueId !== 'all' && queues.data.value !== undefined && !(queues.data.value.items ?? []).some(queue => String(queue.id) === form.queueId && queue.active))
const queueItems = computed(() => {
  const listed = (queues.data.value?.items ?? []).filter(queue => queue.active).map(queue => ({ value: String(queue.id), label: queue.name, disabled: false }))
  if (props.schedule?.queue && form.queueId === String(props.schedule.queue.id) && !listed.some(queue => queue.value === form.queueId)) {
    listed.push({ value: form.queueId, label: props.schedule.queue.name, disabled: queueUnavailable.value })
  }
  return [{ value: 'all', label: t('telephony.calls.allQueues'), disabled: false }, ...listed]
})
const frequencies = computed(() => ['daily', 'weekly', 'monthly'].map(value => ({ value, label: t(`telephony.schedules.frequency.${value}`) })))
function validate() {
  const errors: Record<string, string> = {}
  // The server still lets an active schedule be stopped after its queue was archived.
  if (queueUnavailable.value && !(props.schedule?.active && !form.active)) errors.queueId = t('telephony.schedules.queueInactive')
  if (!form.name.trim() || form.name.trim().length > 80) errors.name = t('telephony.schedules.nameRequired')
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(form.time)) errors.time = t('telephony.schedules.timeInvalid')
  try { new Intl.DateTimeFormat('en', { timeZone: form.timezone }).format() } catch { errors.timezone = t('telephony.schedules.timezoneInvalid') }
  if (!form.timezone.trim()) errors.timezone = t('telephony.schedules.timezoneInvalid')
  if (form.recipientIds.length < 1 || form.recipientIds.length > 20 || new Set(form.recipientIds).size !== form.recipientIds.length || form.recipientIds.some(id => !Number.isSafeInteger(id) || id < 1)) errors.recipientIds = t('telephony.schedules.recipientsRequired')
  return errors
}
async function submit() {
  if (locked.value) return
  summaryError.value = null
  fieldErrors.value = validate()
  if (Object.keys(fieldErrors.value).length) return
  submitting.value = true
  const body: TelephonyReportScheduleWrite = { name: form.name.trim(), frequency: form.frequency, time: form.time, timezone: form.timezone, queueId: form.queueId === 'all' ? null : Number(form.queueId), recipientIds: form.recipientIds, active: form.active }
  try {
    const result = await $api(props.schedule ? `/api/v1/telephony/report-schedules/${props.schedule.id}` : '/api/v1/telephony/report-schedules', { method: props.schedule ? 'PATCH' : 'POST', body, schema: TelephonyReportScheduleSchema })
    initial.value = JSON.stringify(form)
    await client.invalidateQueries({ queryKey: ['telephony', 'report-schedules'] })
    emit('saved', result)
  } catch (error) {
    summaryError.value = error instanceof ApiError ? error.message : t('errors.generic')
    if (error instanceof ApiError && error.field) fieldErrors.value = { [error.field]: error.message }
  } finally { submitting.value = false }
}
</script>

<template>
  <form class="grid gap-(--liwan-gap-card)" novalidate data-testid="report-schedule-form" @submit.prevent="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="summaryError" role="alert" color="error" variant="subtle" :description="summaryError" />
    <SharedFormSection panel :title="t('telephony.schedules.basics')">
      <div class="grid gap-(--liwan-gap-card)">
        <UFormField name="report-name" :label="t('telephony.schedules.name')" required :error="fieldErrors.name">
          <UInput v-model="form.name" class="w-full" maxlength="80" :disabled="locked" data-testid="report-schedule-name" />
        </UFormField>
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField name="report-frequency" :label="t('telephony.schedules.frequencyLabel')" :help="t(`telephony.schedules.period.${form.frequency}`)" required :error="fieldErrors.frequency">
            <USelect v-model="form.frequency" :items="frequencies" class="w-full" :disabled="locked" data-testid="report-schedule-frequency" />
          </UFormField>
          <UFormField name="report-time" :label="t('telephony.schedules.time')" required :error="fieldErrors.time">
            <UInput v-model="form.time" type="time" dir="ltr" class="w-full" :disabled="locked" data-testid="report-schedule-time" />
          </UFormField>
          <UFormField name="report-timezone" :label="t('telephony.schedules.timezone')" :help="t('telephony.schedules.timezoneHint')" required :error="fieldErrors.timezone">
            <UInput v-model="form.timezone" maxlength="80" dir="ltr" class="w-full" :disabled="locked" data-testid="report-schedule-timezone" />
          </UFormField>
          <UFormField name="report-queue" :label="t('telephony.calls.queue')" :error="fieldErrors.queueId">
            <USelect v-model="form.queueId" :items="queueItems" class="w-full" :disabled="locked || queues.isLoading.value || !!queues.error.value" data-testid="report-schedule-queue" />
          </UFormField>
        </div>
        <UAlert v-if="queues.error.value" color="error" variant="subtle" :description="t('telephony.schedules.queuesFailed')">
          <template #actions><UButton color="neutral" variant="outline" :disabled="locked" :label="t('app.retry')" @click="queues.refetch()" /></template>
        </UAlert>
        <SharedSettingRow :label="t('telephony.schedules.active')" :description="t('telephony.schedules.activeHint')">
          <USwitch v-model="form.active" :aria-label="t('telephony.schedules.active')" :disabled="locked" data-testid="report-schedule-active" />
        </SharedSettingRow>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('telephony.schedules.recipients')" :description="t('telephony.schedules.recipientsHint')">
      <UFormField name="report-recipients" :label="t('telephony.schedules.recipients')" required :error="fieldErrors.recipientIds">
        <USelectMenu v-model="form.recipientIds" v-model:search-term="search" :items="recipientItems" value-key="value" multiple ignore-filter :search-input="{ placeholder: t('app.search') }" :aria-label="t('telephony.schedules.recipients')" class="w-full" :disabled="locked || recipients.isLoading.value || !!recipients.error.value" data-testid="report-schedule-recipients" />
      </UFormField>
      <UAlert v-if="recipients.error.value" color="error" variant="subtle" :description="t('telephony.schedules.recipientsFailed')">
        <template #actions><UButton color="neutral" variant="outline" :disabled="locked" :label="t('app.retry')" @click="recipients.refetch()" /></template>
      </UAlert>
    </SharedFormSection>
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap gap-2">
        <UButton :to="backTo" color="neutral" variant="outline" :disabled="locked" :label="t('app.cancel')" />
        <UButton type="submit" :disabled="locked" :loading="submitting" :label="t('app.save')" data-testid="report-schedule-submit" />
      </div>
    </SharedFormActions>
  </form>
</template>
