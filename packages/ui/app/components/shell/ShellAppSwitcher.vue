<script setup lang="ts">
import { useResizeObserver } from '@vueuse/core'
import type { ShellNavigationLink } from '../../types/shell'

// One application list, presented as a grouped menu or as four tiles at a time inside the phone drawer.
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
function revealCurrent() {
  const el = track.value
  if (!el) return
  // Scroll the strip alone. Keep its reading-order start when the current tile already fits.
  const current = el.querySelector<HTMLElement>('[aria-current="page"]')
  if (current) {
    const start = current.offsetLeft - el.scrollLeft
    if (start < -1 || start + current.offsetWidth > el.clientWidth + 1) {
      el.scrollTo({ left: current.offsetLeft - current.offsetWidth, behavior: 'instant' })
    }
  }
  measure()
}
useResizeObserver(track, revealCurrent)
watch([() => props.app.id, () => tiles.value.length], revealCurrent, { flush: 'post' })
</script>

<template>
  <template v-if="props.strip && tiles.length">
    <div class="liwan-app-strip-frame" :data-hidden-before="hiddenBefore" :data-hidden-after="hiddenAfter">
      <div ref="track" class="liwan-app-strip" role="group" :aria-label="props.menuLabel" @scroll.passive="measure">
        <NuxtLink v-for="item in tiles" :key="item.id" :to="item.to" :aria-current="item.id === props.app.id ? 'page' : undefined"
          :data-testid="`${props.testIdPrefix}${item.testId}`" @click="emit('navigate')">
          <ShellAppTile :icon="item.icon" :app="item.id" size="md" />
          <span class="w-full truncate">{{ item.label }}</span>
        </NuxtLink>
      </div>
    </div>
    <h3 class="liwan-app-strip-heading truncate">{{ props.app.label }}</h3>
  </template>
  <UDropdownMenu
    v-else-if="props.groups.length"
    :items="menuItems"
    :disabled="props.disabled"
    :content="{ align: 'start', sideOffset: 6 }"
    :ui="{ content: 'w-(--reka-dropdown-menu-trigger-width) min-w-52 p-1.5 dark:bg-elevated dark:ring-accented dark:shadow-(--liwan-rail-shadow)', item: 'min-h-[36px] items-center gap-2.5 rounded-inner px-2 py-1.5 font-medium aria-[current=page]:bg-(--liwan-rail-active) aria-[current=page]:text-(--liwan-rail-active-ink) pointer-coarse:min-h-[44px]' }"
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
