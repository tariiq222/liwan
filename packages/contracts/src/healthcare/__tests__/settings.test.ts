import { describe, expect, it } from 'vitest'
import { HEALTHCARE_FILE_NUMBER_PREFIX_PATTERN, HealthcareSettingsPatchSchema, HealthcareSettingsSchema } from '../..'

const DEFAULTS = {
  patient_sharing: 'establishment',
  file_number_prefix: 'P',
  identity_required: 'optional',
  record_visibility: 'care_team',
  break_glass: true,
  confidential_presence: 'hidden',
  walk_in_encounters: true,
  finish_requires_signed_note: true,
  finish_requires_diagnosis: false,
  unsigned_note_reminder_hours: 24,
  visiting_note_policy: 'supervisor_signature',
  expired_license_policy: 'warn',
  prescription_valid_days: 30,
  clinical_retention_years: 10,
}
// The body `GET /api/v1/healthcare/settings` answers for a company that never saved its settings; the server test
// (odoo-addons/liwan_healthcare/tests/test_healthcare_settings.py) pins the same one.
const DEFAULT_BODY = {
  values: DEFAULTS,
  defaults: DEFAULTS,
  options: {
    patient_sharing: ['establishment', 'branch'],
    identity_required: ['required', 'optional'],
    record_visibility: ['care_team', 'specialty', 'company'],
    confidential_presence: ['hidden', 'shown'],
    visiting_note_policy: ['supervisor_signature', 'account_required'],
    expired_license_policy: ['warn', 'blocked'],
    unsigned_note_reminder_hours: { min: 0, max: 720 },
    prescription_valid_days: { min: 1, max: 365 },
    clinical_retention_years: { min: 1, max: 50 },
    file_number_prefix: { pattern: '[A-Z0-9]{1,10}', max_length: 10 },
  },
  revision: 0,
}

const INVALID: [string, unknown][] = [
  ['patient_sharing', 'other'],
  ['file_number_prefix', ''],
  ['file_number_prefix', 'p'],
  ['file_number_prefix', 'ABCDEFGHIJK'],
  ['file_number_prefix', 'P 1'],
  ['file_number_prefix', 'م'],
  ['file_number_prefix', 'É'],
  ['identity_required', true],
  ['record_visibility', 'clinic'],
  ['break_glass', 'yes'],
  ['confidential_presence', 'other'],
  ['unsigned_note_reminder_hours', -1],
  ['unsigned_note_reminder_hours', 721],
  ['visiting_note_policy', 'other'],
  ['expired_license_policy', 'other'],
  ['prescription_valid_days', 0],
  ['prescription_valid_days', 366],
  ['clinical_retention_years', 0],
  ['clinical_retention_years', 51],
  ['clinical_retention_years', 10.5],
  ['unknown', 1],
]

describe('healthcare settings contract', () => {
  it('parses the server body with the stated defaults', () => {
    expect(HealthcareSettingsSchema.parse(DEFAULT_BODY)).toEqual(DEFAULT_BODY)
  })

  it('names the same options and bounds as the server', () => {
    const { shape } = HealthcareSettingsSchema.shape.values
    for (const [name, options] of Object.entries(DEFAULT_BODY.options)) {
      const field = shape[name as keyof typeof shape]
      if (Array.isArray(options)) {
        expect('options' in field && field.options, name).toEqual(options)
      } else if ('min' in options) {
        expect([field.safeParse(options.min).success, field.safeParse(options.min - 1).success], name).toEqual([true, false])
        expect([field.safeParse(options.max).success, field.safeParse(options.max + 1).success], name).toEqual([true, false])
      } else {
        expect(HEALTHCARE_FILE_NUMBER_PREFIX_PATTERN.source, name).toBe(`^${options.pattern}$`)
        expect([1, options.max_length, options.max_length + 1].map(length => field.safeParse('A'.repeat(length)).success), name)
          .toEqual([true, true, false])
      }
    }
  })

  it.each(Object.keys(DEFAULTS))('refuses a body without %s', (name) => {
    const values = Object.fromEntries(Object.entries(DEFAULTS).filter(([key]) => key !== name))
    expect(HealthcareSettingsSchema.safeParse({ ...DEFAULT_BODY, values }).success).toBe(false)
  })

  it('refuses an extra key at every level', () => {
    expect(HealthcareSettingsSchema.safeParse({ ...DEFAULT_BODY, extra: 1 }).success).toBe(false)
    expect(HealthcareSettingsSchema.safeParse({ ...DEFAULT_BODY, options: { ...DEFAULT_BODY.options, extra: [] } }).success).toBe(false)
  })

  it.each(INVALID)('refuses %s = %j in the body and in a patch', (name, value) => {
    expect(HealthcareSettingsSchema.safeParse({ ...DEFAULT_BODY, values: { ...DEFAULTS, [name]: value } }).success).toBe(false)
    expect(HealthcareSettingsPatchSchema.safeParse({ revision: 0, values: { [name]: value } }).success).toBe(false)
  })

  it('accepts a partial patch with its revision and nothing else', () => {
    for (const values of [DEFAULTS, { patient_sharing: 'branch' }, { unsigned_note_reminder_hours: 0 }, { file_number_prefix: 'CLINIC2026' }, { clinical_retention_years: 50, break_glass: false }]) {
      expect(HealthcareSettingsPatchSchema.parse({ revision: 1, values })).toEqual({ revision: 1, values })
    }
    for (const patch of [{ revision: 0, values: {} }, { values: DEFAULTS }, { revision: -1, values: DEFAULTS }, { revision: 0, break_glass: false }]) {
      expect(HealthcareSettingsPatchSchema.safeParse(patch).success).toBe(false)
    }
  })
})
