import { describe, expect, it } from 'vitest'
import {
  FLOW_BOARD_MAX_ZOOM,
  FLOW_BOARD_MIN_ZOOM,
  FLOW_BOARD_READABLE_ZOOM,
  connectorPath,
  firstView,
  fitView,
  resolvePositions,
  revealRect,
  toPhysicalX,
  zoomAt,
} from '../flowBoard'

const ORDER = ['a', 'b', 'c']
const SIZES = Object.fromEntries(ORDER.map(id => [id, { width: 200, height: 40 }]))

describe('resolvePositions', () => {
  it('places unplaced nodes in one column', () => {
    expect(resolvePositions(ORDER, SIZES, {})).toEqual({ a: { x: 0, y: 0 }, b: { x: 0, y: 104 }, c: { x: 0, y: 208 } })
  })

  it('hangs an unplaced node under a stored predecessor', () => {
    const positions = resolvePositions(ORDER, SIZES, { b: { x: 300, y: 500 } })
    expect(positions.b).toEqual({ x: 300, y: 500 })
    expect(positions.c).toEqual({ x: 300, y: 604 })
  })

  it('ignores a stored position whose node is not drawn', () => {
    expect(Object.keys(resolvePositions(ORDER, SIZES, { gone: { x: 9000, y: 9000 } }))).toEqual(ORDER)
  })
})

describe('toPhysicalX', () => {
  it('mirrors x by direction', () => {
    expect(toPhysicalX(120, 'rtl')).toBe(-120)
    expect(toPhysicalX(120, 'ltr')).toBe(120)
    // The mirror of the axis is the axis, without a negative zero.
    expect(toPhysicalX(0, 'rtl')).toBe(0)
  })
})

describe('connectorPath', () => {
  it('runs from the middle of the lower edge to the middle of the upper edge', () => {
    expect(connectorPath({ x: 0, y: 0, width: 200, height: 40 }, { x: 300, y: 240, width: 100, height: 40 }))
      .toBe('M 100 40 C 100 140 350 140 350 240')
  })
})

describe('zoom', () => {
  it('clamps zoom', () => {
    const at = { x: 100, y: 50 }
    expect(zoomAt({ x: 0, y: 0, scale: 1 }, 100, at).scale).toBe(FLOW_BOARD_MAX_ZOOM)
    expect(zoomAt({ x: 0, y: 0, scale: 1 }, 0.001, at).scale).toBe(FLOW_BOARD_MIN_ZOOM)
    expect([FLOW_BOARD_MIN_ZOOM, FLOW_BOARD_MAX_ZOOM]).toEqual([0.4, 1.6])

    expect(fitView([{ x: 0, y: 0, width: 10, height: 10 }], { width: 1000, height: 1000 }, 0).scale).toBe(1)
    expect(fitView([{ x: 0, y: 0, width: 90_000, height: 10 }], { width: 1000, height: 1000 }, 0).scale).toBe(FLOW_BOARD_MIN_ZOOM)
  })

  it('keeps the point under the pointer still', () => {
    const at = { x: 100, y: 50 }
    const before = { x: 20, y: 10, scale: 1 }
    const after = zoomAt(before, 1.5, at)
    expect((at.x - after.x) / after.scale).toBeCloseTo((at.x - before.x) / before.scale)
    expect((at.y - after.y) / after.scale).toBeCloseTo((at.y - before.y) / before.scale)
  })
})

describe('fitView', () => {
  it('frames only the given rects, centred in the width the panel leaves', () => {
    const rects = [{ x: -100, y: 200, width: 200, height: 40 }, { x: 300, y: 500, width: 200, height: 100 }]
    const view = fitView(rects, { width: 1000, height: 2000 }, 300)
    expect(view.scale).toBe(1)
    // The rects span -100..500, so their middle (200) lands on the middle of the free 700px.
    expect(view.x + 200 * view.scale).toBe(350)
    expect(view.y + 200 * view.scale).toBeGreaterThan(0)
    expect(view.y + 600 * view.scale).toBeLessThan(2000)
  })
})

describe('firstView', () => {
  const step = (x: number, y: number) => ({ x, y, width: 200, height: 40 })

  it('fits the width and lets the height run on, from the top', () => {
    const tall = firstView([step(-100, 200), step(-100, 9000)], 1000, 300)
    expect(tall).toEqual({ x: 350, y: 32 - 200, scale: 1 })
    const wide = firstView([step(0, 0), step(900, 500)], 1000, 0)
    expect(wide.scale).toBeCloseTo((1000 - 64) / 1100)
    expect(wide.x + 550 * wide.scale).toBeCloseTo(500)
  })

  it('never shrinks below a readable scale, and then centres the topmost node', () => {
    expect(FLOW_BOARD_READABLE_ZOOM).toBe(0.75)
    const view = firstView([step(9000, 800), step(400, 100)], 1000, 0)
    expect(view.scale).toBe(0.75)
    expect(view.x + 500 * 0.75).toBe(500)
    expect(view.y + 100 * 0.75).toBe(32)
  })
})

describe('revealRect', () => {
  const area = { x: 0, y: 0, width: 600, height: 400 }
  const view = { x: 0, y: 0, scale: 1 }

  it('leaves a rect that is already in the area where it is', () => {
    expect(revealRect(view, { x: 100, y: 100, width: 200, height: 40 }, area)).toEqual(view)
  })

  it('pans the least that brings a rect inside, and shows the top of one that is taller than the area', () => {
    const below = revealRect(view, { x: 100, y: 900, width: 200, height: 40 }, area)
    expect(below.x).toBe(0)
    expect(below.y + 940).toBeLessThan(400)
    expect(below.y + 900).toBeGreaterThan(0)
    expect(revealRect(view, { x: 100, y: 900, width: 200, height: 4000 }, area).y + 900).toBeLessThan(100)
  })
})
