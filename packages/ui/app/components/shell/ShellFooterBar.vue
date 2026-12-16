<script setup lang="ts">
import type { ShellFooterTool } from '../../types/shell'

// The sidebar's bottom group: one row of equal buttons, each its icon with the name as a caption under it (a link when
// the tool has `to`, a plain button when it has none; a tool marked `disabled` is `aria-disabled` and stays focusable
// for its tooltip). Between 768px and 1099px the sidebar is an icon strip: the buttons stand upright, the captions
// drop out and `ShellTip` shows the names. A tool that is not available yet keeps its tooltip on at every width. Presentational: the tools and the names come in as props.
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
    <ShellTip v-for="tool in props.tools" :key="tool.id" :label="tool.tip ?? tool.label" :always="tool.disabled">
      <NuxtLink
        v-if="tool.to"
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
      <button v-else type="button" class="liwan-core-app" :aria-label="tool.tip ?? tool.label" :aria-disabled="tool.disabled ? 'true' : undefined" :data-testid="`${prefix}footer-tool-${tool.id}`">
        <UIcon :name="tool.icon" aria-hidden="true" />
        <span data-slot="caption" aria-hidden="true">{{ tool.label }}</span>
      </button>
    </ShellTip>
  </div>
</template>
