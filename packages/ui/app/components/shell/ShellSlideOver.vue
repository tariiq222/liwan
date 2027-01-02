<script setup lang="ts">
import { onClickOutside, useEventListener } from '@vueuse/core'
import type { RouteLocationRaw } from 'vue-router'
import { overlayOwnsEscape } from '../../composables/useEscapeBack'

// A panel that opens under the top bar on the inline-end side (380px): title, an "open all" link, close, and the
// body. It is not a modal: the page behind stays usable, and the panel closes on Escape, on a click outside it, on
// a second click of its trigger and, in the app, on a route change. The trigger is marked `data-slide-over-trigger`
// and is ignored by the outside click, as are menus and popovers opened from inside the panel. Focus returns to the
// trigger through the host's `close`. Closed, the panel is only hidden, so a host that keeps it mounted (the
// assistant's half-typed message) keeps its content.
const props = withDefaults(defineProps<{
  open: boolean
  id: string
  title: string
  closeLabel: string
  allTo?: RouteLocationRaw
  allLabel?: string
  /** The body fills the panel edge to edge (a hosted component with its own padding). */
  flush?: boolean
  /** Dock beside the open page on desktop (>= 1100px) instead of floating as an overlay. */
  docked?: boolean
}>(), { docked: false })
const emit = defineEmits<{ close: [] }>()
defineSlots<{ lead?: () => unknown; default?: () => unknown }>()
const panel = ref<HTMLElement | null>(null)

// The panel hangs from its trigger: its inline-end edge is the trigger's inline-end edge (so it never overhangs the
// header's content margin, which the trigger sits inside), pulled in only when the panel would leave the window. The
// trigger is the element that names this panel in `aria-controls`. On a phone the panel spans the screen (CSS).
const PANEL_WINDOW_GAP = 10
const anchorEnd = ref<string>()
function anchor() {
  if (props.docked) return
  const trigger = document.querySelector<HTMLElement>(`[aria-controls="${props.id}"]`)
  if (!trigger || !panel.value) return
  const width = document.documentElement.clientWidth
  const rect = trigger.getBoundingClientRect()
  const rtl = getComputedStyle(document.documentElement).direction === 'rtl'
  const edge = rtl ? rect.left : width - rect.right
  anchorEnd.value = `${Math.round(Math.max(PANEL_WINDOW_GAP, Math.min(edge, width - panel.value.offsetWidth - PANEL_WINDOW_GAP)))}px`
}
const isNarrowViewport = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 1099px)').matches
onMounted(() => { if (props.open && !props.docked) anchor() })
watch(() => props.open, (open) => { if (open && !props.docked) anchor() }, { flush: 'post' })
useEventListener(() => (typeof window === 'undefined' ? undefined : window), 'resize', () => { if (props.open && !props.docked) anchor() })
onClickOutside(panel, () => {
  if (props.open && (!props.docked || isNarrowViewport())) emit('close')
}, { ignore: ['[data-slide-over-trigger]', '[data-dismissable-layer]', '[data-reka-popper-content-wrapper]'] })
useEventListener(() => (typeof document === 'undefined' ? undefined : document), 'keydown', (event: KeyboardEvent) => {
  // A menu or dialog that owns the key (reka-ui layers) closes first; an IME composition keeps it too. The panel's own
  // layer is excluded from that test: it carries `data-dismissable-layer` so the page's shortcuts stand down while it is
  // open as an overlay, and a plain `overlayOwnsEscape(document)` would find the panel itself and make Escape do nothing.
  if (!props.open || event.key !== 'Escape' || event.defaultPrevented || event.isComposing || event.keyCode === 229 || overlayOwnsEscape(document, panel.value)) return
  event.stopPropagation()
  emit('close')
}, { capture: true })
</script>

<template>
  <Transition :name="props.docked ? 'liwan-dock' : 'liwan-slideover'">
    <aside
      v-show="props.open"
      :id="props.id"
      ref="panel"
      :class="[props.docked ? 'liwan-dock-panel' : 'liwan-slideover', 'liwan-print-hide']"
      :style="!props.docked && anchorEnd ? { '--liwan-slideover-end': anchorEnd } : undefined"
      tabindex="-1"
      role="dialog"
      aria-modal="false"
      :aria-label="props.title"
      :data-testid="props.id"
      :data-docked="props.docked ? 'true' : undefined"
      :data-dismissable-layer="props.open && !props.docked ? '' : undefined"
    >
      <div v-if="props.docked" class="liwan-dock-head">
        <slot name="lead" />
        <h2 class="liwan-dock-title">{{ props.title }}</h2>
        <NuxtLink
          v-if="props.allTo"
          :to="props.allTo"
          class="liwan-dock-action"
          :title="props.allLabel"
          :aria-label="props.allLabel"
          :data-testid="`${props.id}-all`"
        >
          <UIcon name="i-lucide-maximize-2" class="size-4" aria-hidden="true" />
        </NuxtLink>
        <button
          type="button"
          class="liwan-dock-action"
          :title="props.closeLabel"
          :aria-label="props.closeLabel"
          :data-testid="`${props.id}-close`"
          @click="emit('close')"
        >
          <UIcon name="i-lucide-x" class="size-4" aria-hidden="true" />
        </button>
      </div>
      <div v-else class="liwan-slideover-head">
        <slot name="lead" />
        <h2 class="liwan-slideover-title">{{ props.title }}</h2>
        <NuxtLink v-if="props.allTo" :to="props.allTo" class="liwan-slideover-all" :data-testid="`${props.id}-all`">{{ props.allLabel }}</NuxtLink>
        <button type="button" class="liwan-slideover-close" :style="props.allTo ? undefined : 'margin-inline-start:auto'" :aria-label="props.closeLabel" :data-testid="`${props.id}-close`" @click="emit('close')">
          <UIcon name="i-lucide-x" class="size-5" aria-hidden="true" />
        </button>
      </div>
      <div :class="props.docked ? 'liwan-dock-body' : 'liwan-slideover-body'" :data-flush="props.flush ? 'true' : undefined"><slot /></div>
    </aside>
  </Transition>
</template>
