<script setup lang="ts">
/*
 * Options that each need an explanation (DESIGN.md §6, settings pages): full-width stacked selectable cards, each with a
 * title and a description. The chosen card takes the application colour as its border and a light tint of it (ink for a
 * free application); a radio dot sits inside. It is a native radio group, so Tab, the arrow keys and Space work as in any
 * radio group. A card can be disabled with its own reason. While `busy` (an answer the choice depends on is loading) the
 * group stays focusable but ignores a choice: the native radio the click changed is put back, so the same choice can be
 * made again afterwards.
 */
export interface OptionCard { value: string; label: string; description?: string; disabled?: boolean; disabledReason?: string; locked?: boolean }

const props = defineProps<{
  modelValue?: string
  options: OptionCard[]
  /** The accessible name of the group. */
  label: string
  disabled?: boolean
  /** Ignores a choice without disabling the radios, so keyboard focus is kept; the group is marked `aria-disabled`. */
  busy?: boolean
  name?: string
}>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const hydrated = useHydrated()
const group = props.name ?? useId()

function choose(event: Event, value: string) {
  if (!props.busy) return emit('update:modelValue', value)
  // The browser already moved the checked radio: restore the chosen one so a later click on the same card is a change again.
  const radios = (event.target as HTMLInputElement).closest('[role="radiogroup"]')?.querySelectorAll<HTMLInputElement>('input[type="radio"]')
  radios?.forEach((radio) => { radio.checked = radio.value === props.modelValue })
}
</script>

<template>
  <div role="radiogroup" :aria-label="props.label" :aria-disabled="props.busy ? 'true' : undefined" class="liwan-option-cards" data-slot="option-cards">
    <label
      v-for="option in props.options"
      :key="option.value"
      class="liwan-option-card"
      :data-selected="option.value === props.modelValue ? 'true' : undefined"
      :data-disabled="props.disabled || option.disabled || !hydrated ? 'true' : undefined"
    >
      <input
        type="radio"
        class="sr-only"
        :name="group"
        :value="option.value"
        :checked="option.value === props.modelValue"
        :disabled="props.disabled || option.disabled || !hydrated"
        @change="choose($event, option.value)"
      >
      <span class="flex items-center gap-2.5">
        <span class="liwan-option-dot" aria-hidden="true" />
        <span class="min-w-0 text-sm font-medium text-highlighted">{{ option.label }}</span>
        <UIcon v-if="option.locked" name="i-lucide-lock" class="size-3.5 shrink-0 text-muted" aria-hidden="true" data-slot="option-lock" />
      </span>
      <span v-if="option.description" class="block text-sm leading-6 text-toned">{{ option.description }}</span>
      <span v-if="option.disabledReason" class="block text-sm leading-6 text-status-warning-foreground">{{ option.disabledReason }}</span>
    </label>
  </div>
</template>
