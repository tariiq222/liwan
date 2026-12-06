<script setup lang="ts">
// An inner block inside a card or a form (a charter row, a follower, a stage): 12px radius (`rounded-control`),
// a 1.5px hairline border and 12px padding. `tinted` is the secondary kind: a soft elevated fill and no ring. It is a plain
// box with no heading of its own; a titled block is SharedRecordSection.
const props = withDefaults(defineProps<{
  tone?: 'default' | 'tinted'
  /** Highlights a selectable sub-card with the primary border and subtle tint. */
  selected?: boolean
  /** The element to render, e.g. `li` inside a list. */
  as?: string
}>(), { tone: 'default', selected: false, as: 'div' })
</script>

<template>
  <component
    :is="props.as"
    data-slot="sub-card"
    :data-tone="props.tone"
    :data-selected="props.selected || undefined"
    class="min-w-0 rounded-control p-(--liwan-subcard-pad)"
    :class="props.tone === 'tinted' ? 'bg-elevated/50' : props.selected ? 'border-[1.5px] border-primary bg-primary/5' : 'border-[1.5px] border-default'"
  >
    <slot />
  </component>
</template>
