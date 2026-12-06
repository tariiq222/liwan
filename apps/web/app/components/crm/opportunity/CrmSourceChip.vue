<script setup lang="ts">
import { crmSourcePresentation } from '@/utils/crmSource'

const props = withDefaults(defineProps<{ source: { id: number; name: string }; variant?: 'pill' | 'inline' }>(), {
  variant: 'pill',
})
const meta = computed(() => crmSourcePresentation(props.source.name))
</script>

<template>
  <span v-if="props.variant === 'pill'" class="inline-flex max-w-full items-center gap-1 rounded-inner bg-elevated px-2 py-0.5 text-xs font-medium text-toned ring-1 ring-default">
    <UIcon :name="meta.icon" class="size-3.5 shrink-0" :class="meta.iconClass ?? 'text-muted'" aria-hidden="true" />
    <span class="truncate">{{ props.source.name }}</span>
  </span>
  <span v-else class="inline-flex min-w-0 items-center gap-1.5">
    <UIcon :name="meta.icon" class="size-4 shrink-0" :class="meta.iconClass" aria-hidden="true" />
    <span class="truncate">{{ props.source.name }}</span>
  </span>
</template>
