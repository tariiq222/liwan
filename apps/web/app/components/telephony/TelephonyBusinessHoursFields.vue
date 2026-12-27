<script setup lang="ts">
import type { BusinessHoursDraft } from '@/composables/telephony/businessHoursDraft'
import type { DestinationChoice, DestinationItem } from '@/composables/telephony/destinationDraft'
import TelephonyDestinationField from './TelephonyDestinationField.vue'

const props = defineProps<{
  modelValue: BusinessHoursDraft
  extensions: DestinationItem[]
  queues: DestinationItem[]
  queuesEnabled: boolean
  disabled?: boolean
  readonly?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: BusinessHoursDraft] }>()
const { t } = useI18n()
const timezoneItems = computed(() => [...new Set(['UTC', 'Asia/Riyadh', props.modelValue.timezone, ...(typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : [])])].sort())
const days = computed(() => Array.from({ length: 7 }, (_, day) => ({
  day,
  label: t(`telephony.hours.weekdays.${day}`),
  windows: props.modelValue.weekly.map((window, index) => ({ ...window, index })).filter(window => window.day === day),
})))
const destinationTypes = computed<DestinationChoice[]>(() => [
  'none', 'extension', ...(props.queuesEnabled || props.modelValue.closedDestination.type === 'queue' ? ['queue' as const] : []), 'announcement', 'hangup',
])

