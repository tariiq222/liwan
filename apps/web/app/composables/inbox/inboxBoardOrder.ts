/*
 * The order of the rules after a change on the board. Both functions work on every rule of the company, the ones the
 * channel picker hides included, because the reorder route takes the whole list.
 */

/**
 * The order after dragging a connection from `from` to `to`: the rule `to` comes right after the rule `from`, or first when
 * it is dragged from the working hours; a rule dragged to the step after the rules comes last. Null when nothing changes.
 */
export function connectOrder(ids: readonly number[], from: number | 'hours', to: number | 'distribution'): number[] | null {
  if (from === to || [from, to].some(end => typeof end === 'number' && !ids.includes(end))) return null
  let next: number[]
  if (typeof to === 'number') next = insertAfter(ids, to, from === 'hours' ? null : from)
  else if (from !== 'hours') next = insertAfter(ids, from, ids.at(-1)!)
  else return null
  return next.every((id, index) => id === ids[index]) ? null : next
}

/** The order with `id` right after `after`, first when it is null or gone. */
export function insertAfter(ids: readonly number[], id: number, after: number | null): number[] {
  if (id === after) return [...ids]
  const next = ids.filter(other => other !== id)
  next.splice(after === null ? 0 : next.indexOf(after) + 1, 0, id)
  return next
}

/**
 * The order after moving the drawn rule `id` one step up (-1) or down (1) past its neighbour in `drawn`; null when it has
 * none on that side. The rules that are not drawn keep their order.
 */
export function stepOrder(ids: readonly number[], drawn: readonly number[], id: number, step: -1 | 1): number[] | null {
  const neighbour = drawn[drawn.indexOf(id) + step]
  if (neighbour === undefined) return null
  return insertAfter(ids, id, step === 1 ? neighbour : ids[ids.indexOf(neighbour) - 1] ?? null)
}
