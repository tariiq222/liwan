<script setup lang="ts">
// The name tooltip of a sidebar item. Only the icon-only strip (768px to 1099px) shows it, because the expanded sidebar
// and the phone drawer already draw the label; `always` keeps it on at every width for a tip that says more than the label. It opens on hover and on keyboard focus, on the inline-end side of the
// rail, and the wrapped element keeps its own aria-label, and the tooltip's description link is dropped so the name
// is not read twice.
// Presentational: the label comes in as a prop.
const props = defineProps<{ label: string; always?: boolean; disabled?: boolean }>()
const collapsed = useSidebarCollapsed()
const { localeProperties } = useI18n()
function onOpenChange(open: boolean) {
  if (open) nextTick(() => dropDuplicatedDescription(document))
}
const inlineEnd = computed(() => (localeProperties.value.dir === 'rtl' ? 'left' : 'right'))
</script>

<template>
  <UTooltip
    :text="props.label"
    :disabled="props.disabled || (!collapsed && !props.always)"
    :delay-duration="300"
    ignore-non-keyboard-focus
    @update:open="onOpenChange"
    :content="{ side: inlineEnd, sideOffset: 10 }"
    :ui="{ content: 'h-auto rounded-inner bg-[var(--liwan-ink)] px-2.5 py-1.5 text-[var(--liwan-on-ink)] shadow-lg ring-0', text: 'text-sm font-medium text-[var(--liwan-on-ink)]' }"
  >
    <slot />
  </UTooltip>
</template>
