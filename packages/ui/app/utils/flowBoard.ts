/*
 * The geometry of SharedFlowBoard, without a DOM. Two coordinate systems meet here:
 * - logical points (`FlowBoardPoint` of a node): `x` is the offset of the node's centre from the board axis, positive
 *   toward the inline end, `y` is its upper edge. They are what a caller stores, so both directions share them.
 * - physical rects and views: `x` grows to the right, as the screen does. A view maps the board to its viewport:
 *   `screen = view + board * scale`.
 */
export interface FlowBoardPoint { x: number; y: number }
export interface FlowBoardSize { width: number; height: number }
/** `x` and `y` are the upper corner on the left. */
export interface FlowBoardRect extends FlowBoardPoint, FlowBoardSize {}
export interface FlowBoardView extends FlowBoardPoint { scale: number }

export interface FlowBoardNode {
  id: string
  /** The caller's own type of node, exposed as `data-kind`; the board gives it no meaning. */
  kind: string
  /** The accessible name of the node and of its panel, and its content when there is no `node` slot. */
  label: string
  /** It cannot be dragged. */
  fixed?: boolean
  /** Drawn quieter than the others. */
  muted?: boolean
  /** Has a lower port to drag a connection from. */
  port?: boolean
  /** Accepts a connection dragged from a port. */
  target?: boolean
}

export interface FlowBoardEdge {
  from: string
  to: string
  label?: string
  /** Offers "add a step here" on the connection, with this text. */
  addLabel?: string
}

export const FLOW_BOARD_GAP = 64
/** How far a pointer travels before a press is a drag. */
export const FLOW_BOARD_DRAG_THRESHOLD = 4
export const FLOW_BOARD_MIN_ZOOM = 0.4
export const FLOW_BOARD_MAX_ZOOM = 1.6
/** The smallest zoom whose text is still read without zooming in. */
export const FLOW_BOARD_READABLE_ZOOM = 0.75
/** The air between the board's edge and what it frames or reveals. */
const FLOW_BOARD_PADDING = 32
/** The shortest pull of a connector away from its node, so that close or reversed nodes still get a curve. */
const FLOW_BOARD_MIN_PULL = 40

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value))

/** Every drawn node's point: the stored one, or under its predecessor in `order`, centred on it. */
export function resolvePositions(
  order: readonly string[],
  sizes: Readonly<Record<string, FlowBoardSize>>,
  stored: Readonly<Record<string, FlowBoardPoint>>,
  gap = FLOW_BOARD_GAP,
): Record<string, FlowBoardPoint> {
  const positions: Record<string, FlowBoardPoint> = {}
  let next: FlowBoardPoint = { x: 0, y: 0 }
  for (const id of order) {
    const point = stored[id] ?? next
    positions[id] = point
    next = { x: point.x, y: point.y + (sizes[id]?.height ?? 0) + gap }
  }
  return positions
}

/** Mirrors a logical x for the reading direction. Its own inverse, so it also turns a physical distance into a logical one. */
export function toPhysicalX(x: number, direction: 'rtl' | 'ltr'): number {
  return direction === 'rtl' ? 0 - x : x
}

/** The curve from the middle of the lower edge of `from` to the middle of the upper edge of `to`. */
export function connectorPath(from: FlowBoardRect, to: FlowBoardRect): string {
  const start = { x: from.x + from.width / 2, y: from.y + from.height }
  const end = { x: to.x + to.width / 2, y: to.y }
  const pull = Math.max(FLOW_BOARD_MIN_PULL, Math.abs(end.y - start.y) / 2)
  return `M ${start.x} ${start.y} C ${start.x} ${start.y + pull} ${end.x} ${end.y - pull} ${end.x} ${end.y}`
}

/**
 * The view that shows all of `rects`, from the top, centred in the width the panel leaves (counted from the left; the
 * caller shifts it for a panel on that side). It never enlarges, and it stops at the smallest zoom.
 */
export function fitView(rects: readonly FlowBoardRect[], viewport: FlowBoardSize, panelWidth: number): FlowBoardView {
  const left = Math.min(...rects.map(rect => rect.x))
  const top = Math.min(...rects.map(rect => rect.y))
  const width = Math.max(...rects.map(rect => rect.x + rect.width)) - left
  const height = Math.max(...rects.map(rect => rect.y + rect.height)) - top
  const freeWidth = viewport.width - panelWidth
  const scale = clamp(
    Math.min((freeWidth - 2 * FLOW_BOARD_PADDING) / width, (viewport.height - 2 * FLOW_BOARD_PADDING) / height),
    FLOW_BOARD_MIN_ZOOM,
    1,
  )
  return { x: freeWidth / 2 - (left + width / 2) * scale, y: FLOW_BOARD_PADDING - top * scale, scale }
}

/**
 * The view a board opens with: `rects` in their full width from the top, however far down they run. When that would make
 * the text too small to read, it stays readable and centres the topmost rect.
 */
export function firstView(rects: readonly FlowBoardRect[], viewportWidth: number, panelWidth: number): FlowBoardView {
  const whole = fitView(rects, { width: viewportWidth, height: Number.POSITIVE_INFINITY }, panelWidth)
  if (whole.scale >= FLOW_BOARD_READABLE_ZOOM) return whole
  const top = rects.reduce((highest, rect) => (rect.y < highest.y ? rect : highest))
  const scale = FLOW_BOARD_READABLE_ZOOM
  return { x: (viewportWidth - panelWidth) / 2 - (top.x + top.width / 2) * scale, y: FLOW_BOARD_PADDING - top.y * scale, scale }
}

/** Zooms by `factor` within the allowed range and keeps the board point under `at` (a viewport point) where it is. */
export function zoomAt(view: FlowBoardView, factor: number, at: FlowBoardPoint): FlowBoardView {
  const scale = clamp(view.scale * factor, FLOW_BOARD_MIN_ZOOM, FLOW_BOARD_MAX_ZOOM)
  const ratio = scale / view.scale
  return { x: at.x - (at.x - view.x) * ratio, y: at.y - (at.y - view.y) * ratio, scale }
}

/** The pan that brings the span inside `[from, to]`; one that does not fit shows its beginning. */
function revealShift(start: number, length: number, from: number, to: number): number {
  if (start < from || length > to - from) return from - start
  return Math.min(0, to - start - length)
}

/** Pans the least that brings `rect` into `area`, a rect of the viewport. */
export function revealRect(view: FlowBoardView, rect: FlowBoardRect, area: FlowBoardRect): FlowBoardView {
  const x = revealShift(view.x + rect.x * view.scale, rect.width * view.scale, area.x + FLOW_BOARD_PADDING, area.x + area.width - FLOW_BOARD_PADDING)
  const y = revealShift(view.y + rect.y * view.scale, rect.height * view.scale, area.y + FLOW_BOARD_PADDING, area.y + area.height - FLOW_BOARD_PADDING)
  return { ...view, x: view.x + x, y: view.y + y }
}
