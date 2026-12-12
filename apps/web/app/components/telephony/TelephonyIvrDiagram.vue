<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import type { IvrGraph, IvrNode } from '../../composables/telephony/ivrRouting'

const props = defineProps<{ graph: IvrGraph; selected: string; highlight: string[]; destinationLabels: Record<string, string> }>()
const emit = defineEmits<{ select: [id: string] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const viewport = ref<HTMLDivElement | null>(null)
const zoom = ref(1)
const pan = ref({ x: 0, y: 0 })
const arrowId = `ivr-arrow-${useId()}`
const width = computed(() => Math.max(320, ...props.graph.nodes.map(node => node.column * 336 + 280)))
const height = computed(() => Math.max(320, ...props.graph.nodes.map(node => node.row * 128 + 136)))
const rtl = computed(() => locale.value === 'ar')
const position = (node: IvrNode) => ({ x: rtl.value ? width.value - 260 - node.column * 336 : 20 + node.column * 336, y: 20 + node.row * 128 })
const points = computed(() => Object.fromEntries(props.graph.nodes.map(node => [node.id, position(node)])))
const viewBox = computed(() => `${pan.value.x} ${pan.value.y} ${width.value} ${height.value}`)
function title(node: IvrNode) {
  if (node.kind === 'did' || node.kind === 'hours') return `\u2066${node.label}\u2069`
  if (node.kind === 'menu') return node.label
  return props.destinationLabels[node.id] ?? t('telephony.ivr.unassigned')
}
function typeLabel(node: IvrNode) {
  if (node.kind === 'fallback') return t('telephony.ivr.fallback')
  if (node.destination?.type === 'menu') return t('telephony.ivr.submenu')
  if (node.kind === 'option') return node.destination ? t(`telephony.destination.type.${node.destination.type}`) : t('telephony.ivr.destination')
  return t(`telephony.ivr.node.${node.kind}`)
}
const label = (node: IvrNode) => `${typeLabel(node)} · ${title(node)}`
function icon(node: IvrNode) {
  if (node.kind === 'did') return 'i-lucide-phone-incoming'
  if (node.kind === 'hours') return 'i-lucide-clock-3'
  if (node.kind === 'closed') return 'i-lucide-moon'
  if (node.kind === 'menu' || node.destination?.type === 'menu') return 'i-lucide-workflow'
  if (node.kind === 'fallback') return 'i-lucide-corner-down-left'
  if (node.destination?.type === 'queue') return 'i-lucide-users'
  if (node.destination?.type === 'hangup') return 'i-lucide-phone-off'
  return 'i-lucide-headset'
}
function path(from: string, to: string) {
  const a = points.value[from]; const b = points.value[to]
  if (!a || !b) return ''
  const ax = a.x + (rtl.value ? 0 : 240); const bx = b.x + (rtl.value ? 240 : 0)
  return `M ${ax} ${a.y + 48} C ${(ax + bx) / 2} ${a.y + 48}, ${(ax + bx) / 2} ${b.y + 48}, ${bx} ${b.y + 48}`
}
function midpoint(to: string, digit: boolean) {
  const b = points.value[to]!
  return { x: rtl.value ? b.x + 248 : b.x - 88, y: b.y + (digit ? 30 : 22) }
}
const edgeLabel = (kind: string, digit?: string) => kind === 'digit' ? t('telephony.ivr.press', { digit }) : t(`telephony.ivr.branch.${kind}`)
function changeZoom(delta: number) { if (hydrated.value) zoom.value = Math.max(0.6, Math.min(1.75, zoom.value + delta)) }
function fit() {
  if (!hydrated.value) return
  zoom.value = Math.max(0.6, Math.min(1, (viewport.value?.clientWidth ?? width.value) / width.value, (viewport.value?.clientHeight ?? height.value) / height.value))
  pan.value = { x: 0, y: 0 }
  if (viewport.value) { viewport.value.scrollTop = 0; viewport.value.scrollLeft = 0 }
}
watch(() => props.graph.nodes.map(node => node.id).join(','), () => { pan.value = { x: 0, y: 0 }; zoom.value = 1; if (viewport.value) { viewport.value.scrollTop = 0; viewport.value.scrollLeft = 0 } })
let drag: { x: number; y: number; panX: number; panY: number } | null = null
function startDrag(event: PointerEvent) {
  if (!hydrated.value || (event.target as Element).closest('button')) return
  drag = { x: event.clientX, y: event.clientY, panX: pan.value.x, panY: pan.value.y }
  ;(event.currentTarget as SVGElement).setPointerCapture(event.pointerId)
}
function dragTo(event: PointerEvent) {
  if (!drag) return
  const bounds = (event.currentTarget as SVGElement).getBoundingClientRect()
  pan.value = { x: drag.panX - (event.clientX - drag.x) * width.value / Math.max(1, bounds.width), y: drag.panY - (event.clientY - drag.y) * height.value / Math.max(1, bounds.height) }
}
</script>

<template>
  <div class="grid min-w-0 gap-2">
    <div class="hidden items-center justify-between gap-2 md:flex">
      <p class="text-xs text-muted">{{ t('telephony.ivr.canvasHint') }}</p>
      <div class="flex shrink-0 items-center gap-1" role="group" :aria-label="t('telephony.ivr.diagramControls')">
        <UButton type="button" size="sm" color="neutral" variant="ghost" icon="i-lucide-minus" :aria-label="t('telephony.ivr.controls.zoom-out')" :disabled="!hydrated || zoom <= .6" data-testid="ivr-zoom-out" @click="changeZoom(-.1)" />
        <span class="w-10 text-center text-xs tabular-nums text-muted" aria-live="polite">{{ Math.round(zoom * 100) }}%</span>
        <UButton type="button" size="sm" color="neutral" variant="ghost" icon="i-lucide-plus" :aria-label="t('telephony.ivr.controls.zoom-in')" :disabled="!hydrated || zoom >= 1.75" data-testid="ivr-zoom-in" @click="changeZoom(.1)" />
        <UButton type="button" size="sm" color="neutral" variant="outline" icon="i-lucide-scan" :label="t('telephony.ivr.controls.fit')" :disabled="!hydrated" data-testid="ivr-fit" @click="fit" />
      </div>
    </div>
    <div ref="viewport" class="hidden h-128 max-w-full overflow-auto rounded-card bg-elevated ring ring-default md:block" data-testid="ivr-viewport">
      <div class="grid min-h-full min-w-full place-items-center" :style="{ width: `${width * zoom}px`, height: `${height * zoom}px` }">
        <svg :viewBox="viewBox" :style="{ width: `${width * zoom}px`, height: `${height * zoom}px` }" class="block max-w-none touch-none" data-testid="ivr-svg" role="group" :aria-label="t('telephony.ivr.diagram')" @pointerdown="startDrag" @pointermove="dragTo" @pointerup="drag = null" @pointercancel="drag = null">
          <defs><marker :id="arrowId" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor" /></marker></defs>
          <g v-for="(edge, index) in graph.edges" :key="`${edge.from}-${edge.to}`">
            <path :d="path(edge.from, edge.to)" fill="none" stroke="currentColor" :marker-end="`url(#${arrowId})`" :stroke-width="highlight.includes(edge.from) && highlight.includes(edge.to) ? 3 : 1.5" :class="highlight.includes(edge.from) && highlight.includes(edge.to) ? 'text-primary' : 'text-dimmed'" />
            <foreignObject v-if="edge.kind !== 'next' && points[edge.from] && points[edge.to]" :x="midpoint(edge.to, edge.kind === 'digit').x" :y="midpoint(edge.to, edge.kind === 'digit').y" width="80" height="56">
              <div class="flex justify-center"><UButton type="button" size="sm" color="neutral" :variant="highlight.includes(edge.to) ? 'solid' : 'outline'" :class="edge.kind === 'digit' ? 'size-9 justify-center font-semibold' : 'whitespace-normal text-center text-xs'" :label="edge.kind === 'digit' ? edge.label : edgeLabel(edge.kind)" :aria-label="`${edgeLabel(edge.kind, edge.label)}: ${label(graph.nodes.find(node => node.id === edge.to)!)}`" :disabled="!hydrated" :data-testid="`ivr-edge-${index}`" @click="emit('select', edge.to)" /></div>
            </foreignObject>
          </g>
          <foreignObject v-for="item in graph.nodes" :key="item.id" :x="position(item).x" :y="position(item).y" width="240" height="96">
            <UButton type="button" color="neutral" :variant="selected === item.id ? 'solid' : 'outline'" class="w-full justify-start whitespace-normal text-start" :style="{ height: '96px' }" :class="[item.kind === 'fallback' && 'border-dashed', highlight.includes(item.id) && selected !== item.id && 'ring-2 ring-primary']" :aria-label="label(item)" :disabled="!hydrated" :aria-pressed="selected === item.id" :aria-current="highlight.includes(item.id) ? 'step' : undefined" :data-testid="`ivr-node-${item.id}`" @click="emit('select', item.id)">
              <UIcon :name="icon(item)" class="size-5 shrink-0" />
              <span class="grid min-w-0 gap-1"><span class="text-xs font-normal" :class="selected === item.id ? 'text-inverted/70' : 'text-muted'">{{ typeLabel(item) }}</span><span class="whitespace-normal break-words text-sm font-semibold">{{ title(item) }}</span></span>
              <UIcon v-if="item.destination?.type === 'menu'" name="i-lucide-chevron-left" class="ms-auto size-4 shrink-0 ltr:rotate-180" />
            </UButton>
          </foreignObject>
        </svg>
      </div>
    </div>
    <div class="md:hidden">
      <p class="text-sm font-medium">{{ t('telephony.ivr.pathList') }}</p>
      <ol class="grid gap-2 py-2">
        <li v-for="item in graph.nodes" :key="item.id" class="grid gap-2">
          <p v-for="edge in graph.edges.filter(edge => edge.to === item.id)" :key="edge.from" class="flex items-center gap-2 text-xs text-muted"><UBadge color="neutral" variant="outline" :label="edge.kind === 'digit' ? edge.label : edgeLabel(edge.kind)" />{{ typeLabel(item) }}</p>
          <UButton type="button" color="neutral" :variant="selected === item.id ? 'solid' : 'outline'" class="min-h-11 w-full justify-start whitespace-normal text-start" :icon="icon(item)" :label="title(item)" :disabled="!hydrated" :aria-pressed="selected === item.id" :aria-current="highlight.includes(item.id) ? 'step' : undefined" @click="emit('select', item.id)" />
        </li>
      </ol>
    </div>
  </div>
</template>
