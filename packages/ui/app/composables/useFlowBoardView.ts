import { useEventListener } from '@vueuse/core'
import { ref, type Ref } from 'vue'
import { fitView, zoomAt, type FlowBoardPoint, type FlowBoardRect, type FlowBoardView } from '../utils/flowBoard'

/** What `fit` frames, read when it runs. */
export interface FlowBoardContent {
  /** The drawn nodes, in physical board coordinates. */
  rects: readonly FlowBoardRect[]
  /** The width a docked panel covers at the inline end of the viewport. */
  panelWidth: number
  direction: 'rtl' | 'ltr'
  /** Frames the width alone and lets the height run on: a phone's column stays readable. */
  widthOnly: boolean
}

/** Presses that start here belong to a node or a control, never to the background. */
const NOT_BACKGROUND = '[data-node-id], button'
/** `WheelEvent.deltaMode` of a wheel that reports lines, and the pixels one line stands for. */
const DELTA_LINE = 1
const LINE_PIXELS = 16
/** A mouse notch reports far more than a trackpad pinch; past this a single event would jump. */
const MAX_WHEEL_ZOOM_STEP = 50
const WHEEL_ZOOM_SPEED = 0.01

/**
 * The view of a flow board: a drag on the background and the wheel pan, ctrl or meta with the wheel (which is also what a
 * trackpad pinch sends) and two pointers zoom. A press on a node or a control is left to the board.
 */
export function useFlowBoardView(viewport: Readonly<Ref<HTMLElement | null>>, content: () => FlowBoardContent) {
  const view = ref<FlowBoardView>({ x: 0, y: 0, scale: 1 })
  /** The last place of every pressed pointer, in viewport coordinates. */
  const pointers = new Map<number, FlowBoardPoint>()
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
    pointers.set(event.pointerId, toViewport(event))
    panning = pointers.size === 1 && !(event.target as HTMLElement).closest(NOT_BACKGROUND)
    // Until the press is known to be a gesture, the pointer stays with its target, which still needs its click.
    if (panning || pointers.size > 1) for (const id of pointers.keys()) viewport.value!.setPointerCapture(id)
  })

  useEventListener(viewport, 'pointermove', (event: PointerEvent) => {
    const before = pointers.get(event.pointerId)
    if (!before) return
    const now = toViewport(event)
    pointers.set(event.pointerId, now)
    if (panning) pan(now.x - before.x, now.y - before.y)
    else if (pointers.size === 2) {
      const other = [...pointers].find(([id]) => id !== event.pointerId)![1]
      const distance = (point: FlowBoardPoint) => Math.hypot(point.x - other.x, point.y - other.y)
      pan((now.x - before.x) / 2, (now.y - before.y) / 2)
      if (distance(before) > 0) view.value = zoomAt(view.value, distance(now) / distance(before), { x: (now.x + other.x) / 2, y: (now.y + other.y) / 2 })
    }
  })

  useEventListener(viewport, ['pointerup', 'pointercancel'], (event: PointerEvent) => {
    pointers.delete(event.pointerId)
    panning = false
  })

  function zoomBy(factor: number) {
    if (!viewport.value) return
    view.value = zoomAt(view.value, factor, { x: viewport.value.clientWidth / 2, y: viewport.value.clientHeight / 2 })
  }

  function fit() {
    const { rects, panelWidth, direction, widthOnly } = content()
    if (!viewport.value || !rects.length) return
    const size = { width: viewport.value.clientWidth, height: widthOnly ? Number.POSITIVE_INFINITY : viewport.value.clientHeight }
    const framed = fitView(rects, size, panelWidth)
    // The panel is docked at the inline end, which is the left side of a right-to-left board.
    view.value = direction === 'rtl' ? { ...framed, x: framed.x + panelWidth } : framed
  }

  return { view, fit, zoomBy }
}
