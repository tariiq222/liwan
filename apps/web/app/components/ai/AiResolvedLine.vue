<script setup lang="ts">
// The settled form of an AI decision block (a confirmation or a draft): what was asked and how it ended.
const props = defineProps<{
  /** Null when the call could not be described: the line then names only how it ended. */
  summary: string | null
  state: 'approved' | 'rejected'
}>()
const { t } = useI18n()
const ended = computed(() => t(props.state === 'approved' ? 'ai.confirm.approved' : 'ai.confirm.rejected'))
</script>

<template>
  <p :data-state="props.state" class="flex items-center gap-2 text-sm text-muted">
    <UIcon :name="props.state === 'approved' ? 'i-lucide-check' : 'i-lucide-x'" aria-hidden="true" class="size-4 shrink-0" />
    <span class="min-w-0 break-words">{{ props.summary === null ? ended : `${props.summary} — ${ended}` }}</span>
  </p>
</template>
