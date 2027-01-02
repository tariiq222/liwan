import { describe, expect, it } from 'vitest'
import {
  HealthcarePractitionerConflictDetailsSchema,
  HealthcarePractitionerCreateSchema,
  HealthcarePractitionerGradeCreateSchema,
  HealthcarePractitionerGradeListSchema,
  HealthcarePractitionerGradePatchSchema,
  HealthcarePractitionerGradeSchema,
  HealthcarePractitionerKindSchema,
  HealthcarePractitionerListSchema,
  HealthcarePractitionerPatchSchema,
  HealthcarePractitionerSchema,
  HealthcareSpecialtyCreateSchema,
  HealthcareSpecialtyListSchema,
  HealthcareSpecialtyPatchSchema,
  HealthcareSpecialtySchema,
} from '../..'

// The shapes the server tests (odoo-addons/liwan_healthcare/tests/test_healthcare_practitioner_lists.py and
// test_healthcare_practitioners.py) pin.
const ENTRY = { id: 1, name: 'Consultant', sequence: 10, active: true }
const LINK = { id: 2, name: 'Psychology', active: false }
const VISITOR = {
  id: 3, name: 'Senior', user: null, kind: 'physician', specialty: null, grade: null, supervisor: null,
  license_number: null, license_expires_on: null, license_expired: false, active: true,
}
const LINKED = {
  id: 4, name: 'Dr. Account', user: { id: 7, name: 'Dr. Account', user_id: 7 }, kind: 'psychologist',
  specialty: LINK, grade: LINK, supervisor: LINK,
  license_number: 'L-1', license_expires_on: '2000-01-31', license_expired: true, active: true,
}

const ITEMS = [
  ['specialty', HealthcareSpecialtySchema, ENTRY],
  ['grade', HealthcarePractitionerGradeSchema, ENTRY],
  ['visiting practitioner', HealthcarePractitionerSchema, VISITOR],
  ['practitioner with an account', HealthcarePractitionerSchema, LINKED],
] as const
const LISTS = [
  ['specialty', HealthcareSpecialtyListSchema, ENTRY],
  ['grade', HealthcarePractitionerGradeListSchema, ENTRY],
  ['practitioner', HealthcarePractitionerListSchema, LINKED],
] as const
const ENTRY_BODIES = [
  ['specialty', HealthcareSpecialtyCreateSchema, HealthcareSpecialtyPatchSchema],
  ['grade', HealthcarePractitionerGradeCreateSchema, HealthcarePractitionerGradePatchSchema],
] as const

