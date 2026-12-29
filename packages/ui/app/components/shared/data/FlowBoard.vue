<script setup lang="ts" generic="N extends FlowBoardNode">
import { useMediaQuery } from '@vueuse/core'
import {
  FLOW_BOARD_DRAG_THRESHOLD,
  FLOW_BOARD_MAX_ZOOM,
  FLOW_BOARD_MIN_ZOOM,
  connectorPath,
  resolvePositions,
  revealRect,
  toPhysicalX,
  type FlowBoardEdge,
  type FlowBoardNode,
  type FlowBoardPoint,
  type FlowBoardRect,
  type FlowBoardSize,
} from '../../../utils/flowBoard'
import SubCard from '../layout/SubCard.vue'
import SegmentedControl from './SegmentedControl.vue'

/*
 * The flow board (DESIGN.md §5 and §6): what the system does by itself, step by step. Nodes stand where the reader drags
 * them, the board draws the connections, and a step is edited in a panel docked inside the board. It stores nothing: the
 * caller owns the nodes, their positions, the panel's fields and what `move`, `connect`, `add` and `arrange` do.
 *
 * Positions are logical points (utils/flowBoard.ts); a node without one hangs under its predecessor. Below 768px every
 * stored position is ignored, so the board is one column, and the panel covers it.
 *
 * Keyboard: the board is one tab stop. The arrows, Home and End walk the stops in node order, Enter or Space opens one
 * and moves into the panel, Escape closes it and returns. Dragging has no keyboard form here: the panel offers it.
 *
 * Opening and closing only ask through `v-model:selected`. A caller guarding unsaved fields leaves the value alone and
 * focus stays; if it accepts later, focus moves then.
 *
 * `--liwan-flow-board-height` on the component sets the height of the drawing.
 */
const props = withDefaults(defineProps<{
  /** In keyboard order. */
  nodes: N[]
  edges: FlowBoardEdge[]
  /** The stored positions by node id; an id that is not drawn is ignored. */
  positions: Record<string, FlowBoardPoint>
  /** The accessible name of the board. */
  label: string
  /** No drag, no port, no plus and no arrange; the panel still opens. */
  readonly?: boolean
  /** The ids of the nodes to keep in full colour while the others are dimmed; `null` dims nothing. */
  highlighted?: readonly string[] | null
}>(), { readonly: false, highlighted: null })

/** The id of the stop whose panel is open. Fully controlled when the caller binds it. */
const selected = defineModel<string | null>('selected', { default: null })
const emit = defineEmits<{
  /** Once, on drop. */
  move: [id: string, point: FlowBoardPoint]
  connect: [from: string, to: string]
  add: [edge: { from: string; to: string }]
  arrange: []
}>()
defineSlots<{
  /**
   * Bind `stop(id)` on each element that opens a panel; a node that binds none is one stop itself, under its own id.
   * `open(id)` opens a panel from any other element: a pointer shortcut to a stop that is bound elsewhere, once.
   */
  node?: (scope: { node: N; selected: string | null; highlighted: boolean; stop: (id: string) => Record<string, unknown>; open: (id: string) => void }) => unknown
  panel?: (scope: { close: () => void }) => unknown
  toolbar?: () => unknown
  bar?: () => unknown
  empty?: () => unknown
}>()

const { t, localeProperties } = useI18n()
const hydrated = useHydrated()
const wide = useMediaQuery('(min-width: 768px)')
// The server cannot know the width, so the phone layout waits for hydration; nothing is visible before the first measure.
const compact = computed(() => hydrated.value && !wide.value)
const editable = computed(() => hydrated.value && !props.readonly)
const direction = computed<'rtl' | 'ltr'>(() => (localeProperties.value.dir === 'rtl' ? 'rtl' : 'ltr'))

const viewport = useTemplateRef<HTMLElement>('viewport')
const panel = useTemplateRef<HTMLElement>('panel')

/* Measuring. One observer reads every node's box, and the viewport's to know when the board can be framed. */
const sizes = shallowRef<Record<string, FlowBoardSize>>({})
const viewportVisible = ref(false)
const nodeElements = new Map<string, HTMLElement>()
let observer: ResizeObserver | undefined

