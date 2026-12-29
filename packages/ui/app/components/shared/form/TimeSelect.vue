<script setup lang="ts">
import { computed } from 'vue'

// A time of day (`HH:MM`) picked from steps of 30 minutes. A stored time between two steps is offered in its place, so
// opening a form never rewrites it.
const props = defineProps<{ modelValue: string; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const hydrated = useHydrated()
const STEPS = Array.from({ length: 48 }, (_, step) => `${String(Math.floor(step / 2)).padStart(2, '0')}:${step % 2 ? '30' : '00'}`)
const items = computed(() => (STEPS.includes(props.modelValue) ? STEPS : [...STEPS, props.modelValue].sort()))
</script>

<template>
  <USelect :model-value="props.modelValue" :items="items" dir="ltr" :disabled="props.disabled || !hydrated" @update:model-value="emit('update:modelValue', $event)" />
</template>