describe('healthcare practitioner contract', () => {
  it('holds exactly the eight kinds', () => {
    expect(HealthcarePractitionerKindSchema.options).toEqual([
      'physician', 'dentist', 'psychologist', 'social_worker', 'nurse', 'therapist', 'pharmacist', 'technician',
    ])
  })

  it.each(ITEMS)('parses a %s and refuses a missing or extra field', (_, schema, item) => {
    expect(schema.parse(item)).toEqual(item)
    for (const name of Object.keys(item)) {
      const partial = Object.fromEntries(Object.entries(item).filter(([key]) => key !== name))
      expect(schema.safeParse(partial).success, name).toBe(false)
    }
    expect(schema.safeParse({ ...item, extra: 1 }).success).toBe(false)
  })

  it('refuses an extra or missing field in a link and in the account', () => {
    for (const field of ['specialty', 'grade', 'supervisor', 'user'] as const) {
      expect(HealthcarePractitionerSchema.safeParse({ ...LINKED, [field]: { ...LINKED[field], extra: 1 } }).success, field).toBe(false)
      expect(HealthcarePractitionerSchema.safeParse({ ...LINKED, [field]: { id: 1, name: 'x' } }).success, field).toBe(false)
    }
  })

  it.each(LISTS)('parses the %s list envelope and nothing else', (_, schema, item) => {
    const list = { items: [item], total: 1 }
    expect(schema.parse(list)).toEqual(list)
    for (const invalid of [{ items: [item] }, { total: 0 }, { ...list, extra: 1 }]) {
      expect(schema.safeParse(invalid).success).toBe(false)
    }
  })

  it.each(ENTRY_BODIES)('accepts the %s bodies the server accepts', (_, create, patch) => {
    expect(create.parse({ name: '  Alpha  ' })).toEqual({ name: 'Alpha' })
    expect(create.parse({ name: 'x'.repeat(80), sequence: 0 })).toEqual({ name: 'x'.repeat(80), sequence: 0 })
    expect(patch.parse({ sequence: 9999 })).toEqual({ sequence: 9999 })
    expect(create.safeParse({ sequence: 1 }).success).toBe(false)
    const invalid = [
      { name: '' }, { name: '   ' }, { name: 'x'.repeat(81) }, { name: null }, { sequence: -1 }, { sequence: 10000 },
      { sequence: 1.5 }, { sequence: null }, { active: false }, { company_id: 1 },
    ]
    for (const values of invalid) {
      expect(create.safeParse({ name: 'Changed', ...values }).success, JSON.stringify(values)).toBe(false)
      expect(patch.safeParse(values).success, JSON.stringify(values)).toBe(false)
    }
  })

  it('accepts the practitioner bodies the server accepts', () => {
    const full = {
      user_id: 7, name: null, kind: 'nurse', specialty_id: 1, grade_id: 2, supervisor_id: 3,
      license_number: 'L-1', license_expires_on: '2026-01-31',
    }
    expect(HealthcarePractitionerCreateSchema.parse(full)).toEqual(full)
    expect(HealthcarePractitionerCreateSchema.parse({ kind: 'nurse', name: ' Senior ' })).toEqual({ kind: 'nurse', name: 'Senior' })
    const cleared = {
      specialty_id: null, grade_id: null, supervisor_id: null, license_number: null, license_expires_on: null,
    }
    expect(HealthcarePractitionerPatchSchema.parse(cleared)).toEqual(cleared)
    expect(HealthcarePractitionerCreateSchema.safeParse({ name: 'New' }).success).toBe(false)
  })

  it('refuses a new practitioner with both or neither of an account and a name', () => {
    for (const values of [{ user_id: 7, name: 'Visitor' }, {}, { user_id: null }, { name: null }]) {
      expect(HealthcarePractitionerCreateSchema.safeParse({ kind: 'nurse', ...values }).success, JSON.stringify(values)).toBe(false)
    }
  })

  it('refuses an invalid practitioner field in a create and in a patch', () => {
    const invalid = [
      { name: '' }, { name: '   ' }, { name: 'x'.repeat(121) }, { kind: null }, { kind: 'surgeon' }, { user_id: 0 },
      { license_number: 'x'.repeat(65) }, { license_number: 1 }, { license_expires_on: '' },
      { license_expires_on: '2026-13-01' }, { license_expires_on: '01/02/2026' }, { specialty_id: 0 }, { grade_id: true },
      { supervisor_id: 1.5 }, { active: false }, { company_id: 1 }, { employee_id: 1 },
    ]
    for (const values of invalid) {
      expect(HealthcarePractitionerCreateSchema.safeParse({ name: 'Changed', kind: 'nurse', ...values }).success, JSON.stringify(values)).toBe(false)
      expect(HealthcarePractitionerPatchSchema.safeParse(values).success, JSON.stringify(values)).toBe(false)
    }
  })

  it('names the practitioner that already holds an account', () => {
    expect(HealthcarePractitionerConflictDetailsSchema.parse({ practitioner: LINK })).toEqual({ practitioner: LINK })
    expect(HealthcarePractitionerConflictDetailsSchema.safeParse({ practitioner: LINK, extra: 1 }).success).toBe(false)
    expect(HealthcarePractitionerConflictDetailsSchema.safeParse({}).success).toBe(false)
  })
})