function change(edit: (draft: BusinessHoursDraft) => void) {
  if (props.disabled) return
  const next: BusinessHoursDraft = JSON.parse(JSON.stringify(props.modelValue))
  edit(next)
  emit('update:modelValue', next)
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <UFormField name="telephony-hours-timezone" :label="t('telephony.hours.timezone')" :help="t('telephony.hours.timezoneHint')">
      <USelectMenu :model-value="modelValue.timezone" :items="timezoneItems" dir="ltr" class="w-full" :disabled="disabled" data-testid="telephony-hours-timezone" @update:model-value="change(draft => { draft.timezone = $event })" />
    </UFormField>

    <SharedSettingRow stacked :label="t('telephony.hours.weekly')" :description="t('telephony.hours.timeHint')">
      <div class="grid gap-2">
        <SharedSubCard v-for="day in days" :key="day.day">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-sm font-semibold text-highlighted">{{ day.label }}</h3>
            <UButton v-if="!readonly" type="button" color="neutral" variant="ghost" icon="i-lucide-plus" :label="t('telephony.hours.addWindow')" :disabled="disabled" :data-testid="`telephony-hours-weekly-add-${day.day}`" @click="change(draft => { draft.weekly.push({ day: day.day, start: '09:00', end: '17:00' }) })" />
          </div>
          <UBadge v-if="!day.windows.length" color="neutral" variant="subtle" :label="t('telephony.hours.closed')" />
          <div v-for="(window, windowIndex) in day.windows" :key="window.index" class="mt-2 flex flex-wrap items-end gap-2">
            <UFormField :name="`hours-weekly-start-${window.index}`" :label="t('telephony.hours.start')" class="min-w-28 flex-1">
              <UInput :model-value="window.start" dir="ltr" placeholder="09:00" class="w-full" :disabled="disabled" :aria-label="`${day.label} · ${t('telephony.hours.start')}`" :data-testid="`telephony-hours-weekly-${day.day}-start-${windowIndex}`" @update:model-value="change(draft => { draft.weekly[window.index]!.start = String($event) })" />
            </UFormField>
            <UFormField :name="`hours-weekly-end-${window.index}`" :label="t('telephony.hours.end')" class="min-w-28 flex-1">
              <UInput :model-value="window.end" dir="ltr" placeholder="17:00" class="w-full" :disabled="disabled" :aria-label="`${day.label} · ${t('telephony.hours.end')}`" :data-testid="`telephony-hours-weekly-${day.day}-end-${windowIndex}`" @update:model-value="change(draft => { draft.weekly[window.index]!.end = String($event) })" />
            </UFormField>
            <UButton v-if="!readonly" type="button" color="neutral" variant="ghost" icon="i-lucide-trash-2" :aria-label="t('telephony.hours.removeWindow')" :disabled="disabled" :data-testid="`telephony-hours-weekly-${day.day}-remove-${windowIndex}`" @click="change(draft => { draft.weekly.splice(window.index, 1) })" />
          </div>
        </SharedSubCard>
      </div>
    </SharedSettingRow>

    <SharedSettingRow stacked :label="t('telephony.hours.exceptions')" :description="t('telephony.hours.exceptionsHint')">
      <div class="grid gap-2">
        <SharedSubCard v-for="(override, index) in modelValue.exceptions" :key="index">
          <div class="flex flex-wrap items-end gap-2">
            <UFormField :name="`hours-exception-date-${index}`" :label="t('telephony.hours.date')" class="min-w-44 flex-1">
              <SharedDateField :model-value="override.date || null" :disabled="disabled" :aria-label="t('telephony.hours.date')" :data-testid="`telephony-hours-exception-date-${index}`" @update:model-value="change(draft => { draft.exceptions[index]!.date = $event ?? '' })" />
            </UFormField>
            <UButton v-if="!readonly" type="button" color="neutral" variant="ghost" icon="i-lucide-plus" :label="t('telephony.hours.addWindow')" :disabled="disabled" :data-testid="`telephony-hours-exception-add-window-${index}`" @click="change(draft => { draft.exceptions[index]!.windows.push({ start: '09:00', end: '17:00' }) })" />
            <UButton v-if="!readonly" type="button" color="neutral" variant="ghost" icon="i-lucide-trash-2" :aria-label="t('telephony.hours.removeException')" :disabled="disabled" :data-testid="`telephony-hours-exception-remove-${index}`" @click="change(draft => { draft.exceptions.splice(index, 1) })" />
          </div>
          <UBadge v-if="!override.windows.length" class="mt-2" color="neutral" variant="subtle" :label="t('telephony.hours.closed')" />
          <div v-for="(window, windowIndex) in override.windows" :key="windowIndex" class="mt-2 flex flex-wrap items-end gap-2">
            <UFormField :name="`hours-exception-start-${index}-${windowIndex}`" :label="t('telephony.hours.start')" class="min-w-28 flex-1">
              <UInput :model-value="window.start" class="w-full" dir="ltr" placeholder="09:00" :disabled="disabled" :data-testid="`telephony-hours-exception-${index}-start-${windowIndex}`" @update:model-value="change(draft => { draft.exceptions[index]!.windows[windowIndex]!.start = String($event) })" />
            </UFormField>
            <UFormField :name="`hours-exception-end-${index}-${windowIndex}`" :label="t('telephony.hours.end')" class="min-w-28 flex-1">
              <UInput :model-value="window.end" class="w-full" dir="ltr" placeholder="17:00" :disabled="disabled" :data-testid="`telephony-hours-exception-${index}-end-${windowIndex}`" @update:model-value="change(draft => { draft.exceptions[index]!.windows[windowIndex]!.end = String($event) })" />
            </UFormField>
            <UButton v-if="!readonly" type="button" color="neutral" variant="ghost" icon="i-lucide-trash-2" :aria-label="t('telephony.hours.removeWindow')" :disabled="disabled" :data-testid="`telephony-hours-exception-${index}-remove-${windowIndex}`" @click="change(draft => { draft.exceptions[index]!.windows.splice(windowIndex, 1) })" />
          </div>
        </SharedSubCard>
        <UButton v-if="!readonly" type="button" color="neutral" variant="outline" icon="i-lucide-plus" class="justify-self-start" :label="t('telephony.hours.addException')" :disabled="disabled" data-testid="telephony-hours-add-exception" @click="change(draft => { draft.exceptions.push({ date: '', windows: [] }) })" />
      </div>
    </SharedSettingRow>

    <TelephonyDestinationField :model-value="modelValue.closedDestination" name="telephony-hours-closed" :label="t('telephony.hours.closedDestination')" :types="destinationTypes" :extensions="extensions" :queues="queues" :announcements="['unavailable', 'try_later', 'closed']" :disabled="disabled" @update:model-value="change(draft => { draft.closedDestination = $event })" />
  </div>
</template>
