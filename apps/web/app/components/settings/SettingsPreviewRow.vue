<script setup lang="ts">
import type { SettingsPreviewItem } from '@/utils/settingsPreview'

// One row of a settings preview card: a chip (a person's avatar or an icon), the name, one muted line and at most one
// status pill. A preview is a compact list, not a table, so it fits any width without scrolling.
defineProps<{ item: SettingsPreviewItem }>()
</script>

<template>
  <NuxtLink :to="item.to" class="flex min-w-0 items-center gap-3 px-(--liwan-card-pad) py-3 transition-colors hover:bg-(--liwan-row-hover) focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary motion-reduce:transition-none" data-testid="settings-preview-row">
    <SharedPersonAvatar v-if="item.person" :people="[item.person]" />
    <span v-else-if="item.icon" class="grid size-9 shrink-0 place-items-center rounded-tile bg-primary/10 text-primary" aria-hidden="true"><UIcon :name="item.icon" class="size-4" /></span>
    <span class="min-w-0 flex-1">
      <span class="flex min-w-0 items-center gap-1.5">
        <span class="truncate text-sm font-semibold text-highlighted">{{ item.name }}</span>
        <span v-if="item.protectedLabel" class="inline-flex shrink-0 items-center gap-1 text-xs font-normal text-muted" data-testid="settings-preview-protected">
          <UIcon name="i-lucide-lock" class="size-3" aria-hidden="true" />
          {{ item.protectedLabel }}
        </span>
      </span>
      <span v-if="item.secondary" class="block truncate text-sm text-toned">{{ item.secondary }}</span>
    </span>
    <SharedStatusBadge v-if="item.badge" class="shrink-0" size="sm" :tone="item.badge.tone" :label="item.badge.label" />
    <UIcon name="i-lucide-chevron-left" class="size-4 shrink-0 text-dimmed ltr:rotate-180" aria-hidden="true" />
  </NuxtLink>
</template>
