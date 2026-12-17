<script setup lang="ts">
import type { ShellQuickItem } from '../../types/shell'
import { countLabel, hasCount } from '../../utils/shellCount'

// The row under the organisation: one tile per core application, each a link to that application's own page, with
// its name as a short caption under the icon and its count as a badge on the icon's top inline-end corner, inside the tile. Between 768px and 1099px the strip is icon-only: the row stands upright
// at the top of it, the caption drops out and `ShellTip` shows the name. The accessible name is always the label (with
// the count). Presentational: the items, their open flag and their counts come in as props.
const props = defineProps<{
  /** Accessible name of the group. */
  label: string
  items: ShellQuickItem[]
  /** Prefix of every tile's test id, so the drawer copy and the column never share one. */
  testIdPrefix?: string
}>()
const emit = defineEmits<{ navigate: [item: ShellQuickItem] }>()
const nameOf = (item: ShellQuickItem) => (hasCount(item.count) ? `${item.label} (${countLabel(item.count)})` : item.label)
</script>

<template>
  <div v-if="props.items.length" class="liwan-side-core" role="group" :aria-label="props.label" :data-testid="`${props.testIdPrefix ?? ''}core-apps`">
    <ShellTip v-for="item in props.items" :key="item.id" :label="item.label">
      <NuxtLink
        :to="item.to"
        class="liwan-core-app"
        :data-active="item.active ? 'true' : undefined"
        :aria-current="item.active ? 'page' : undefined"
        :aria-label="nameOf(item)"
        :data-testid="`${props.testIdPrefix ?? ''}core-app-${item.id}`"
        @click="emit('navigate', item)"
      >
        <span data-slot="glyph" aria-hidden="true">
          <UIcon :name="item.icon" />
        </span>
        <span v-if="hasCount(item.count)" data-slot="badge" aria-hidden="true"><bdi dir="ltr">{{ countLabel(item.count) }}</bdi></span>
        <span data-slot="caption" aria-hidden="true">{{ item.label }}</span>
      </NuxtLink>
    </ShellTip>
  </div>
</template>