function measure(entries: readonly Pick<ResizeObserverEntry, 'target'>[]) {
  const next = { ...sizes.value }
  for (const entry of entries) {
    const element = entry.target as HTMLElement
    if (element === viewport.value) viewportVisible.value = element.clientWidth > 0
    else next[element.getAttribute('data-node-id')!] = { width: element.offsetWidth, height: element.offsetHeight }
  }
  sizes.value = next
}

function keepNode(id: string, element: unknown) {
  const known = nodeElements.get(id)
  if (known === element) return
  if (known) observer?.unobserve(known)
  if (element) {
    nodeElements.set(id, element as HTMLElement)
    observer?.observe(element as HTMLElement)
  }
  else {
    nodeElements.delete(id)
    // The id may come back with another box.
    const { [id]: _removed, ...rest } = sizes.value
    sizes.value = rest
  }
}

/* Placing. */
/** The node under the pointer while it is dragged, at its new point. */
const dragged = shallowRef<{ id: string; point: FlowBoardPoint } | null>(null)
const positions = computed(() => {
  const stored = compact.value ? {} : { ...props.positions }
  if (dragged.value) stored[dragged.value.id] = dragged.value.point
  return resolvePositions(props.nodes.map(node => node.id), sizes.value, stored)
})
/** The boxes of the measured nodes, in physical board coordinates. */
const rects = computed(() => new Map(props.nodes.flatMap((node): [string, FlowBoardRect][] => {
  const size = sizes.value[node.id]
  if (!size) return []
  const point = positions.value[node.id]!
  return [[node.id, { x: toPhysicalX(point.x, direction.value) - size.width / 2, y: point.y, ...size }]]
})))
const placement = (x: number, y: number) => ({ '--flow-x': `${x}px`, '--flow-y': `${y}px` })
const nodePlacement = (id: string) => placement(toPhysicalX(positions.value[id]!.x, direction.value), positions.value[id]!.y)

const isHighlighted = (id: string) => props.highlighted?.includes(id) ?? false
const connections = computed(() => props.edges.flatMap((edge) => {
  const from = rects.value.get(edge.from)
  const to = rects.value.get(edge.to)
  if (!from || !to) return []
  const start = { x: from.x + from.width / 2, y: from.y + from.height }
  return [{
    ...edge,
    key: `${edge.from}>${edge.to}`,
    path: connectorPath(from, to),
    start,
    middle: { x: (start.x + to.x + to.width / 2) / 2, y: (start.y + to.y) / 2 },
    highlighted: isHighlighted(edge.from) && isHighlighted(edge.to),
  }]
}))
const labels = computed(() => connections.value.filter(connection => connection.label))
const additionsAfter = (id: string) => (props.readonly ? [] : connections.value.filter(connection => connection.from === id && connection.addLabel))

/* Viewing. */
const panelWidth = () => panel.value?.offsetWidth ?? 0
/** On a phone the open panel covers the drawing. */
const covered = computed(() => compact.value && selected.value !== null)
const { view, start: frameStart, fit: frameAll, zoomBy } = useFlowBoardView(viewport, () => ({
  rects: [...rects.value.values()],
  panelWidth: covered.value ? 0 : panelWidth(),
  direction: direction.value,
  widthOnly: compact.value,
}))
/** The view moves by itself (a button, a revealed node) and may animate; a view that follows the hand may not. */
const gliding = ref(false)

/** The part of the viewport the panel leaves free. */
function freeArea(): FlowBoardRect {
  const width = panelWidth()
  return { x: direction.value === 'rtl' ? width : 0, y: 0, width: viewport.value!.clientWidth - width, height: viewport.value!.clientHeight }
}

function reveal(nodeId: string | undefined) {
  const rect = nodeId === undefined ? undefined : rects.value.get(nodeId)
  if (!rect || !viewport.value || covered.value) return
  gliding.value = true
  view.value = revealRect(view.value, rect, freeArea())
}

/** The stop the panel opened on, until its node has a box: one added in the same tick is measured after the next frame. */
const revealing = ref<string | null>(null)
const revealingRect = computed(() => (revealing.value === null ? undefined : rects.value.get(nodeOf(revealing.value) ?? '')))
watch(revealingRect, (rect) => {
  if (!rect) return
  reveal(nodeOf(revealing.value!))
  revealing.value = null
}, { flush: 'post' })

