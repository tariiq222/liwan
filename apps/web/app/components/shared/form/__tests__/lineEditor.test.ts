import { describe, expect, it } from 'vitest'
import { lineAmount, moveLine, parseDecimal, roundToCents } from '../lineEditor'

describe('parseDecimal', () => {
  it('reads a typed number and treats blank as not a number', () => {
    expect(parseDecimal('12.5')).toBe(12.5)
    expect(parseDecimal(' 3 ')).toBe(3)
    expect(parseDecimal('')).toBeNaN()
    expect(parseDecimal('   ')).toBeNaN()
    expect(parseDecimal('abc')).toBeNaN()
  })
})

describe('lineAmount', () => {
  it('multiplies quantity by price and takes the discount off', () => {
    expect(lineAmount({ quantity: '2', priceUnit: '150', discount: '10' })).toBeCloseTo(270)
    expect(lineAmount({ quantity: '3', priceUnit: '10', discount: '0' })).toBe(30)
  })

  it('is zero while any number is blank or invalid', () => {
    expect(lineAmount({ quantity: '', priceUnit: '150', discount: '0' })).toBe(0)
    expect(lineAmount({ quantity: '1', priceUnit: undefined, discount: '0' })).toBe(0)
    expect(lineAmount({ quantity: '1', priceUnit: '5', discount: 'x' })).toBe(0)
  })
})

describe('roundToCents', () => {
  it('rounds half up to two decimals', () => {
    expect(roundToCents(1.005 + 0.0001)).toBe(1.01)
    expect(roundToCents(270)).toBe(270)
  })
})

describe('moveLine', () => {
  const lines = ['a', 'b', 'c']
  it('moves one line by delta places', () => {
    expect(moveLine(lines, 2, -1)).toEqual(['a', 'c', 'b'])
    expect(moveLine(lines, 0, 1)).toEqual(['b', 'a', 'c'])
  })

  it('changes nothing past either end or for a bad index', () => {
    expect(moveLine(lines, 0, -1)).toBe(lines)
    expect(moveLine(lines, 2, 1)).toBe(lines)
    expect(moveLine(lines, 5, -1)).toBe(lines)
  })
})
