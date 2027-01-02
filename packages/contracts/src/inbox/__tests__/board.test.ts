import { describe, expect, it } from 'vitest'
import { InboxBoardLayoutPatchSchema, InboxBoardLayoutSchema, InboxBoardNodeSchema } from '../index'

const FIXED = { key: 'hours', rule_id: null, x: 0, y: 0 }
const RULE = { key: null, rule_id: 12, x: -5, y: 9 }

describe('inbox board layout', () => {
  it('accepts a fixed node and a rule group', () => {
    expect(InboxBoardNodeSchema.parse(FIXED)).toEqual(FIXED)
    expect(InboxBoardNodeSchema.parse(RULE)).toEqual(RULE)
    expect(InboxBoardNodeSchema.safeParse({ ...FIXED, x: 20000, y: -20000 }).success).toBe(true)
  })

  it.each([
    ['both owners', { ...FIXED, rule_id: 12 }],
    ['no owner', { ...FIXED, key: null }],
    ['a key outside the pattern', { ...FIXED, key: 'Rule-1' }],
    ['a key of 33 characters', { ...FIXED, key: 'a'.repeat(33) }],
    ['a point beyond the board', { ...FIXED, x: 20001 }],
    ['a fractional point', { ...FIXED, y: 0.5 }],
    ['an extra field', { ...FIXED, id: 1 }],
  ])('refuses %s', (_name, node) => {
    expect(InboxBoardNodeSchema.safeParse(node).success).toBe(false)
  })

  it('reads the layout as a list', () => {
    expect(InboxBoardLayoutSchema.safeParse({ items: [], total: 0 }).success).toBe(true)
    expect(InboxBoardLayoutSchema.safeParse({ items: [FIXED, RULE], total: 2 }).success).toBe(true)
  })

  it('moves 1 to 100 nodes at once', () => {
    const nodes = (count: number) => ({ nodes: Array.from({ length: count }, (_, i) => ({ ...RULE, rule_id: i + 1 })) })
    expect(InboxBoardLayoutPatchSchema.safeParse(nodes(100)).success).toBe(true)
    expect(InboxBoardLayoutPatchSchema.safeParse(nodes(0)).success).toBe(false)
    expect(InboxBoardLayoutPatchSchema.safeParse(nodes(101)).success).toBe(false)
  })
})