// Framing waits for every drawn node to be measured, so a caller may change the nodes and call `start()` at once.
const framing = ref<'start' | 'all' | null>('start')
const measured = computed(() => viewportVisible.value && props.nodes.length > 0 && props.nodes.every(node => sizes.value[node.id]))
watch([framing, measured], () => {
  if (!framing.value || !measured.value) return
  if (framing.value === 'start') frameStart()
  else frameAll()
  framing.value = null
  if (selected.value !== null) reveal(nodeOf(selected.value))
}, { flush: 'post' })
watch(compact, () => { framing.value = 'start' })

function frame(scope: 'start' | 'all') {
  gliding.value = true
  framing.value = scope
}
/** Shows the first view again, for a caller that has just arranged the nodes. */
defineExpose({ start: () => frame('start') })

const ZOOM_STEP = 1.25
const controls = computed(() => [
  { value: 'zoomIn', label: t('app.flow.zoomIn'), icon: 'i-lucide-zoom-in', disabled: view.value.scale >= FLOW_BOARD_MAX_ZOOM },
  { value: 'zoomOut', label: t('app.flow.zoomOut'), icon: 'i-lucide-zoom-out', disabled: view.value.scale <= FLOW_BOARD_MIN_ZOOM },
  { value: 'fit', label: t('app.flow.fit'), icon: 'i-lucide-maximize' },
  // The phone's column is always arranged.
  ...(props.readonly || compact.value ? [] : [{ value: 'arrange', label: t('app.flow.arrange'), icon: 'i-lucide-align-vertical-space-around' }]),
])
function onControl(control: string) {
  if (control === 'arrange') emit('arrange')
  else if (control === 'fit') frame('all')
  else {
    gliding.value = true
    zoomBy(control === 'zoomIn' ? ZOOM_STEP : 1 / ZOOM_STEP)
  }
}

/* Stops. The caller's content may bind them anywhere, also inside its own components, so the document says which exist. */
interface Stop { id: string; nodeId: string }
/** The stops bound by the caller's content; `null` until the document was read. */
const contentStops = shallowRef<Stop[] | null>(null)
const stops = computed<Stop[]>(() => {
  const bound = contentStops.value
  if (!bound) return []
  return props.nodes.flatMap((node) => {
    const own = bound.filter(stop => stop.nodeId === node.id)
    return own.length ? own : [{ id: node.id, nodeId: node.id }]
  })
})
const nodeOf = (stopId: string) => stops.value.find(stop => stop.id === stopId)?.nodeId
const isOwnStop = (nodeId: string) => contentStops.value !== null && !contentStops.value.some(stop => stop.nodeId === nodeId)

const stopElements = () => [...viewport.value?.querySelectorAll<HTMLElement>('[data-flow-stop]') ?? []]
function readStops() {
  const next = stopElements()
    .filter(element => !element.hasAttribute('data-flow-own-stop'))
    .map(element => ({ id: element.getAttribute('data-flow-stop')!, nodeId: element.getAttribute('data-flow-stop-node')! }))
  const known = contentStops.value
  // An unchanged list must not update the board, which would read it again.
  if (known && known.length === next.length && known.every((stop, index) => stop.id === next[index]!.id && stop.nodeId === next[index]!.nodeId)) return
  contentStops.value = next
}
let readPending = false
/** Called by Vue as the `ref` of every bound stop: when one is added, updated or removed. */
async function onStopChange() {
  if (readPending) return
  readPending = true
  await nextTick()
  readPending = false
  readStops()
}

const focusedStop = ref<string | null>(null)
/** The one stop in the tab order. */
const activeStop = computed(() => (
  [focusedStop.value, selected.value].find(id => id !== null && stops.value.some(stop => stop.id === id)) ?? stops.value[0]?.id
))
const activeNode = computed(() => (activeStop.value === undefined ? undefined : nodeOf(activeStop.value)))

function focusStop(id: string | undefined) {
  stopElements().find(element => element.getAttribute('data-flow-stop') === id)?.focus({ preventScroll: true })
}

