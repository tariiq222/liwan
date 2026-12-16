<script setup lang="ts">
import { useResizeObserver } from '@vueuse/core'
import type { ShellNavigationLink } from '../../types/shell'

// The application block of app mode: the open application's tile and name, and — when the user has other pinned
// applications — a chevron that opens them as a menu, so switching application is one click without leaving the page.
// In the icon strip the chevron is a small arrow on the tile's corner, so the tile reads as a switcher.
// It replaced a static block plus a duplicated «كل التطبيقات» back row above it: that row stayed in the footer, and
// the block could not do anything. Presentational: the rows arrive from the shell.
const props = withDefaults(defineProps<{
  app: { id?: string, label: string, icon: string }
  groups: { label: string; items: ShellNavigationLink[] }[]
  strip?: boolean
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
const track = useTemplateRef<HTMLElement>('track')
const hiddenBefore = ref(false)
const hiddenAfter = ref(false)
function measure() {
  const el = track.value
  if (!el) return
  const offset = Math.abs(el.scrollLeft)
  hiddenBefore.value = offset > 1
  hiddenAfter.value = el.scrollWidth - el.clientWidth - offset > 1
}
useResizeObserver(track, measure)
watch(tiles, measure, { flush: 'post' })
</script>

<template>
  <div v-if="props.strip && tiles.length" ref="track" class="liwan-app-strip" role="group" :aria-label="props.menuLabel"
    :data-hidden-before="hiddenBefore" :data-hidden-after="hiddenAfter" @scroll.passive="measure">
    <NuxtLink v-for="item in tiles" :key="item.id" :to="item.to" :aria-current="item.id === props.app.id ? 'page' : undefined"
      :data-testid="`${props.testIdPrefix}${item.testId}`" @click="emit('navigate')">
      <ShellAppTile :icon="item.icon" :app="item.id" size="md" />
      <span class="w-full truncate">{{ item.label }}</span>
    </NuxtLink>
  </div>
  <UDropdownMenu
    v-else-if="props.groups.length"
    :items="menuItems"
    :disabled="props.disabled"
    :content="{ align: 'start', sideOffset: 6 }"
    :ui="{ content: 'w-(--reka-dropdown-menu-trigger-width) min-w-52 p-1.5 dark:bg-elevated dark:ring-accented dark:shadow-(--liwan-rail-shadow)', item: 'gap-2.5 rounded-inner px-2 py-1.5 font-medium pointer-coarse:min-h-[44px]' }"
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
