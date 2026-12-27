<script setup lang="ts">
import type { ShellFooterTool } from '../../types/shell'

// The sidebar's bottom group: one row of equal links, each its icon with the name as a caption under it. Between 768px
// and 1099px the sidebar is an icon strip: the links stand upright, the captions drop out and `ShellTip` shows the names.
// Presentational: the tools and the names come in as props.
const props = defineProps<{
  /** Accessible name of the row. */
  label: string
  tools: ShellFooterTool[]
  /** Prefix of every test id, so the drawer copy and the column never share one. */
  testIdPrefix?: string
}>()
const emit = defineEmits<{ navigate: [tool: ShellFooterTool] }>()
const prefix = computed(() => props.testIdPrefix ?? '')
</script>

<template>
  <div class="liwan-side-foot-bar" role="group" :aria-label="props.label" :data-testid="`${prefix}footer-tools`">
    <ShellTip v-for="tool in props.tools" :key="tool.id" :label="tool.tip ?? tool.label">
      <NuxtLink
        :to="tool.to"
        class="liwan-core-app"
        :data-active="tool.active ? 'true' : undefined"
        :aria-current="tool.active ? 'page' : undefined"
        :aria-label="tool.tip ?? tool.label"
        :data-testid="`${prefix}footer-tool-${tool.id}`"
        @click="emit('navigate', tool)"
      >
        <UIcon :name="tool.icon" aria-hidden="true" />
        <span data-slot="caption" aria-hidden="true">{{ tool.label }}</span>
      </NuxtLink>
    </ShellTip>
  </div>
</template>
