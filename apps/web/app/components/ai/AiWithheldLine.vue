<script setup lang="ts">
// Part of the user's message, or of the data a tool read, was withheld before it reached the model. The withheld text is never shown.
const props = defineProps<{ source: 'message' | 'tool' }>()
const { t } = useI18n()
</script>

<template>
  <p class="flex items-center gap-2 text-xs text-muted" data-testid="ai-withheld">
    <UIcon name="i-lucide-eye-off" aria-hidden="true" class="size-3.5 shrink-0" />
    <span class="min-w-0 break-words">{{ t(`ai.withheld.${props.source}`) }}</span>
  </p>
</template>
