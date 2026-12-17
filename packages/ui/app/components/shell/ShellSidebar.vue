<script setup lang="ts">
import { useMutationObserver, useResizeObserver } from '@vueuse/core'
import { provide } from 'vue'
import { SIDEBAR_DRAWER } from '../../composables/useSidebarCollapsed'
import BrandWordmark from '../shared/layout/BrandWordmark.vue'

// The one sidebar: the brand mark, then `org` (the organisation) and `core` (the icon row of the core applications),
// both kept in either mode, then the default slot (global mode: the base and pinned applications; app mode: the open
// application and its links), and `footer` (the three general destinations), fixed under the list. `surface="drawer"`
// is the same content flat inside the drawer, without the brand mark and the core row.
// The list scrolls without a scrollbar, so whichever edge has rows hidden past it dissolves and gets a slim strip of its own
// beside the list, holding a small chevron that never lies over a row: the cue is measured here in script (the list, its content and the window resize, and every scroll), so it holds in the
// icon strip and the drawer and under reduced motion alike.
// Presentational: labels and rows come in as props and slots.
const props = withDefaults(defineProps<{
  /** Accessible name of the landmark. */
  label: string
  /** Where the brand mark leads (the user's start page). */
  homeTo: string
  /** The product name beside the mark. */
  brandName: string
  /** Small line under the product name. */
  caption?: string
  /** `sidebar` is the fixed desktop column, `drawer` the flat copy inside the phone drawer. */
  surface?: 'sidebar' | 'drawer'
  /** `global` lists the day and the applications, `app` the links of the open application. */
  mode?: 'global' | 'app'
  /** Prefix of the test id, so the drawer copy and the column never share one. */
  testIdPrefix?: string
}>(), { surface: 'sidebar', mode: 'global', testIdPrefix: '' })
defineSlots<{ org?: () => unknown; core?: () => unknown; default?: () => unknown; footer?: () => unknown }>()
provide(SIDEBAR_DRAWER, props.surface === 'drawer')

const body = useTemplateRef<HTMLElement>('body')
const hiddenBefore = ref(false)
const hiddenAfter = ref(false)
function measureEdges() {
  const el = body.value
  if (!el) return
  hiddenBefore.value = el.scrollTop > 1
  hiddenAfter.value = el.scrollHeight - el.clientHeight - el.scrollTop > 1
}
useResizeObserver(body, measureEdges)
useMutationObserver(body, measureEdges, { childList: true, subtree: true })
onMounted(measureEdges)
</script>

<template>
  <aside class="liwan-sidebar liwan-print-hide" :data-testid="`${props.testIdPrefix}application-navigation`" :data-surface="props.surface" :data-mode="props.mode" :aria-label="props.label">
    <ShellTip v-if="props.surface === 'sidebar'" :label="props.brandName">
      <NuxtLink :to="props.homeTo" class="liwan-side-brand" :aria-label="`${props.brandName}: ${props.label}`">
        <BrandWordmark size="lg" mark-only />
        <span class="liwan-side-brand-copy">
          <span class="liwan-side-brand-name">{{ props.brandName }}</span>
          <span v-if="props.caption" class="liwan-side-brand-caption">{{ props.caption }}</span>
        </span>
      </NuxtLink>
    </ShellTip>
    <slot name="org" />
    <slot v-if="props.surface === 'sidebar'" name="core" />
    <div class="liwan-side-scroll">
      <span v-if="hiddenBefore" class="liwan-side-more" data-edge="before" aria-hidden="true"><UIcon name="i-lucide-chevron-up" /></span>
      <nav ref="body" class="liwan-side-body" data-fresh-navigation :aria-label="props.label" :data-hidden-before="hiddenBefore ? 'true' : undefined" :data-hidden-after="hiddenAfter ? 'true' : undefined" @scroll.passive="measureEdges">
        <!-- Keyed on the mode: switching between the day and an application swaps the body, never the sidebar itself. -->
        <Transition name="liwan-side-swap" mode="out-in">
          <div :key="props.mode" class="liwan-side-swap" :data-mode="props.mode"><slot /></div>
        </Transition>
      </nav>
      <span v-if="hiddenAfter" class="liwan-side-more" data-edge="after" aria-hidden="true"><UIcon name="i-lucide-chevron-down" /></span>
    </div>
    <div v-if="$slots.footer" class="liwan-side-footer">
      <slot name="footer" />
    </div>
  </aside>
</template>
