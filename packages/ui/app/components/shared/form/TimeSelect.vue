<script setup lang="ts">
import { computed } from 'vue'

// A time of day (`HH:MM`) picked from steps of 15 minutes. A stored time between two steps is offered in its place, so
// opening a form never rewrites it.
const props = defineProps<{
  modelValue: string
  /** The end of a range, which may also be the end of the day (24:00). */
  closing?: boolean
  disabled?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const hydrated = useHydrated()
const STEP_MINUTES = 15
const STEPS = Array.from({ length: (24 * 60) / STEP_MINUTES }, (_, step) => {
  const minutes = step * STEP_MINUTES
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`
})
const END_OF_DAY = '24:00'
const items = computed(() => [...new Set([...STEPS, ...(props.closing ? [END_OF_DAY] : []), props.modelValue])].sort())
</script>

<template>
  <USelect :model-value="props.modelValue" :items="items" dir="ltr" :disabled="props.disabled || !hydrated" @update:model-value="emit('update:modelValue', $event)" />
</template>
