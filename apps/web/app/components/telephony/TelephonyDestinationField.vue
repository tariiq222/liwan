<script setup lang="ts">
import type { TelephonyAnnouncement } from '@liwan/contracts'
import type { DestinationChoice, DestinationDraft, DestinationItem } from '@/composables/telephony/destinationDraft'

/*
 * Where a call goes: a select of destination types, then the one control the chosen type needs. The caller says which
 * types it offers (a DID number takes none, an extension or a queue; a queue's no-answer destination takes all five).
 */
const props = withDefaults(defineProps<{
  modelValue: DestinationDraft
  types: DestinationChoice[]
  extensions: DestinationItem[]
  queues?: DestinationItem[]
  announcements?: TelephonyAnnouncement[]
  label: string
  /** Prefix of the field names and test ids, unique on the form. */
  name: string
  disabled?: boolean
  error?: string
}>(), { queues: () => [], announcements: () => [], error: undefined })
const emit = defineEmits<{ 'update:modelValue': [value: DestinationDraft] }>()
const { t } = useI18n()

const typeItems = computed(() => props.types.map(value => ({ value, label: t(`telephony.destination.type.${value}`) })))
const announcementItems = computed(() => props.announcements.map(value => ({ value, label: t(`telephony.destination.announcement.${value}`) })))

function set<K extends keyof DestinationDraft>(key: K, value: DestinationDraft[K]) {
  emit('update:modelValue', { ...props.modelValue, [key]: value })
}
</script>

<template>
  <div class="flex min-w-0 flex-wrap items-start gap-2">
    <UFormField :name="`${name}-type`" :label="label" class="min-w-44 flex-1" :error="error">
      <USelect
        :model-value="modelValue.type"
        :items="typeItems"
        class="w-full"
        :disabled="disabled"
        :data-testid="`${name}-type`"
        @update:model-value="set('type', $event as DestinationChoice)"
      />
    </UFormField>

    <UFormField v-if="modelValue.type === 'extension'" :name="`${name}-extension`" :label="t('telephony.destination.extension')" class="min-w-44 flex-1">
      <USelect
        :model-value="modelValue.extensionId"
        :items="extensions"
        :placeholder="t('telephony.destination.chooseExtension')"
        class="w-full"
        :disabled="disabled"
        :data-testid="`${name}-extension`"
        @update:model-value="set('extensionId', String($event))"
      />
    </UFormField>

    <UFormField v-else-if="modelValue.type === 'queue'" :name="`${name}-queue`" :label="t('telephony.destination.queue')" class="min-w-44 flex-1">
      <USelect
        :model-value="modelValue.queueId"
        :items="queues"
        :placeholder="t('telephony.destination.chooseQueue')"
        class="w-full"
        :disabled="disabled"
        :data-testid="`${name}-queue`"
        @update:model-value="set('queueId', String($event))"
      />
    </UFormField>

    <UFormField v-else-if="modelValue.type === 'announcement'" :name="`${name}-announcement`" :label="t('telephony.destination.announcementLabel')" class="min-w-44 flex-1">
      <USelect
        :model-value="modelValue.announcement"
        :items="announcementItems"
        class="w-full"
        :disabled="disabled"
        :data-testid="`${name}-announcement`"
        @update:model-value="set('announcement', $event as TelephonyAnnouncement)"
      />
    </UFormField>

    <UFormField v-else-if="modelValue.type === 'external'" :name="`${name}-number`" :label="t('telephony.destination.number')" class="min-w-44 flex-1">
      <UInput
        :model-value="modelValue.number"
        class="w-full"
        dir="ltr"
        placeholder="+966500000000"
        :disabled="disabled"
        :data-testid="`${name}-number`"
        @update:model-value="set('number', String($event))"
      />
    </UFormField>
  </div>
</template>
