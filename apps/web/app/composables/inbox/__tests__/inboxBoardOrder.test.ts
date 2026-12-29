import { describe, expect, it } from 'vitest'
import { connectOrder, insertAfter } from '../inboxBoardOrder'

describe('the order after a connection is dragged', () => {
  it.each([
    ['a rule lands right after the rule it was dragged from', 1, 3, [1, 3, 2]],
    ['a rule also moves down', 3, 1, [2, 3, 1]],
    ['the working hours put a rule first', 'hours', 3, [3, 1, 2]],
    ['the end puts the dragged rule last', 1, 'distribution', [2, 3, 1]],
  ] as const)('%s', (_name, from, to, order) => {
    expect(connectOrder([1, 2, 3], from, to)).toEqual(order)
  })

  it.each([
    ['the rule already follows', 1, 2],
    ['the rule is already first', 'hours', 1],
    ['the rule is already last', 3, 'distribution'],
    ['a rule is dropped on itself', 2, 2],
    ['no rule is part of it', 'hours', 'distribution'],
    ['the rule is gone', 1, 9],
    ['the rule it was dragged from is gone', 9, 1],
  ] as const)('is null when %s', (_name, from, to) => {
    expect(connectOrder([1, 2, 3], from, to)).toBeNull()
  })
})

describe('the order with a new rule', () => {
  it.each([
    ['after the named rule', 1, [1, 9, 2, 3]],
    ['first without one', null, [9, 1, 2, 3]],
    ['last when the named rule is gone', 7, [1, 2, 3, 9]],
  ] as const)('puts it %s', (_name, after, order) => {
    expect(insertAfter([1, 2, 3], 9, after)).toEqual(order)
  })

  it('moves an id the list already holds instead of repeating it', () => {
    expect(insertAfter([1, 2, 9], 9, 1)).toEqual([1, 9, 2])
  })
})
