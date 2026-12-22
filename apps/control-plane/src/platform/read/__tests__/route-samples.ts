import { randomUUID } from 'node:crypto'
import { expect } from 'vitest'
import type { PlatformRoute } from '../../routes.js'

export const SAMPLE_ID = randomUUID()
// The first one a route's input schema accepts: no input, a page, or the demo source filter.
const CANDIDATE_INPUTS: Record<string, unknown>[] = [{}, { page: 1 }, { source: 'legacy' }]

/** A concrete path for the route: the capture group of its pattern is replaced by a sample uuid. */
export function pathOf(route: PlatformRoute): string {
  const path = route.pattern.source.replace(/^\^/, '').replace(/\$$/, '').replaceAll('\\/', '/').replace(/\(.+?\)\{?\d*\}?(?=\/|$)/, SAMPLE_ID)
  expect(route.pattern.exec(path), `${route.name}: path ${path} must match its own pattern`).not.toBeNull()
  return path
}

export function inputOf(route: PlatformRoute): Record<string, unknown> {
  const input = CANDIDATE_INPUTS.find(candidate => route.input.safeParse(candidate).success)
  expect(input, `${route.name}: no sample input is accepted`).toBeDefined()
  return input!
}
