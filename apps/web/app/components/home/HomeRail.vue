<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref } from 'vue'
// A horizontal rail that snaps card by card, with prev/next scroll controls and edge fades (DESIGN.md §3).
// It is a focusable labelled region, so keyboard users can scroll it directly too.
defineProps<{ label: string }>()
const { t } = useI18n()
const hydrated = useHydrated()
const rail = ref<HTMLElement | null>(null)
const FADE_WIDTH = 36
const SCROLL_STEP = 316
const fadeLeft = ref(0)
const fadeRight = ref(0)
const canPrev = ref(false)
const canNext = ref(false)
const fadeStyle = computed(() => ({ '--tabs-fade-l': `${fadeLeft.value}px`, '--tabs-fade-r': `${fadeRight.value}px` }))

function syncScroll() {
  const el = rail.value
  if (!el || typeof el.scrollWidth !== 'number' || typeof el.clientWidth !== 'number' || typeof getComputedStyle !== 'function') return
  const room = el.scrollWidth - el.clientWidth
  if (room <= 1) {
    fadeLeft.value = 0
    fadeRight.value = 0
    canPrev.value = false
    canNext.value = false
    return
  }
  const rtl = getComputedStyle(el).direction === 'rtl'
  const [min, max] = rtl ? [-room, 0] : [0, room]
  const hasLeft = el.scrollLeft > min + 1
  const hasRight = el.scrollLeft < max - 1
  fadeLeft.value = hasLeft ? FADE_WIDTH : 0
  fadeRight.value = hasRight ? FADE_WIDTH : 0
  canPrev.value = rtl ? hasRight : hasLeft
  canNext.value = rtl ? hasLeft : hasRight
}

function step(direction: -1 | 1) {
  const el = rail.value
  if (!el) return
  const rtl = getComputedStyle(el).direction === 'rtl'
  const reduced = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const delta = (rtl ? -1 : 1) * direction * SCROLL_STEP
  el.scrollBy({ left: delta, behavior: reduced ? 'auto' : 'smooth' })
}

let observer: ResizeObserver | undefined
let mutations: MutationObserver | undefined
onMounted(() => {
  syncScroll()
  if (rail.value && typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(syncScroll)
    observer.observe(rail.value)
  }
  if (rail.value && typeof MutationObserver !== 'undefined') {
    mutations = new MutationObserver(() => { syncScroll() })
    mutations.observe(rail.value, { childList: true })
  }
})
onUpdated(() => { void nextTick(syncScroll) })
onBeforeUnmount(() => {
  observer?.disconnect()
  mutations?.disconnect()
})
</script>

<template>
  <!-- The padding and the matching negative margin leave room for a card's lift and shadow without clipping them. -->
  <div class="relative">
    <UButton
      v-if="canPrev"
      type="button"
      color="neutral"
      variant="outline"
      square
      size="sm"
      icon="i-lucide-chevron-right"
      :ui="{ leadingIcon: 'ltr:rotate-180' }"
      :disabled="!hydrated"
      :aria-label="t('states.previous')"
      data-testid="home-rail-prev"
      class="absolute start-2 top-1/2 z-20 -translate-y-1/2 bg-default/95 shadow-md"
      @click="step(-1)"
    />
    <div
      ref="rail"
      role="region"
      tabindex="0"
      :aria-label="label"
      :style="fadeStyle"
      class="liwan-scroll-fade-x -mx-1.5 -mb-5 -mt-4 flex scroll-px-1.5 snap-x snap-mandatory items-stretch gap-(--liwan-gap-card) overflow-x-auto px-1.5 pb-10 pt-4 [scrollbar-width:none] *:shrink-0 *:snap-start focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary [&::-webkit-scrollbar]:hidden"
      @scroll.passive="syncScroll"
    >
      <slot />
    </div>
    <UButton
      v-if="canNext"
      type="button"
      color="neutral"
      variant="outline"
      square
      size="sm"
      icon="i-lucide-chevron-left"
      :ui="{ leadingIcon: 'ltr:rotate-180' }"
      :disabled="!hydrated"
      :aria-label="t('states.next')"
      data-testid="home-rail-next"
      class="absolute end-2 top-1/2 z-20 -translate-y-1/2 bg-default/95 shadow-md"
      @click="step(1)"
    />
  </div>
</template>
