<script setup lang="ts">
import { provide } from 'vue'
import { SIDEBAR_DOCK_COLLAPSED } from '../../composables/useSidebarCollapsed'

// The application frame: a fixed sidebar on the inline-start side, and beside it the workspace column holding the
// sticky top bar above the page and optional docked side panel. The bottom tab bar and the overlay slide-over panels
// sit last so they layer over the page.
// Geometry lives in packages/ui/app/assets/css/shell.css (.liwan-shell custom properties). Without a `sidebar` slot
// the workspace takes the whole width (data-sidebar="none").
const props = defineProps<{ dockOpen?: boolean; fullCanvas?: boolean }>()
const slots = useSlots()
defineSlots<{ sidebar?: () => unknown; topbar?: () => unknown; dock?: () => unknown; bottom?: () => unknown; overlay?: () => unknown; default?: () => unknown }>()
provide(SIDEBAR_DOCK_COLLAPSED, computed(() => Boolean(props.dockOpen)))
const { localeProperties } = useI18n()
const dir = computed(() => localeProperties.value.dir ?? 'ltr')
</script>

<template>
  <div
    data-liwan-shell
    class="liwan-shell"
    :data-direction="dir"
    :data-sidebar="slots.sidebar ? undefined : 'none'"
    :data-dock-open="props.dockOpen ? 'true' : undefined"
    :data-full-canvas="props.fullCanvas ? 'true' : undefined"
  >
    <slot name="sidebar" />
    <div class="liwan-shell-workspace">
      <slot name="topbar" />
      <div class="liwan-shell-body">
        <div class="liwan-shell-stage">
          <slot />
        </div>
        <slot name="dock" />
      </div>
    </div>
    <slot name="bottom" />
    <slot name="overlay" />
  </div>
</template>
