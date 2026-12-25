<script setup lang="ts">
import type { ShellQuickItem } from '../../types/shell'
import { countLabel, hasCount } from '../../utils/shellCount'

// One link row of the sidebar: icon (or the application's tile), label, optional count. Between 768px and 1099px the
// label drops out visually and `ShellTip` shows the name on hover and focus; the accessible name is always the label.
const props = withDefaults(defineProps<{ item: ShellQuickItem; testId?: string; tip?: boolean }>(), { tip: true })
const emit = defineEmits<{ navigate: [item: ShellQuickItem] }>()
</script>

<template>
  <ShellTip :label="props.item.label" :disabled="!props.tip">
    <NuxtLink
      :to="props.item.to"
      class="liwan-side-row"
      :data-active="props.item.active ? 'true' : undefined"
      :aria-current="props.item.active ? 'page' : undefined"
      :aria-label="props.item.label"
      :data-testid="props.testId"
      @click="emit('navigate', props.item)"
    >
      <span data-slot="icon" aria-hidden="true">
        <ShellAppTile v-if="props.item.app" :icon="props.item.icon" :app="props.item.app" />
        <span v-else-if="props.item.tint" class="liwan-icon-tile liwan-icon-tile--sm" :data-tint="props.item.tint">
          <UIcon :name="props.item.icon" class="size-4" />
        </span>
        <UIcon v-else :name="props.item.icon" class="liwan-shell-icon" />
      </span>
      <span data-slot="label">{{ props.item.label }}</span>
      <span v-if="hasCount(props.item.count)" data-slot="count" dir="ltr">{{ countLabel(props.item.count) }}</span>
    </NuxtLink>
  </ShellTip>
</template>
