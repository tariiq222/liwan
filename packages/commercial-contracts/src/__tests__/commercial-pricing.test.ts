import { describe, expect, it } from 'vitest'
import { addCadence, daysBetween, periodBounds, remainingDays, prorateMinor, riyadhDate, lastServiceDay, CommercialError } from '../commercial/index.js'

describe('commercial calendar and pricing math', () => {
  it('prorates half-up with exact rational math', () => {
    expect(prorateMinor({ cycleMinor: 50000, remainingDays: 15, cycleDays: 31 })).toBe(24194)
    expect(prorateMinor({ cycleMinor: 0, remainingDays: 15, cycleDays: 31 })).toBe(0)
    expect(prorateMinor({ cycleMinor: 1, remainingDays: 1, cycleDays: 2 })).toBe(1)
    expect(prorateMinor({ cycleMinor: 100, remainingDays: 31, cycleDays: 31 })).toBe(100)
    expect(() => prorateMinor({ cycleMinor: 50000, remainingDays: 32, cycleDays: 31 })).toThrow('invalid_billing_period')
    expect(() => prorateMinor({ cycleMinor: 50000, remainingDays: -1, cycleDays: 31 })).toThrow('invalid_billing_period')
    expect(() => prorateMinor({ cycleMinor: 50000, remainingDays: 1, cycleDays: 0 })).toThrow('invalid_billing_period')
    expect(() => prorateMinor({ cycleMinor: -5, remainingDays: 1, cycleDays: 31 })).toThrow('invalid_billing_period')
    expect(() => prorateMinor({ cycleMinor: 1.5, remainingDays: 1, cycleDays: 31 })).toThrow('invalid_billing_period')
    expect(() => prorateMinor({ cycleMinor: Number.MAX_SAFE_INTEGER + 2, remainingDays: 1, cycleDays: 31 })).toThrow(CommercialError)
  })
  it('counts the activation day and not the renewal day', () => {
    expect(remainingDays('2027-10-17', '2027-11-01')).toBe(15)
    expect(daysBetween('2027-10-01', '2027-11-01')).toBe(31)
    expect(remainingDays('2027-10-01', '2027-11-01')).toBe(31)
  })
  it('handles leap-year cycles', () => {
    expect(daysBetween('2028-02-01', '2028-03-01')).toBe(29)
    expect(prorateMinor({ cycleMinor: 29000, remainingDays: remainingDays('2028-02-15', '2028-03-01'), cycleDays: 29 })).toBe(15000)
    expect(daysBetween('2027-03-01', '2028-03-01')).toBe(366)
    expect(daysBetween('2026-03-01', '2027-03-01')).toBe(365)
    expect(daysBetween('2028-01-01', '2029-01-01')).toBe(366)
  })
  it('clamps month ends while preserving the anchor day', () => {
    const m = { unit: 'month', count: 1 } as const
    expect(addCadence('2028-01-31', m, 1)).toBe('2028-02-29')
    expect(addCadence('2028-01-31', m, 2)).toBe('2028-03-31')
    expect(addCadence('2027-01-31', m, 1)).toBe('2027-02-28')
    expect(periodBounds('2028-01-31', m, '2028-02-29')).toEqual({ start: '2028-02-29', end: '2028-03-31' })
    expect(periodBounds('2028-01-31', m, '2028-02-28')).toEqual({ start: '2028-01-31', end: '2028-02-29' })
    expect(periodBounds('2028-02-29', { unit: 'year', count: 1 }, '2029-03-01')).toEqual({ start: '2029-02-28', end: '2030-02-28' })
    expect(addCadence('2028-02-29', { unit: 'year', count: 1 }, 4)).toBe('2032-02-29')
    expect(() => periodBounds('2028-03-01', m, '2028-02-01')).toThrow('invalid_billing_period')
    expect(() => addCadence('2028-13-40', m, 1)).toThrow('invalid_billing_period')
  })
  it('names the last day of service: the day before an end at midnight or a day it ends on, and the same day for an end later in it', () => {
    for (const end of ['2027-05-10T21:00:00Z', '2027-05-11', new Date('2027-05-11T00:00:00+03:00'), '2027-05-10T09:00:00Z']) expect(lastServiceDay(end)).toBe('2027-05-10')
    expect(lastServiceDay('2027-01-01')).toBe('2026-12-31'); expect(lastServiceDay('2028-03-01')).toBe('2028-02-29')
  })
  it('maps instants to the Asia/Riyadh calendar day', () => {
    expect(riyadhDate('2027-10-16T21:00:00Z')).toBe('2027-10-17')
    expect(riyadhDate('2027-10-16T20:59:59Z')).toBe('2027-10-16')
  })
})
