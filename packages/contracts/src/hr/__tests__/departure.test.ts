import { describe, expect, it } from 'vitest'
import { HrEmployeeDepartureSchema, HrDepartureCreateSchema, HrDeparturePatchSchema } from '..'

const departure = { employee: { id: 10, name: 'Noura' }, active: true, departure_date: null, reason: null, description: null }
describe('base employee departure', () => {
  it('returns an empty departure record and hides private notes from payroll-only readers', () => {
    expect(HrEmployeeDepartureSchema.parse(departure)).toEqual(departure)
    expect(HrEmployeeDepartureSchema.parse({ ...departure, departure_date: '2026-12-28', reason: { id: 3, name: 'Resignation' } }).description).toBeNull()
  })
  it('registers on the employee route without a plan or employee body identifier', () => {
    const body = { departure_date: '2026-12-28', departure_reason_id: 3 }
    expect(HrDepartureCreateSchema.parse(body)).toEqual(body)
    expect(HrDepartureCreateSchema.safeParse({ ...body, plan_id: 1 }).success).toBe(false)
    expect(HrDepartureCreateSchema.safeParse({ ...body, employee_id: 10 }).success).toBe(false)
  })
  it('requires a real date and reason, and a nonempty patch', () => {
    expect(HrDepartureCreateSchema.safeParse({ departure_date: 'invalid', departure_reason_id: 3 }).success).toBe(false)
    expect(HrDeparturePatchSchema.safeParse({}).success).toBe(false)
    expect(HrDeparturePatchSchema.parse({ description: '' })).toEqual({ description: '' })
  })
})
