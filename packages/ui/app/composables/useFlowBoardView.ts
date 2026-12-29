import { useEventListener } from '@vueuse/core'
import { ref, type Ref } from 'vue'
import { FLOW_BOARD_DRAG_THRESHOLD, firstView, fitView, zoomAt, type FlowBoardPoint, type FlowBoardRect, type FlowBoardSize, type FlowBoardView } from '../utils/flowBoard'

/** What `start` and `fit` frame, read when they run. */
export interface FlowBoardContent {
  /** The drawn nodes, in physical board coordinates. */
  rects: readonly FlowBoardRect[]
  /** The width a docked panel covers at the inline end of the viewport. */
  panelWidth: number
  direction: 'rtl' | 'ltr'
  /** Frames the width alone and lets the height run on: a phone's column stays readable. */
  widthOnly: boolean
}

/** Presses that start here drag a node or a connection, or work a control; every other one may pan. */
const NOT_PANNING = '[data-draggable], [data-slot="flow-port"], button'
/** `WheelEvent.deltaMode` of a wheel that reports lines, and the pixels one line stands for. */
const DELTA_LINE = 1
const LINE_PIXELS = 16
/** A mouse notch reports far more than a trackpad pinch; past this a single event would jump. */
const MAX_WHEEL_ZOOM_STEP = 50
const WHEEL_ZOOM_SPEED = 0.01

/**
 * The view of a flow board: the wheel pans, and so does a drag from the background or from a node that stays in place (on a
 * phone the nodes cover most of the board). Ctrl or meta with the wheel, which is also what a trackpad pinch sends, and two
 * pointers zoom.
 */
export function useFlowBoardView(viewport: Readonly<Ref<HTMLElement | null>>, content: () => FlowBoardContent) {
  const view = ref<FlowBoardView>({ x: 0, y: 0, scale: 1 })
  /** The last place of every pressed pointer, in viewport coordinates. */
  const pointers = new Map<number, FlowBoardPoint>()
  /** Where a press that may pan began; the pan itself starts past the drag threshold. */
  let panOrigin: FlowBoardPoint | undefined
  let panning = false

  function toViewport(event: MouseEvent): FlowBoardPoint {
    const box = viewport.value!.getBoundingClientRect()
    return { x: event.clientX - box.left, y: event.clientY - box.top }
  }

  function pan(x: number, y: number) {
    view.value = { ...view.value, x: view.value.x + x, y: view.value.y + y }
  }

  useEventListener(viewport, 'wheel', (event: WheelEvent) => {
    event.preventDefault()
    const unit = event.deltaMode === DELTA_LINE ? LINE_PIXELS : 1
    if (event.ctrlKey || event.metaKey) {
      const step = Math.max(-MAX_WHEEL_ZOOM_STEP, Math.min(MAX_WHEEL_ZOOM_STEP, event.deltaY * unit))
      view.value = zoomAt(view.value, 2 ** (-step * WHEEL_ZOOM_SPEED), toViewport(event))
    }
    else pan(-event.deltaX * unit, -event.deltaY * unit)
  }, { passive: false })

  useEventListener(viewport, 'pointerdown', (event: PointerEvent) => {
    if (event.button !== 0) return
    // A first finger starts afresh, whatever became of an earlier one that was released out of sight.
    if (event.isPrimary) pointers.clear()
    const at = toViewport(event)
    pointers.set(event.pointerId, at)
    panning = false
    panOrigin = pointers.size === 1 && !(event.target as HTMLElement).closest(NOT_PANNING) ? at : undefined
    // Until one pointer is known to be a gesture, it stays with its target, which still needs its click.
    if (pointers.size > 1) for (const id of pointers.keys()) viewport.value!.setPointerCapture(id)
  })

  useEventListener(viewport, 'pointermove', (event: PointerEvent) => {
    const before = pointers.get(event.pointerId)
    if (!before) return
    // It was released outside the board before it became a gesture.
    if (event.buttons === 0) return release(event)
    const now = toViewport(event)
    pointers.set(event.pointerId, now)
    if (panning) pan(now.x - before.x, now.y - before.y)
    else if (panOrigin) {
      if (Math.hypot(now.x - panOrigin.x, now.y - panOrigin.y) < FLOW_BOARD_DRAG_THRESHOLD) return
      panning = true
      viewport.value!.setPointerCapture(event.pointerId)
      pan(now.x - panOrigin.x, now.y - panOrigin.y)
    }
    else if (pointers.size === 2) {
      const other = [...pointers].find(([id]) => id !== event.pointerId)![1]
      const distance = (point: FlowBoardPoint) => Math.hypot(point.x - other.x, point.y - other.y)
      pan((now.x - before.x) / 2, (now.y - before.y) / 2)
      if (distance(before) > 0) view.value = zoomAt(view.value, distance(now) / distance(before), { x: (now.x + other.x) / 2, y: (now.y + other.y) / 2 })
    }
  })

  function release(event: PointerEvent) {
    pointers.delete(event.pointerId)
    panOrigin = undefined
    panning = false
  }
  useEventListener(viewport, ['pointerup', 'pointercancel'], release)

  function zoomBy(factor: number) {
    if (!viewport.value) return
    view.value = zoomAt(view.value, factor, { x: viewport.value.clientWidth / 2, y: viewport.value.clientHeight / 2 })
  }

  function frame(framed: (content: FlowBoardContent, size: FlowBoardSize) => FlowBoardView) {
    const shown = content()
    if (!viewport.value || !shown.rects.length) return
    const next = framed(shown, { width: viewport.value.clientWidth, height: viewport.value.clientHeight })
    // The panel is docked at the inline end, which is the left side of a right-to-left board.
    view.value = shown.direction === 'rtl' ? { ...next, x: next.x + shown.panelWidth } : next
  }
  /** The first view: readable, from the top. */
  const start = () => frame(({ rects, panelWidth }, { width }) => firstView(rects, width, panelWidth))
  /** Everything at once. */
  const fit = () => frame(({ rects, panelWidth, widthOnly }, { width, height }) => fitView(rects, { width, height: widthOnly ? Number.POSITIVE_INFINITY : height }, panelWidth))

  return { view, start, fit, zoomBy }
}