function onStopKeydown(event: KeyboardEvent, id: string) {
  // Keys typed in a control inside the stop belong to it.
  if (event.target !== event.currentTarget || event.altKey || event.ctrlKey || event.metaKey) return
  const [forward, backward] = direction.value === 'rtl' ? ['ArrowLeft', 'ArrowRight'] : ['ArrowRight', 'ArrowLeft']
  const index = stops.value.findIndex(stop => stop.id === id)
  if (event.key === 'Enter' || event.key === ' ') open(id)
  else if (event.key === 'ArrowDown' || event.key === forward) focusStop(stops.value[index + 1]?.id)
  else if (event.key === 'ArrowUp' || event.key === backward) focusStop(stops.value[index - 1]?.id)
  else if (event.key === 'Home') focusStop(stops.value[0]?.id)
  else if (event.key === 'End') focusStop(stops.value.at(-1)?.id)
  else return
  event.preventDefault()
  event.stopPropagation()
}

/** One function per node for the life of the board, so a drag does not update the caller's content. */
const stopBinders = new Map<string, (id: string) => Record<string, unknown>>()
function stopOf(nodeId: string) {
  let bind = stopBinders.get(nodeId)
  if (!bind) {
    bind = id => ({
      'ref': onStopChange,
      'role': 'button',
      'class': 'liwan-flow-stop',
      'tabindex': id === activeStop.value ? 0 : -1,
      'aria-expanded': id === selected.value,
      'data-flow-stop': id,
      'data-flow-stop-node': nodeId,
      'onClick': () => open(id),
      'onKeydown': (event: KeyboardEvent) => onStopKeydown(event, id),
    })
    stopBinders.set(nodeId, bind)
  }
  return bind
}
const ownStop = (nodeId: string) => (isOwnStop(nodeId) ? { ...stopOf(nodeId)(nodeId), 'data-flow-own-stop': '' } : {})

/* Selecting. */
/** The stop (`null`: close) the reader asked for and the model has not taken (yet); `undefined` when nothing is asked. */
let asked: string | null | undefined
const panelLabel = computed(() => props.nodes.find(node => selected.value !== null && node.id === nodeOf(selected.value))?.label ?? props.label)
const focusPanel = () => panel.value?.focus({ preventScroll: true })

function open(id: string) {
  if (!hydrated.value) return
  if (selected.value === id) return focusPanel()
  asked = id
  selected.value = id
}

function close() {
  asked = null
  selected.value = null
}

// Runs before the DOM changes, while a panel being closed still holds whatever focus it had.
watch(selected, async (id, previous) => {
  const requested = asked === id
  asked = undefined
  const heldFocus = Boolean(panel.value?.contains(document.activeElement))
  await nextTick()
  revealing.value = id
  if (id !== null) {
    if (requested) focusPanel()
    return
  }
  // A close the caller made on its own never pulls focus from elsewhere on the page.
  if (requested || heldFocus) focusStop(stops.value.some(stop => stop.id === previous) ? previous! : activeStop.value)
})

/** Whether a key pressed in the panel belongs to a popup there: its open trigger, or something inside it. */
function inOpenPopup(target: HTMLElement) {
  const popup = target.closest<HTMLElement>('[aria-expanded="true"], [data-state="open"]')
  return popup !== null && Boolean(panel.value?.contains(popup))
}

function onEscape(event: KeyboardEvent) {
  // A control that used Escape itself has already prevented it, and one with an open popup is about to.
  if (event.key !== 'Escape' || event.defaultPrevented || selected.value === null || inOpenPopup(event.target as HTMLElement)) return
  event.preventDefault()
  event.stopPropagation()
  close()
}

/* Dragging: a node to a new place, or a connection from a port to a node. A drag from a node that stays in place (`still`) pans
   the board (useFlowBoardView) and is followed here only to keep its click from opening the node. */
interface Press { kind: 'node' | 'port' | 'still'; id: string; pointerId: number; x: number; y: number; origin: FlowBoardPoint; moved: boolean }
let press: Press | undefined
/** The connection being dragged: its loose end on the board and the node it would reach. */
const loose = shallowRef<{ from: string; end: FlowBoardPoint; target: string | undefined } | null>(null)
const loosePath = computed(() => {
  const from = loose.value && rects.value.get(loose.value.from)
  return from ? connectorPath(from, { ...loose.value!.end, width: 0, height: 0 }) : undefined
})
const canDrag = (node: N) => editable.value && !compact.value && !node.fixed

function endPress() {
  press = undefined
  dragged.value = null
  loose.value = null
}

