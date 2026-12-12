<script setup lang="ts">
import { computed, ref } from 'vue'
import type { IvrGraph, IvrNode } from '../../composables/telephony/ivrRouting'

const props = defineProps<{ graph: IvrGraph; selected: string; highlight: string[]; destinationLabels: Record<string, string> }>()
const emit = defineEmits<{ select: [id: string] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const viewport = ref<HTMLDivElement | null>(null)
const zoom = ref(1)
const pan = ref({ x: 0, y: 0 })
const width = 1200
const height = computed(() => Math.max(320, ...props.graph.nodes.map(node => node.row * 140 + 160)))
const rtl = computed(() => locale.value === 'ar')
const position = (node: IvrNode) => ({ x: rtl.value ? width - 260 - node.column * 300 : 20 + node.column * 300, y: 20 + node.row * 140 })
const points = computed(() => Object.fromEntries(props.graph.nodes.map(node => [node.id, position(node)])))
const viewBox = computed(() => `${pan.value.x} ${pan.value.y} ${width} ${height.value}`)
function label(node: IvrNode) {
  if (node.kind === 'did') return `\u2066${node.label}\u2069`
  if (node.kind === 'menu') return node.label
  const destination = props.destinationLabels[node.id] ?? t('telephony.ivr.unassigned')
  return `${t(`telephony.ivr.node.${node.kind}`, { digit: node.digit })} · ${node.kind === 'hours' ? `\u2066${node.label}\u2069` : destination}`
}
function path(from: string, to: string) {
  const a = points.value[from]; const b = points.value[to]
  if (!a || !b) return ''
  const ax = a.x + (rtl.value ? 0 : 240); const bx = b.x + (rtl.value ? 240 : 0)
  return `M ${ax} ${a.y + 42} C ${(ax + bx) / 2} ${a.y + 42}, ${(ax + bx) / 2} ${b.y + 42}, ${bx} ${b.y + 42}`
}
function midpoint(from: string, to: string) {
  const a = points.value[from]!; const b = points.value[to]!
  return { x: (a.x + b.x) / 2 + 80, y: b.y + 88 }
}
const edgeLabel = (kind: string, digit?: string) => kind === 'digit' ? t('telephony.ivr.press', { digit }) : t(`telephony.ivr.branch.${kind}`)
function changeZoom(delta: number) { if (hydrated.value) zoom.value = Math.max(0.1, Math.min(2.5, zoom.value + delta)) }
function move(x: number, y: number) { if (hydrated.value) pan.value = { x: pan.value.x + x, y: pan.value.y + y } }
function fit() {
  if (!hydrated.value) return
  zoom.value = Math.max(0.1, Math.min(1, (viewport.value?.clientWidth ?? width) / width, (viewport.value?.clientHeight ?? height.value) / height.value))
  pan.value = { x: 0, y: 0 }
  if (viewport.value) { viewport.value.scrollTop = 0; viewport.value.scrollLeft = 0 }
}
let drag: { x: number; y: number; panX: number; panY: number } | null = null
function startDrag(event: PointerEvent) {
  if (!hydrated.value || (event.target as Element).closest('button')) return
  drag = { x: event.clientX, y: event.clientY, panX: pan.value.x, panY: pan.value.y }
  ;(event.currentTarget as SVGElement).setPointerCapture(event.pointerId)
}
function dragTo(event: PointerEvent) {
  if (!drag) return
  const bounds = (event.currentTarget as SVGElement).getBoundingClientRect()
  pan.value = { x: drag.panX - (event.clientX - drag.x) * width / Math.max(1, bounds.width) / zoom.value, y: drag.panY - (event.clientY - drag.y) * height.value / Math.max(1, bounds.height) / zoom.value }
}
</script>

<template>
  <div class="grid min-w-0 gap-(--liwan-gap-card)">
    <div class="hidden flex-wrap items-center gap-2 md:flex" role="group" :aria-label="t('telephony.ivr.diagramControls')">
      <UButton v-for="control in [{ id: 'zoom-in', icon: 'i-lucide-zoom-in', run: () => changeZoom(.25) }, { id: 'zoom-out', icon: 'i-lucide-zoom-out', run: () => changeZoom(-.25) }, { id: 'fit', icon: 'i-lucide-scan', run: fit }, { id: 'pan-start', icon: 'i-lucide-arrow-right', run: () => move(rtl ? 80 : -80, 0) }, { id: 'pan-end', icon: 'i-lucide-arrow-left', run: () => move(rtl ? -80 : 80, 0) }, { id: 'pan-up', icon: 'i-lucide-arrow-up', run: () => move(0, -80) }, { id: 'pan-down', icon: 'i-lucide-arrow-down', run: () => move(0, 80) }]" :key="control.id" type="button" class="min-h-11 min-w-11 md:min-h-0 md:min-w-0" color="neutral" variant="outline" :icon="control.icon" :aria-label="t(`telephony.ivr.controls.${control.id}`)" :disabled="!hydrated" :data-testid="`ivr-${control.id}`" @click="control.run" />
      <span class="text-xs text-muted">{{ t('telephony.ivr.diagramHint') }}</span>
    </div>
    <div ref="viewport" class="hidden h-96 max-w-full overflow-auto md:block rounded-card ring ring-default" data-testid="ivr-viewport">
    <svg :viewBox="viewBox" :style="{ width: `${width * zoom}px`, height: `${height * zoom}px` }" class="block max-w-none touch-none bg-elevated" data-testid="ivr-svg" role="group" :aria-label="t('telephony.ivr.diagram')" @pointerdown="startDrag" @pointermove="dragTo" @pointerup="drag = null" @pointercancel="drag = null">
      <g v-for="(edge, index) in graph.edges" :key="`${edge.from}-${edge.to}`">
        <path :d="path(edge.from, edge.to)" fill="none" stroke="currentColor" :stroke-width="highlight.includes(edge.from) && highlight.includes(edge.to) ? 4 : 1.5" :class="highlight.includes(edge.from) && highlight.includes(edge.to) ? 'text-primary' : 'text-dimmed'" />
        <foreignObject v-if="points[edge.from] && points[edge.to]" :x="midpoint(edge.from, edge.to).x" :y="midpoint(edge.from, edge.to).y" width="110" height="48">
          <UButton type="button" size="xs" color="neutral" variant="soft" class="min-h-11 md:min-h-0" :label="edgeLabel(edge.kind, edge.label)" :aria-label="`${edgeLabel(edge.kind, edge.label)}: ${label(graph.nodes.find(node => node.id === edge.to)!)}`" :disabled="!hydrated" :data-testid="`ivr-edge-${index}`" @click="emit('select', edge.to)" />
        </foreignObject>
      </g>
      <foreignObject v-for="node in graph.nodes" :key="node.id" :x="position(node).x" :y="position(node).y" width="240" height="88">
        <UButton type="button" color="neutral" :variant="selected === node.id ? 'solid' : 'outline'" class="h-20 w-full justify-start whitespace-normal text-start" :label="label(node)" :disabled="!hydrated" :aria-pressed="selected === node.id" :aria-current="highlight.includes(node.id) ? 'step' : undefined" :data-testid="`ivr-node-${node.id}`" @click="emit('select', node.id)" />
      </foreignObject>
    </svg>
    </div>
    <div class="md:hidden">
      <p class="text-sm font-medium">{{ t('telephony.ivr.pathList') }}</p>
      <ol class="grid gap-2 py-2">
        <li v-for="node in graph.nodes" :key="node.id" class="grid gap-2">
          <p v-for="edge in graph.edges.filter(edge => edge.to === node.id)" :key="edge.from" class="text-xs text-muted">{{ edgeLabel(edge.kind, edge.label) }}</p>
          <UButton type="button" color="neutral" variant="outline" class="min-h-11 w-full justify-start whitespace-normal text-start" :label="label(node)" :disabled="!hydrated" :aria-pressed="selected === node.id" :aria-current="highlight.includes(node.id) ? 'step' : undefined" @click="emit('select', node.id)" />
        </li>
      </ol>
    </div>
  </div>
</template>
