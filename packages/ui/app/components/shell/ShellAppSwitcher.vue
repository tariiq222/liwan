<script setup lang="ts">
import type { ShellNavigationLink } from '../../types/shell'

// The drawer starts in menu order, reserving the last preview slot for the open app when necessary.
const props = withDefaults(defineProps<{
  app: { id?: string, label: string, icon: string }
  groups: { label: string; items: ShellNavigationLink[] }[]
  drawer?: { all: string; collapse: string; sections: string }
  /** Accessible name of the menu trigger (the block's own name is the application's). */
  menuLabel: string
  disabled?: boolean
  /** The surface's prefix, so the drawer copy and the column never share a test id (`mobile-` inside the drawer). */
  testIdPrefix?: string
}>(), { disabled: false, testIdPrefix: '' })
const emit = defineEmits<{ navigate: [] }>()

const menuItems = computed(() => props.groups.map(group => [
  { type: 'label' as const, label: group.label },
  ...group.items.map(item => ({
    label: item.label,
    to: item.to,
    appId: item.id,
    appIcon: item.icon,
    'aria-current': item.id === props.app.id ? 'page' as const : undefined,
    'data-testid': `${props.testIdPrefix}${item.testId}`,
  })),
]))
const tiles = computed(() => props.groups.flatMap(group => group.items))
const previewLimit = 7 // Two rows of four, with the final slot reserved for the disclosure.
const expanded = ref(false)
const drawerGroups = computed(() => {
  if (expanded.value) return props.groups
  const list = tiles.value
  const items = list.slice(0, previewLimit)
  const current = list.findIndex(item => item.id === props.app.id)
  if (current >= items.length) items[items.length - 1] = list[current]!
  return [{ label: '', items }]
})
</script>

<template>
  <template v-if="props.drawer && tiles.length">
    <div class="liwan-drawer-app-grid" role="group" :aria-label="props.menuLabel" :data-expanded="expanded">
      <template v-for="group in drawerGroups" :key="group.label">
        <h3 v-if="group.label">{{ group.label }}</h3>
        <NuxtLink v-for="item in group.items" :key="item.id" :to="item.to" :aria-current="item.id === props.app.id ? 'page' : undefined"
          :data-testid="`${props.testIdPrefix}${item.testId}`" @click="emit('navigate')">
          <ShellAppTile :icon="item.icon" :app="item.id" :size="expanded ? 'md' : 'sm'" />
          <span class="w-full text-center leading-snug" :class="expanded ? 'line-clamp-2 min-h-[2lh] text-balance' : 'truncate'">{{ item.label }}</span>
        </NuxtLink>
      </template>
      <button v-if="tiles.length > previewLimit" type="button" :aria-expanded="expanded" @click="expanded = !expanded">
        <UIcon :name="expanded ? 'i-lucide-chevron-up' : 'i-lucide-layout-grid'" aria-hidden="true" />
        <span>{{ expanded ? props.drawer.collapse : props.drawer.all }}</span>
      </button>
    </div>
    <h3 class="liwan-drawer-app-grid-heading truncate">{{ props.drawer.sections }}</h3>
  </template>
  <UDropdownMenu
    v-else-if="props.groups.length"
    :items="menuItems"
    :disabled="props.disabled"
    :content="{ align: 'start', sideOffset: 6 }"
    :ui="{ content: 'w-(--reka-dropdown-menu-trigger-width) min-w-52 p-1.5 dark:bg-elevated dark:ring-accented dark:shadow-(--liwan-rail-shadow)', item: 'liwan-switcher-item min-h-(--liwan-control-h) items-center gap-2.5 rounded-inner px-2 py-1.5 font-medium aria-[current=page]:bg-(--liwan-rail-active) aria-[current=page]:text-(--liwan-rail-active-ink)' }"
    :data-testid="`${props.testIdPrefix}navigation-app-switcher`"
  >
    <button type="button" class="liwan-side-appblock" :disabled="props.disabled" :aria-label="`${props.app.label} — ${props.menuLabel}`" :aria-haspopup="'menu'" :data-testid="`${props.testIdPrefix}navigation-app-block`">
      <ShellAppTile :icon="props.app.icon" :app="props.app.id" size="md" />
      <span data-slot="name">{{ props.app.label }}</span>
      <span data-slot="chevron" class="grid shrink-0 opacity-60" aria-hidden="true"><UIcon name="i-lucide-chevrons-up-down" class="size-4" /></span>
    </button>
    <template #item-leading="{ item }">
      <ShellAppTile v-if="'appIcon' in item" :icon="item.appIcon" :app="item.appId" size="sm" />
    </template>
    <template #item-trailing="{ item }">
      <UIcon v-if="'appId' in item && item.appId === props.app.id" name="i-lucide-check" class="size-4" aria-hidden="true" />
    </template>
  </UDropdownMenu>
  <ShellTip v-else :label="props.app.label">
    <div class="liwan-side-appblock" :data-testid="`${props.testIdPrefix}navigation-app-block`">
      <ShellAppTile :icon="props.app.icon" :app="props.app.id" size="md" />
      <span data-slot="name">{{ props.app.label }}</span>
    </div>
  </ShellTip>
</template>