function onPress() {
  // Also the second finger of a pinch, which drops what the first one was dragging.
  endPress()
  gliding.value = false
}

function startPress(event: PointerEvent, kind: Press['kind'], node: N) {
  // A port sits in its node, and its press comes first.
  if (press || !event.isPrimary || event.button !== 0) return
  press = { kind, id: node.id, pointerId: event.pointerId, x: event.clientX, y: event.clientY, origin: positions.value[node.id]!, moved: false }
}

function targetAt(from: string, point: FlowBoardPoint) {
  return props.nodes.findLast((node) => {
    const rect = rects.value.get(node.id)
    return node.target && node.id !== from && rect
      && point.x >= rect.x && point.x <= rect.x + rect.width && point.y >= rect.y && point.y <= rect.y + rect.height
  })?.id
}

function dragLoose(event: PointerEvent, from: string) {
  const box = viewport.value!.getBoundingClientRect()
  const x = event.clientX - box.left
  const y = event.clientY - box.top
  const area = freeArea()
  const visible = x >= area.x && x <= area.x + area.width && y >= 0 && y <= area.height
  const end = { x: (x - view.value.x) / view.value.scale, y: (y - view.value.y) / view.value.scale }
  loose.value = { from, end, target: visible ? targetAt(from, end) : undefined }
}

function onPointermove(event: PointerEvent) {
  if (press?.pointerId !== event.pointerId) return
  // It was released outside the board before it became a drag.
  if (event.buttons === 0) return endPress()
  const x = event.clientX - press.x
  const y = event.clientY - press.y
  if (!press.moved) {
    if (Math.hypot(x, y) < FLOW_BOARD_DRAG_THRESHOLD) return
    press.moved = true
    // Not before: a captured pointer would take the click away from the stop.
    viewport.value!.setPointerCapture(event.pointerId)
  }
  if (press.kind === 'still') return
  if (press.kind === 'port') return dragLoose(event, press.id)
  const { scale } = view.value
  dragged.value = {
    id: press.id,
    point: { x: Math.round(press.origin.x + toPhysicalX(x / scale, direction.value)), y: Math.round(press.origin.y + y / scale) },
  }
}

let swallowClick = false
function onPointerup() {
  const drop = dragged.value
  const connection = loose.value
  if (press?.moved) {
    // The browser sends the drag's click right after this event, before any timer.
    swallowClick = true
    setTimeout(() => { swallowClick = false })
  }
  endPress()
  if (drop) emit('move', drop.id, drop.point)
  else if (connection?.target) emit('connect', connection.from, connection.target)
}

function onClickCapture(event: MouseEvent) {
  if (!swallowClick) return
  swallowClick = false
  event.preventDefault()
  event.stopPropagation()
}

function onMousedown(event: MouseEvent) {
  // Pressing the board must not pull focus out of a panel the caller may keep open.
  if (selected.value !== null) event.preventDefault()
}

function onFocusin(event: FocusEvent) {
  const element = event.target as HTMLElement
  const id = element.getAttribute('data-flow-stop')
  if (id === null) return
  focusedStop.value = id
  // A pointer focuses what it already sees, and the view must not move under it.
  if (element.matches(':focus-visible')) reveal(nodeOf(id))
}

