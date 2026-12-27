<script setup lang="ts">
import { refDebounced } from '@vueuse/core'

// The one people picker of chat: it lists the users eligible for a conversation, searched on the server.
type Recipient = { id: number; name: string }
const props = defineProps<{ selected: Recipient[]; multiple?: boolean; excludeIds?: number[]; id?: string; disabled?: boolean }>()
const emit = defineEmits<{ 'update:selected': [people: Recipient[]] }>()
const { t } = useI18n()
const hydrated = useHydrated()

const recipientQ = ref('')
const debouncedRecipientQ = refDebounced(recipientQ, 250)
const recipientsQuery = useChatRecipients(() => debouncedRecipientQ.value.trim())
const recipientsError = computed(() => recipientsQuery.error.value)
const recipientsLoading = computed(() => recipientsQuery.isLoading.value || recipientsQuery.isFetching.value || recipientQ.value.trim() !== debouncedRecipientQ.value.trim())
// Retain selected names when the server search changes; only chat-eligible users are new choices.
const recipientItems = computed(() => {
  const people = new Map(props.selected.map(person => [person.id, person.name]))
  if (!recipientsError.value && !recipientsLoading.value) {
    for (const person of recipientsQuery.data.value?.items ?? []) {
      if (!props.excludeIds?.includes(person.id)) people.set(person.id, person.name)
    }
  }
  return [...people].map(([value, label]) => ({ value, label }))
})
const selectedIds = computed(() => props.selected.map(person => person.id))
// Every person the server has offered. Choosing one clears the search box before the menu reports the value,
// so a pick is named from here and never from the results on screen.
const offeredNames = new Map<number, string>()
watch(() => recipientsQuery.data.value?.items, (people) => {
  for (const person of people ?? []) offeredNames.set(person.id, person.name)
}, { immediate: true })

function select(value: unknown) {
  const ids = Array.isArray(value) ? value : value == null ? [] : [value]
  emit('update:selected', ids.flatMap((id: number) => {
    const name = props.selected.find(person => person.id === id)?.name ?? offeredNames.get(id)
    return name === undefined ? [] : [{ id, name }]
  }))
}
</script>

<template>
  <div class="space-y-2" data-testid="chat-recipient-picker">
    <USelectMenu
      :id="id"
      v-model:search-term="recipientQ"
      :model-value="multiple ? selectedIds : selectedIds[0]"
      :multiple="multiple"
      :items="recipientItems"
      value-key="value"
      :ignore-filter="true"
      :search-input="{ placeholder: t('chat.recipientSearch') }"
      :placeholder="t('chat.recipientSearch')"
      :loading="recipientsLoading"
      :disabled="!hydrated || disabled"
      class="w-full"
      @update:model-value="select"
    >
      <template #empty>{{ t('chat.noRecipientsFound') }}</template>
    </USelectMenu>
    <UAlert v-if="recipientsError" role="alert" color="error" variant="subtle" :title="t('chat.recipientsLoadFailed')">
      <template #actions>
        <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="!hydrated" :label="t('app.retry')" @click="recipientsQuery.refetch()" />
      </template>
    </UAlert>
  </div>
</template>