onMounted(() => {
  observer = new ResizeObserver(measure)
  for (const element of nodeElements.values()) observer.observe(element)
  readStops()
})
// The viewport comes and goes with the empty state.
watch(viewport, (element, previous) => {
  if (previous) observer?.unobserve(previous)
  if (element) observer?.observe(element)
}, { flush: 'post' })
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div role="region" :aria-label="props.label" data-slot="flow-board" class="flex min-w-0 flex-col gap-(--liwan-gap-card)">
    <slot name="toolbar" />
    <slot v-if="!props.nodes.length" name="empty" />
    <div v-else class="liwan-flow-stage rounded-card ring ring-default" @keydown="onEscape">
      <div
        ref="viewport"
        data-slot="flow-viewport"
        class="liwan-flow-viewport"
        :inert="covered"
        @pointerdown.capture="onPress"
        @pointermove="onPointermove"
        @pointerup="onPointerup"
        @pointercancel="endPress"
        @wheel.passive="gliding = false"
        @click.capture="onClickCapture"
        @mousedown="onMousedown"
        @dragstart.prevent
        @focusin="onFocusin"
      >
        <!-- Physical coordinates start at the left in both directions; each node's content takes its own direction back. -->
        <div
          dir="ltr"
          data-slot="flow-world"
          class="liwan-flow-world"
          :data-gliding="gliding || undefined"
          :style="{ '--flow-view-x': `${view.x}px`, '--flow-view-y': `${view.y}px`, '--flow-scale': view.scale }"
          @transitionend.self="gliding = false"
        >
          <svg aria-hidden="true" class="liwan-flow-connectors" fill="none">
            <path
              v-for="connection in connections"
              :key="connection.key"
              data-slot="flow-connector"
              :d="connection.path"
              :data-highlighted="connection.highlighted || undefined"
            />
            <path v-if="loosePath" data-slot="flow-loose-connector" :d="loosePath" data-highlighted stroke-dasharray="6 4" />
          </svg>
          <div v-for="connection in labels" :key="connection.key" class="liwan-flow-anchor" :style="placement(connection.start.x, connection.start.y)">
            <span data-slot="flow-edge-label" :dir="direction" class="absolute start-2 top-2 w-max rounded-inner bg-(--liwan-canvas) px-1 text-xs text-muted">{{ connection.label }}</span>
          </div>
          <template v-for="node in props.nodes" :key="node.id">
            <div
              :ref="element => keepNode(node.id, element)"
              role="group"
              :aria-label="node.label"
              data-slot="flow-node"
              class="liwan-flow-node"
              :data-node-id="node.id"
              :data-kind="node.kind"
              :data-draggable="canDrag(node) || undefined"
              :data-dragging="dragged?.id === node.id || undefined"
              :data-drop="loose?.target === node.id || undefined"
              :data-muted="node.muted || undefined"
              :data-dimmed="(props.highlighted !== null && !isHighlighted(node.id)) || undefined"
              :data-highlighted="isHighlighted(node.id) || undefined"
              :data-measuring="!sizes[node.id] || undefined"
              :style="nodePlacement(node.id)"
              @pointerdown="startPress($event, canDrag(node) ? 'node' : 'still', node)"
            >
              <SubCard :dir="direction" v-bind="ownStop(node.id)" class="liwan-flow-card">
                <slot name="node" :node="node" :selected="selected" :highlighted="isHighlighted(node.id)" :stop="stopOf(node.id)" :open="open">
                  <p class="max-w-64 text-sm wrap-anywhere">{{ node.label }}</p>
                </slot>
              </SubCard>
              <!-- For the pointer only; the panel offers the same change to the keyboard. -->
              <span
                v-if="node.port && editable"
                data-slot="flow-port"
                aria-hidden="true"
                class="liwan-flow-port"
                :title="t('app.flow.portHint')"
                @pointerdown="startPress($event, 'port', node)"
              />
            </div>
            <div v-for="connection in additionsAfter(node.id)" :key="connection.key" class="liwan-flow-plus" :style="placement(connection.middle.x, connection.middle.y)">
              <UTooltip :text="connection.addLabel">
                <UButton
                  type="button"
                  data-slot="flow-add"
                  color="neutral"
                  variant="outline"
                  size="xs"
                  square
                  icon="i-lucide-plus"
                  :aria-label="t('app.flow.addStep', { action: connection.addLabel, step: node.label })"
                  :tabindex="node.id === activeNode ? 0 : -1"
                  :disabled="!hydrated"
                  @click="emit('add', { from: connection.from, to: connection.to })"
                />
              </UTooltip>
            </div>
          </template>
        </div>
      </div>
      <div
        v-if="selected !== null"
        ref="panel"
        role="group"
        :aria-label="panelLabel"
        tabindex="-1"
        data-slot="flow-panel"
        class="absolute inset-y-0 end-0 z-10 w-full overflow-y-auto border-default bg-default p-(--liwan-card-pad) outline-none md:w-96 md:border-s"
      >
        <slot name="panel" :close="close" />
      </div>
      <SegmentedControl
        mode="actions"
        icon-only
        size="sm"
        class="absolute start-3 bottom-3"
        :label="t('app.flow.controls')"
        :items="controls"
        :inert="covered"
        @select="onControl"
      />
    </div>
    <slot name="bar" />
  </div>
</template>
